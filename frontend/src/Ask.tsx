import { type FormEvent, useEffect, useMemo, useRef, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, ask, type AnswerMeta, type Insights, type Repo, type SavedQuestion, type Source, type Status } from "./api";
import { link, useApi } from "./hooks";
import { CodeBlock, count, Path, Problem } from "./ui";

interface Turn { key: number; id?: number; question: string; answer: string; sources: Source[]; meta?: AnswerMeta; error?: string }

const WHY: Record<string, string> = {
  meaning: "similar meaning", keywords: "shared words", name: "named in the question", linked: "calls, or is called by, a match",
};

/** Turns [2] and [1, 3] into links, leaving code alone. */
function linkCitations(text: string) {
  return text.split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/).map((part, i) => i % 2 ? part
    : part.replace(/\[(\d+(?:\s*,\s*\d+)*)\](?!\()/g, (_, list: string) => list.split(",").map((n) => `[${n.trim()}](#cite-${n.trim()})`).join(""))).join("");
}

export default function Ask({ repo, status, initial }: { repo: Repo; status?: Status; initial: string | null }) {
  const saved = useApi<SavedQuestion[]>(`/repos/${repo.id}/questions`);
  const { data: insights } = useApi<Insights>(`/repos/${repo.id}/insights`);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [shown, setShown] = useState<number>();       // key of the turn whose sources are open
  const [active, setActive] = useState<number>();     // highlighted source number
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController>(undefined);
  const started = useRef(false);
  const end = useRef<HTMLDivElement>(null);
  const sourceTurn = turns.find((t) => t.key === shown);

  useEffect(() => {
    if (initial && !started.current) {
      started.current = true;
      history.replaceState(null, "", link(repo.id, "ask"));  // so a reload doesn't ask again
      send(initial);
    }
  });

  async function send(question: string) {
    question = question.trim();
    if (question.length < 2 || busy) return;
    const key = Date.now();
    const change = (update: (t: Turn) => Partial<Turn>) => setTurns((all) => all.map((t) => (t.key === key ? { ...t, ...update(t) } : t)));
    const past = turns.flatMap((t) => t.id ?? []).slice(-3);
    setTurns((all) => [...all, { key, question, answer: "", sources: [] }]);
    setShown(key); setActive(undefined); setText(""); setBusy(true);
    requestAnimationFrame(() => end.current?.scrollIntoView({ block: "end" }));
    abort.current = new AbortController();
    try {
      await ask(repo.id, question, past, {
        sources: (sources) => change(() => ({ sources })),
        token: (piece) => change((t) => ({ answer: t.answer + piece })),
        done: (id, meta) => change(() => ({ id, meta })),
      }, abort.current.signal);
      saved.reload();
    } catch (e) {
      change(() => ({ error: (e as Error).name === "AbortError" ? "Stopped." : (e as Error).message }));
    }
    setBusy(false);
  }

  function open(q: SavedQuestion) {
    setTurns([{ key: q.id, ...q }]);
    setShown(q.id); setActive(undefined);
  }

  async function forget(q: SavedQuestion) {
    await api(`/repos/${repo.id}/questions/${q.id}`, "DELETE").catch(() => undefined);
    setTurns((all) => all.filter((t) => t.id !== q.id));
    saved.reload();
  }

  function cite(turn: Turn, n: number) {
    setShown(turn.key); setActive(n);
    requestAnimationFrame(() => document.getElementById(`source-${n}`)?.scrollIntoView({ block: "nearest" }));
  }

  return (
    <div className={turns.length ? "ask" : "ask empty"}>
      <aside className="history">
        <button onClick={() => { abort.current?.abort(); setTurns([]); setShown(undefined); }} disabled={!turns.length}>New conversation</button>
        {!!saved.data?.length && <h2>Earlier questions</h2>}
        <ul>{saved.data?.map((q) => (
          <li key={q.id}>
            <button className="linkish" disabled={busy} onClick={() => open(q)}>{q.question}</button>
            <button className="quiet" disabled={busy} aria-label={`Delete question: ${q.question}`} onClick={() => forget(q)}>×</button>
          </li>
        ))}</ul>
      </aside>

      <main className="thread">
        <div className="turns">
          {!turns.length && <div className="starter">
            <h1>Ask about {repo.name}</h1>
            <p>Use plain words. You don't need to know what anything is called.</p>
            <ul className="plain">{insights?.suggestions.map((q) => <li key={q}><button className="linkish" onClick={() => send(q)}>{q.replaceAll("`", "")}</button></li>)}</ul>
          </div>}
          {turns.map((turn) => <Answer key={turn.key} turn={turn} active={turn.key === shown ? active : undefined} onCite={(n) => cite(turn, n)}
            onSources={() => setShown(turn.key)} working={busy && turn === turns.at(-1)} model={status?.llm} />)}
          <div ref={end} />
        </div>
        <form className="composer" onSubmit={(e: FormEvent) => { e.preventDefault(); send(text); }}>
          <textarea aria-label="Question" value={text} rows={2} maxLength={2000} placeholder={turns.length ? "Ask a follow-up" : "Where is the request matched to a route?"}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(text); } }} />
          {busy ? <button type="button" onClick={() => abort.current?.abort()}>Stop</button> : <button className="primary" disabled={text.trim().length < 2}>Ask</button>}
        </form>
      </main>

      {!!sourceTurn?.sources.length && <aside className="sources" aria-label="Sources">
        <h2>{count(sourceTurn.sources.length, "source")}</h2>
        {sourceTurn.sources.map((s) => (
          <article key={`${sourceTurn.key}-${s.n}`} id={`source-${s.n}`} className={s.n === active ? "source on" : "source"}>
            <header>
              <span className="cite">{s.n}</span>
              <a href={link(repo.id, "code", { path: s.path, line: s.start, to: s.end })}><Path path={s.path} /></a>
              <small>{s.start}–{s.end}</small>
            </header>
            <p className="why">Found by {s.why.map((w) => WHY[w]).join(", ")}</p>
            <CodeBlock code={s.content} language={s.language} start={s.start} />
          </article>
        ))}
      </aside>}
    </div>
  );
}

