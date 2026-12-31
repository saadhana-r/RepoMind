import { type FormEvent, useEffect, useState } from "react";
import { api, BUSY, type Repo, type Status } from "./api";
import { link, useApi } from "./hooks";
import { count, Problem } from "./ui";

const EXAMPLES = ["pallets/flask", "expressjs/express", "spring-projects/spring-petclinic"];

export function Progress({ repo, onChange }: { repo: Repo; onChange(): void }) {
  const [error, setError] = useState<string>();
  const run = (path: string, method: string) => api(path, method).then(onChange, (e: Error) => setError(e.message));
  if (BUSY.has(repo.status)) return (
    <div className="progress">
      <div className="bar" role="progressbar" aria-label={`Indexing ${repo.name}`} aria-valuenow={repo.progress} aria-valuemin={0} aria-valuemax={100}>
        <i style={{ width: `${repo.progress}%` }} />
      </div>
      <span>{repo.detail}</span>
    </div>
  );
  return <>
    {repo.error && <Problem text={repo.error} />}
    {error && <Problem text={error} />}
    {!repo.usable && <p className="row">
      <button className="primary" onClick={() => run(`/repos/${repo.id}/reindex`, "POST")}>Try again</button>
      <button onClick={() => run(`/repos/${repo.id}`, "DELETE").then(() => { location.hash = "#/"; })}>Remove</button>
    </p>}
  </>;
}

export default function Home({ status }: { status?: Status }) {
  const { data: loaded, error: loadError, reload } = useApi<Repo[]>("/repos");
  const [url, setUrl] = useState("");
  const [error, setError] = useState<string>();
  const [sending, setSending] = useState(false);
  const busy = loaded?.some((r) => BUSY.has(r.status));

  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(reload, 1200);
    return () => clearInterval(timer);
  }, [busy, reload]);

  async function add(address: string) {
    setError(undefined);
    setSending(true);
    try {
      const repo = await api<Repo>("/repos", "POST", { url: address });
      if (repo.usable) location.hash = link(repo.id, "overview");
      setUrl("");
      reload();
    } catch (e) { setError((e as Error).message); }
    setSending(false);
  }

  return (
    <main className="page home">
      <section className="intro">
        <h1>Read any repository <mark>with its lines marked.</mark></h1>
        <p>Give RepoMind a public GitHub repository. Ask how it works, and every answer points to the exact lines it came from.</p>
        <form className="add" onSubmit={(e: FormEvent) => { e.preventDefault(); add(url); }}>
          <label htmlFor="url">GitHub repository</label>
          <div className="row">
            <input id="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://github.com/owner/name" required spellCheck={false} autoComplete="off" />
            <button className="primary" disabled={sending}>Index repository</button>
          </div>
        </form>
        {error && <Problem text={error} />}
        <p className="examples">Or try {EXAMPLES.map((e) => <button key={e} className="linkish" onClick={() => add(e)}>{e}</button>)}</p>
      </section>
      <section>
        {loadError && <Problem text={loadError} />}
        {!!loaded?.length && <h2>Your repositories</h2>}
        <ul className="repos">
          {loaded?.map((r) => (
            <li key={r.id}>
              <a href={link(r.id, "overview")}><span>{r.owner}/</span><b>{r.name}</b></a>
              {r.usable && !BUSY.has(r.status) && <small>{count(r.stats.files ?? 0, "file")}, {count(r.stats.symbols ?? 0, "symbol")}</small>}
              <Progress repo={r} onChange={reload} />
            </li>
          ))}
        </ul>
      </section>
      {status && !status.llm && <p className="hint">Questions return the matching code without a written explanation. <a href="#/settings">Choose an AI</a> to get explanations. There are free options.</p>}
    </main>
  );
}
