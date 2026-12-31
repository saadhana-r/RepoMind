import { useEffect, useMemo, useState } from "react";
import type { FileRow, FileView, Impact, Repo, SymbolRef, TraceNode } from "./api";
import { link, useApi } from "./hooks";
import { CodeBlock, count, Path, Problem } from "./ui";

interface Folder { name: string; path: string; folders: Map<string, Folder>; files: FileRow[] }

function buildTree(files: FileRow[]) {
  const root: Folder = { name: "", path: "", folders: new Map(), files: [] };
  for (const file of files) {
    let at = root;
    for (const part of file.path.split("/").slice(0, -1)) {
      if (!at.folders.has(part)) at.folders.set(part, { name: part, path: `${at.path}${part}/`, folders: new Map(), files: [] });
      at = at.folders.get(part)!;
    }
    at.files.push(file);
  }
  return root;
}

function Tree({ folder, repoId, current }: { folder: Folder; repoId: number; current?: FileRow }) {
  return <ul>
    {[...folder.folders.values()].map((f) => (
      <li key={f.path}><Branch folder={f} repoId={repoId} current={current} /></li>
    ))}
    {folder.files.map((f) => (
      <li key={f.id}><a href={link(repoId, "code", { file: f.id })} aria-current={f.id === current?.id ? "true" : undefined}>{f.path.split("/").at(-1)}</a></li>
    ))}
  </ul>;
}

function Branch({ folder, repoId, current }: { folder: Folder; repoId: number; current?: FileRow }) {
  const inside = !!current?.path.startsWith(folder.path);
  const [open, setOpen] = useState(inside);
  useEffect(() => { if (inside) setOpen(true); }, [inside]);
  return <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
    <summary>{folder.name}</summary>
    {open && <Tree folder={folder} repoId={repoId} current={current} />}
  </details>;
}