function Answer({ turn, active, onCite, onSources, working, model }: {
  turn: Turn; active?: number; onCite(n: number): void; onSources(): void; working: boolean; model?: boolean;
}) {
  const body = useMemo(() => linkCitations(turn.answer), [turn.answer]);
  const { meta } = turn;
  return (
    <article className="turn">
      <h2>{turn.question}</h2>
      {working && !turn.answer && <p className="working" role="status">{!turn.sources.length ? "Searching the code" : model ? `Reading ${count(turn.sources.length, "source")}` : "Collecting matches"}</p>}
      {meta?.mode === "search" && <p className="hint">Matching code only. <a href="#/settings">Choose an AI</a> to get a written explanation.</p>}
      <div className="prose">
        <Markdown remarkPlugins={[remarkGfm]} components={{
          a({ href, children }) {
            const n = Number(href?.match(/^#cite-(\d+)$/)?.[1]);
            if (!n) return <a href={href} target="_blank" rel="noreferrer">{children}</a>;
            const known = turn.sources.some((s) => s.n === n);
            return <button className={n === active ? "cite on" : "cite"} disabled={!known} title={known ? turn.sources[n - 1].path : "No such source"} onClick={() => onCite(n)}>{n}</button>;
          },
          img: () => null, // answers can quote untrusted code; never load remote images from them
        }}>{body}</Markdown>
      </div>
      {turn.error && <Problem text={turn.error} />}
      {meta?.note && <Problem text={meta.note} />}
      {meta?.mode === "llm" && <p className="checked">
        {meta.model && <>Written by {meta.model}. </>}
        {meta.invalid.length ? `Citation ${meta.invalid.join(", ")} doesn't match any source. Treat that claim with care.`
          : meta.cited.length ? `Cites ${meta.cited.length} of ${count(turn.sources.length, "source")}. Every citation matches a retrieved excerpt.`
          : "This answer cites no source. Check it against the code."}
        {" "}<button className="linkish" onClick={onSources}>Show sources</button>
      </p>}
    </article>
  );
}
