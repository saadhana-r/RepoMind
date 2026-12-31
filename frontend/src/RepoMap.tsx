import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, type SimulationNodeDatum } from "d3-force";
import { useEffect, useMemo, useRef, useState } from "react";
import type { GraphData, Impact, Repo } from "./api";
import { link, useApi } from "./hooks";
import { count, Path, Problem } from "./ui";

interface Node extends SimulationNodeDatum { id: number; path: string; language: string; test: boolean; degree: number; r: number }
const LIMIT = 350;
const family = (l: string) => (l === "python" || l === "java" ? l : "js");
const FAMILIES = { python: "Python", js: "JavaScript and TypeScript", java: "Java" };

function layout(graph: GraphData, tests: boolean) {
  const degree = new Map<number, number>();
  const kept = new Set(graph.nodes.filter((n) => tests || !n.test).map((n) => n.id));
  const usable = graph.links.filter((l) => kept.has(l.source) && kept.has(l.target));
  for (const l of usable) degree.set(l.target, (degree.get(l.target) ?? 0) + 1);
  const linked = new Set(usable.flatMap((l) => [l.source, l.target]));
  const all = graph.nodes.filter((n) => linked.has(n.id)).sort((a, b) => (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0));
  const nodes: Node[] = all.slice(0, LIMIT).map((n) => ({ ...n, degree: degree.get(n.id) ?? 0, r: 5 + Math.sqrt(degree.get(n.id) ?? 0) * 2.6 }));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const links = usable.filter((l) => byId.has(l.source) && byId.has(l.target)).map((l) => ({ source: byId.get(l.source)!, target: byId.get(l.target)! }));
  forceSimulation(nodes)
    .force("link", forceLink(links).distance(70).strength(0.25))
    .force("charge", forceManyBody().strength(-190))
    .force("x", forceX(0).strength(0.05)).force("y", forceY(0).strength(0.08))
    .force("collide", forceCollide<Node>((n) => n.r + 5)).stop().tick(280);
  return { nodes, links, byId, hidden: all.length - nodes.length };
}

