import { useState } from "react";
import { api, BUSY, type Insights, type Repo } from "./api";
import { Progress } from "./Home";
import { link, useApi } from "./hooks";
import { count, LANGUAGE_NAMES, Path, Problem } from "./ui";

export default function Overview({ repo, onChange }: { repo: Repo; onChange(): void }) {
  const { data, error } = useApi<Insights>(`/repos/${repo.id}/insights`);
  const [failed, setFailed] = useState<string>();
  const { stats } = repo;
  const languages = Object.entries(stats.languages ?? {});
  const total = languages.reduce((sum, [, n]) => sum + n, 0);
  const left = Object.values(stats.skipped ?? {}).reduce((a, b) => a + b, 0);

  async function run(method: string, path: string, after: () => void) {
    try { await api(path, method); after(); } catch (e) { setFailed((e as Error).message); }
  }

  return (
    <main className="page">
      <div className="title">
        <div>
          <h1>{repo.name}</h1>
          <p className="sub">
            {count(stats.files ?? 0, "file")}, {count(stats.symbols ?? 0, "symbol")} and {count((stats.edges?.call ?? 0) + (stats.edges?.import ?? 0) + (stats.edges?.inherit ?? 0), "link")} between them,
            from <a href={`${repo.url}/tree/${repo.commit}`} target="_blank" rel="noreferrer">{repo.branch} at {repo.commit?.slice(0, 7)}</a>.
            {left > 0 && ` ${count(left, "file")} left out for size.`}
          </p>
        </div>
        <div className="row">
          <button disabled={BUSY.has(repo.status)} onClick={() => run("POST", `/repos/${repo.id}/reindex`, onChange)}>Check for updates</button>
          <button disabled={BUSY.has(repo.status)} onClick={() => confirm(`Remove ${repo.owner}/${repo.name} and its saved questions from RepoMind?`)
            && run("DELETE", `/repos/${repo.id}`, () => { location.hash = "#/"; })}>Remove</button>
        </div>
      </div>
      <Progress repo={repo} onChange={onChange} />
      {repo.detail && !BUSY.has(repo.status) && <p className="hint">{repo.detail}</p>}
      {failed && <Problem text={failed} />}
      {error && <Problem text={error} />}

      <div className="languages">
        <div className="stack" aria-hidden>
          {languages.map(([name, n]) => <i key={name} className={`lang-${name}`} style={{ flexGrow: n }} title={`${LANGUAGE_NAMES[name]}: ${count(n, "line")}`} />)}
        </div>
        <ul>{languages.map(([name, n]) => (
          <li key={name}><i className={`dot lang-${name}`} />{LANGUAGE_NAMES[name]} <span>{count(n, "line")}, {Math.max(1, Math.round((100 * n) / total))}%</span></li>
        ))}</ul>
      </div>

      {data && <div className="columns">
        <section>
          <h2>Where to start reading</h2>
          <ol className="tour">
            {data.tour.map((step) => (
              <li key={step.file_id}>
                <a href={link(repo.id, "code", { file: step.file_id, line: step.line > 1 ? step.line : undefined })}><Path path={step.path} /></a>
                <p>{step.why}</p>
              </li>
            ))}
          </ol>
        </section>
        <aside>
          <h2>Ask about it</h2>
          <ul className="plain">{data.suggestions.map((q) => <li key={q}><a href={link(repo.id, "ask", { q })}>{q.replaceAll("`", "")}</a></li>)}</ul>
          {!!data.core_files.length && <>
            <h2>Most depended on</h2>
            <ul className="plain counted">{data.core_files.map((f) => (
              <li key={f.id}><a href={link(repo.id, "map", { file: f.id })}><Path path={f.path} /></a><span>{count(f.dependents, "file")}</span></li>
            ))}</ul>
          </>}
          {!!stats.external?.length && <>
            <h2>Outside packages</h2>
            <p className="packages">{stats.external.slice(0, 18).map(([name]) => <code key={name}>{name}</code>)}</p>
          </>}
        </aside>
      </div>}
    </main>
  );
}