export default function Code({ repo, params }: { repo: Repo; params: URLSearchParams }) {
  const { data: files, error } = useApi<FileRow[]>(`/repos/${repo.id}/files`);
  const tree = useMemo(() => files && buildTree(files), [files]);
  const wanted = params.get("path");
  // Saved answers point to paths, because file ids change with every new index.
  const current = files?.find((f) => (wanted ? f.path === wanted : f.id === Number(params.get("file"))))
    ?? (wanted || params.get("file") ? undefined : files?.find((f) => /^readme\./i.test(f.path)) ?? files?.[0]);
  const { data: file, error: fileError } = useApi<FileView>(current ? `/repos/${repo.id}/files/${current.id}` : null);
  const symbol = file?.symbols.find((s) => s.id === Number(params.get("symbol")));
  const line = Number(params.get("line")) || symbol?.line;
  const marked: [number, number] | undefined = symbol ? [symbol.line, symbol.end] : line ? [line, Number(params.get("to")) || line] : undefined;

  const go = (s: SymbolRef) => { location.hash = link(repo.id, "code", { file: current!.id, symbol: s.id }); };
  // The innermost symbol around a line.
  const at = (n: number) => file?.symbols.filter((s) => s.line <= n && n <= s.end).sort((a, b) => a.end - a.line - (b.end - b.line))[0];

  return (
    <div className="browser">
      <nav className="tree" aria-label="Files">{tree && <Tree folder={tree} repoId={repo.id} current={current} />}{error && <Problem text={error} />}</nav>
      <main className="viewer">
        {files && !current && <Problem text="That file isn't in the current index. It may have been moved or deleted since." />}
        {fileError && <Problem text={fileError} />}
        {file && <>
          <header>
            <Path path={file.path} />
            <a href={`${repo.url}/blob/${repo.commit}/${file.path.split("/").map(encodeURIComponent).join("/")}${line ? `#L${line}` : ""}`} target="_blank" rel="noreferrer">Open on GitHub</a>
          </header>
          <CodeBlock key={file.id} code={file.content} language={file.language} marked={marked} scrollTo={line}
            onLine={(n) => { const s = at(n); if (s && !getSelection()?.toString()) go(s); }} />
        </>}
      </main>
      {file && <aside className="inspector">
        {symbol ? <SymbolPanel key={symbol.id} repo={repo} symbol={symbol} fileId={file.id} /> : <FilePanel repo={repo} file={file} onPick={go} />}
      </aside>}
    </div>
  );
}

function FilePanel({ repo, file, onPick }: { repo: Repo; file: FileView; onPick(s: SymbolRef): void }) {
  const links = (title: string, items: FileView["imports"]) => !!items.length && <>
    <h2>{title}</h2>
    <ul className="plain">{items.map((f) => <li key={f.id}><a href={link(repo.id, "code", { file: f.id })}><Path path={f.path} /></a></li>)}</ul>
  </>;
  return <>
    {!!file.symbols.length && <>
      <h2>In this file</h2>
      <ul className="outline">{file.symbols.map((s) => (
        <li key={s.id} style={{ paddingLeft: `${(s.name.split(".").length - 1) * 0.9}rem` }}>
          <button className="linkish" onClick={() => onPick(s)}>{s.name.split(".").at(-1)}</button> <small>{s.kind}</small>
        </li>
      ))}</ul>
    </>}
    {links("Imports", file.imports)}
    {links("Imported by", file.imported_by)}
    {!file.symbols.length && !file.imports.length && !file.imported_by.length && <p className="hint">No functions or imports to show for this file.</p>}
  </>;
}

function SymbolPanel({ repo, symbol, fileId }: { repo: Repo; symbol: SymbolRef; fileId: number }) {
  const [tab, setTab] = useState<"impact" | "trace">("impact");
  const impact = useApi<Impact>(`/repos/${repo.id}/impact?symbol_id=${symbol.id}`);
  const trace = useApi<{ root: TraceNode; truncated: boolean }>(tab === "trace" ? `/repos/${repo.id}/symbols/${symbol.id}/trace` : null);
  const { data } = impact;
  return <>
    <a href={link(repo.id, "code", { file: fileId })}>Back to file outline</a>
    <h2 className="symbol">{symbol.name}</h2>
    <p className="sub">{symbol.kind}, {count(symbol.end - symbol.line + 1, "line")}{["function", "method"].includes(symbol.kind) && `, complexity ${symbol.complexity}`}. <a href={link(repo.id, "ask", { q: `How does \`${symbol.name}\` work?` })}>Explain it</a></p>
    <div className="tabs" role="tablist">
      <button role="tab" aria-selected={tab === "impact"} onClick={() => setTab("impact")}>If you change it</button>
      <button role="tab" aria-selected={tab === "trace"} onClick={() => setTab("trace")}>What it runs</button>
    </div>
    {(impact.error || trace.error) && <Problem text={(impact.error || trace.error)!} />}
    {tab === "impact" && data && <>
      <p>{data.total ? <>{count(data.direct, "place")} {data.direct === 1 ? "uses" : "use"} this directly. {count(data.total, "place")} in {count(data.files, "file")} could be affected, {data.tests} of them tests.</>
        : "No use of this was found in the repository. It may be called from outside, or in a way the parser can't follow."}</p>
      {[...new Set(data.items.map((i) => i.distance))].map((d) => (
        <section key={d}>
          <h3>{d === 1 ? "Directly" : `${d} steps away`}</h3>
          <ul className="plain">{data.items.filter((i) => i.distance === d).map((i) => (
            <li key={`${i.id}-${i.file_id}`}><a href={link(repo.id, "code", { file: i.file_id, symbol: i.id ?? undefined })}>{i.name}</a>{i.id && <small> <Path path={i.path} /></small>}</li>
          ))}</ul>
        </section>
      ))}
      {data.total > data.items.length && <p className="hint">Showing the nearest {data.items.length}.</p>}
    </>}
    {tab === "trace" && trace.data && (trace.data.root.children.length
      ? <><ul className="trace"><Calls nodes={trace.data.root.children} repoId={repo.id} /></ul>
          <p className="hint">In source order. A question mark means the target was matched by its name alone.{trace.data.truncated && " The list was cut at 160 calls."}</p></>
      : <p>It calls nothing else in this repository.</p>)}
  </>;
}

function Calls({ nodes, repoId }: { nodes: TraceNode[]; repoId: number }) {
  return nodes.map((n, i) => (
    <li key={i}>
      <a href={link(repoId, "code", { file: n.file_id, symbol: n.id })} title={`${n.path}:${n.line}`}>{n.name}</a>{!n.exact && " ?"}
      {n.repeat && <small> repeats</small>}{n.more && <small> continues</small>}
      {!!n.children.length && <ul><Calls nodes={n.children} repoId={repoId} /></ul>}
    </li>
  ));
}