export default function RepoMap({ repo, params }: { repo: Repo; params: URLSearchParams }) {
  const { data: graph, error } = useApi<GraphData>(`/repos/${repo.id}/graph`);
  const [tests, setTests] = useState(false);
  const map = useMemo(() => graph && layout(graph, tests), [graph, tests]);
  const selected = map?.byId.get(Number(params.get("file")));
  const { data: impact } = useApi<Impact>(selected ? `/repos/${repo.id}/impact?file_id=${selected.id}` : null);
  const [hover, setHover] = useState<Node>();
  const svg = useRef<SVGSVGElement>(null);
  const [box, setBox] = useState({ x: -500, y: -400, w: 1000, h: 800 });
  const drag = useRef<{ x: number; y: number; moved: boolean }>(undefined);

  useEffect(() => { // fit everything
    if (!map?.nodes.length) return;
    const xs = map.nodes.map((n) => n.x!), ys = map.nodes.map((n) => n.y!);
    const x = Math.min(...xs) - 60, y = Math.min(...ys) - 40;
    setBox({ x, y, w: Math.max(...xs) + 90 - x, h: Math.max(...ys) + 40 - y });
  }, [map]);

  useEffect(() => { // wheel listeners must be non-passive to stop the page scrolling
    const element = svg.current;
    if (!element) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const matrix = element.getScreenCTM()!.inverse();
      const at = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix);
      const k = Math.exp(Math.max(-60, Math.min(60, e.deltaY)) * 0.004);
      setBox((b) => (b.w * k < 80 || b.w * k > 12000 ? b : { x: at.x - (at.x - b.x) * k, y: at.y - (at.y - b.y) * k, w: b.w * k, h: b.h * k }));
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, [map]);

  const affected = new Set(impact?.items.map((i) => i.file_id));
  const uses = new Set(map?.links.filter((l) => l.source === selected).map((l) => l.target.id));
  const pick = (n?: Node) => { location.hash = link(repo.id, "map", { file: n?.id }); };
  const scale = svg.current ? box.w / svg.current.clientWidth : 1;
  const named = useMemo(() => new Set(map?.nodes.slice(0, 14).map((n) => n.id)), [map]);
  const families = [...new Set(map?.nodes.map((n) => family(n.language)))] as (keyof typeof FAMILIES)[];
  const base = (p: string) => p.split("/").at(-1)!;
  const repeated = useMemo(() => {
    const names = map?.nodes.map((n) => base(n.path)) ?? [];
    return new Set(names.filter((n, i) => names.indexOf(n) !== i));
  }, [map]);
  const short = (p: string) => (repeated.has(base(p)) ? p.split("/").slice(-2).join("/") : base(p));
  const labelled = (n: Node) => n === hover || n === selected || (selected
    ? (affected.has(n.id) && affected.size < 15) || (uses.has(n.id) && uses.size < 15) : named.has(n.id));

  return (
    <div className="map">
      <main>
        <div className="map-bar">
          <ul>{families.map((f) => <li key={f}><i className={`dot fam-${f}`} />{FAMILIES[f]}</li>)}</ul>
          <label><input type="checkbox" checked={tests} onChange={(e) => setTests(e.target.checked)} /> Include tests</label>
          {!!map?.hidden && <span>{map.hidden} less connected files are hidden</span>}
        </div>
        {error && <Problem text={error} />}
        {map && !map.nodes.length && <p className="hint">No files here import each other.</p>}
        {map && !!map.nodes.length && <svg ref={svg} viewBox={`${box.x} ${box.y} ${box.w} ${box.h}`} role="group" aria-label="Files and the imports between them"
          onPointerDown={(e) => { drag.current = { x: e.clientX, y: e.clientY, moved: false }; }}
          onPointerMove={(e) => {
            const d = drag.current;
            if (!d || (!d.moved && Math.hypot(e.clientX - d.x, e.clientY - d.y) < 4)) return;
            const k = 1 / svg.current!.getScreenCTM()!.a;
            const dx = (e.clientX - d.x) * k, dy = (e.clientY - d.y) * k;
            if (!d.moved) svg.current!.setPointerCapture(e.pointerId);
            drag.current = { x: e.clientX, y: e.clientY, moved: true };
            setBox((b) => ({ ...b, x: b.x - dx, y: b.y - dy }));
          }}
          onPointerUp={(e) => { if (!drag.current?.moved && e.target === svg.current) pick(); drag.current = undefined; }}>
          <defs>
            <marker id="arrow" viewBox="0 0 6 6" refX="5" refY="3" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0L6 3L0 6z" /></marker>
          </defs>
          {map.links.map((l, i) => {
            const on = selected && ((l.target === selected || affected.has(l.target.id)) && affected.has(l.source.id) || l.source === selected);
            const dx = l.target.x! - l.source.x!, dy = l.target.y! - l.source.y!, d = Math.hypot(dx, dy) || 1;
            return <line key={i} className={on ? "on" : selected ? "off" : ""} markerEnd={on ? "url(#arrow)" : undefined}
              x1={l.source.x} y1={l.source.y} x2={l.target.x! - (dx / d) * (l.target.r + 3)} y2={l.target.y! - (dy / d) * (l.target.r + 3)} />;
          })}
          {map.nodes.map((n) => {
            const state = !selected ? "" : n === selected ? "picked" : affected.has(n.id) ? "affected" : uses.has(n.id) ? "" : "off";
            return <g key={n.id} className={`node ${state}`} transform={`translate(${n.x} ${n.y})`} role="button" tabIndex={0} aria-label={n.path}
              onClick={() => pick(n)} onKeyDown={(e) => { if (e.key === "Enter") pick(n); }}
              onPointerEnter={() => setHover(n)} onPointerLeave={() => setHover(undefined)}>
              <circle className="hit" r={n.r + 8} />
              <circle className={`fam-${family(n.language)}`} r={n.r} />
            </g>;
          })}
          {map.nodes.filter(labelled).map((n) => <text key={n.id} x={n.x! + n.r + 5} y={n.y} dy="0.35em" fontSize={Math.max(10, 12 * scale)}>{short(n.path)}</text>)}
        </svg>}
      </main>
      <aside className="inspector">
        {!selected ? <>
          <h2>How files connect</h2>
          <p>Each dot is a file, and bigger dots are imported by more files. Pick one to see what a change to it could reach.</p>
          <h3>Most imported</h3>
          <ul className="plain counted">{map?.nodes.slice(0, 12).map((n) => (
            <li key={n.id}><a href={link(repo.id, "map", { file: n.id })}><Path path={n.path} /></a><span>{n.degree}</span></li>
          ))}</ul>
        </> : <>
          <a href={link(repo.id, "map")}>Clear selection</a>
          <h2><Path path={selected.path} /></h2>
          <p><a href={link(repo.id, "code", { file: selected.id })}>Read this file</a></p>
          {impact && <p>{impact.total ? <>{count(impact.direct, "file")} {impact.direct === 1 ? "imports" : "import"} it directly. A change could reach <mark>{count(impact.total, "file")}</mark>, {impact.tests} of them tests.</> : "No other file imports this one."}</p>}
          {!!uses.size && <><h3>It imports</h3><ul className="plain">{[...uses].map((id) => <li key={id}><a href={link(repo.id, "map", { file: id })}><Path path={map!.byId.get(id)!.path} /></a></li>)}</ul></>}
          {!!impact?.total && <><h3>Reached by a change</h3><ul className="plain counted">{impact.items.map((i) => (
            <li key={i.file_id}><a href={link(repo.id, "code", { file: i.file_id })}><Path path={i.path} /></a><span>{i.distance === 1 ? "direct" : `${i.distance} steps`}</span></li>
          ))}</ul></>}
        </>}
      </aside>
    </div>
  );
}
