import { useEffect, useState } from "react";
import type { Repo, Status } from "./api";
import { BUSY } from "./api";
import Ask from "./Ask";
import Code from "./Code";
import Health from "./Health";
import Home, { Progress } from "./Home";
import { link, useApi, useRoute } from "./hooks";
import Jump from "./Jump";
import Overview from "./Overview";
import RepoMap from "./RepoMap";
import Settings from "./Settings";
import { Problem } from "./ui";

const VIEWS = [["overview", "Overview"], ["ask", "Ask"], ["code", "Code"], ["map", "Map"], ["health", "Health"]] as const;

export default function App() {
  const { page, repoId, view, params } = useRoute();
  const { data: status, reload: reloadStatus } = useApi<Status>("/status");
  const { data: repo, error, reload } = useApi<Repo>(repoId ? `/repos/${repoId}` : null);
  const [jumping, setJumping] = useState(false);
  const busy = !!repo && BUSY.has(repo.status);

  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(reload, 1200);
    return () => clearInterval(timer);
  }, [busy, reload]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setJumping(true); }
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => { document.title = repo ? `${repo.name} · RepoMind` : "RepoMind"; }, [repo]);

  return (
    <div className="app">
      <header className="top">
        <a className="logo" href="#/">Repo<mark>Mind</mark></a>
        {repo && <>
          <span className="where"><span>{repo.owner}/</span><b>{repo.name}</b></span>
          {repo.usable && <>
            <nav aria-label="Repository views">
              {VIEWS.map(([key, label]) => (
                <a key={key} href={link(repo.id, key)} aria-current={view === key ? "page" : undefined}>{label}</a>
              ))}
            </nav>
            <button className="jump-button" onClick={() => setJumping(true)}>Go to symbol <kbd>Ctrl K</kbd></button>
          </>}
        </>}
        <a className="settings-link" href="#/settings" aria-current={page === "settings" ? "page" : undefined}>AI settings</a>
      </header>
      {page === "settings" ? <Settings onSaved={reloadStatus} />
        : repoId === null ? <Home status={status} />
        : error ? <main className="page"><Problem text={error} /><p><a href="#/">Back to all repositories</a></p></main>
        : !repo ? null
        : !repo.usable ? <main className="page narrow"><h1>{repo.owner}/{repo.name}</h1><Progress repo={repo} onChange={reload} /></main>
        // Remount when a new index replaces the old one: file and symbol ids change.
        : <div className="view" key={`${repo.id}-${repo.indexed_at}`}>
            {view === "ask" ? <Ask repo={repo} status={status} initial={params.get("q")} />
              : view === "code" ? <Code repo={repo} params={params} />
              : view === "map" ? <RepoMap repo={repo} params={params} />
              : view === "health" ? <Health repo={repo} />
              : <Overview repo={repo} onChange={reload} />}
          </div>}
      {jumping && repo?.usable && <Jump repoId={repo.id} close={() => setJumping(false)} />}
    </div>
  );
}
