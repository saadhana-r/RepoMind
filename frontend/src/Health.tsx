import type { Insights, Repo } from "./api";
import { link, useApi } from "./hooks";
import { count, Path, Problem } from "./ui";

export default function Health({ repo }: { repo: Repo }) {
  const { data, error } = useApi<Insights>(`/repos/${repo.id}/insights`);
  if (error) return <main className="page"><Problem text={error} /></main>;
  if (!data) return null;
  const most = Math.max(...data.hotspots.map((h) => h.complexity), 1);
  return (
    <main className="page">
      <h1>Health</h1>
      <p className="sub">Computed from the code's structure, without a language model. Tests, examples and docs are left out.</p>

      <h2>Riskiest functions to change</h2>
      <p>Many branches and many callers together make a change harder to get right. Complexity counts the decision points in a function, plus one.</p>
      {data.hotspots.length ? <div className="scroll"><table>
        <thead><tr><th>Function</th><th>File</th><th>Complexity</th><th className="num">Callers</th><th className="num">Lines</th></tr></thead>
        <tbody>{data.hotspots.map((h) => (
          <tr key={h.id}>
            <td><a href={link(repo.id, "code", { file: h.file_id, symbol: h.id })}>{h.name}</a></td>
            <td><Path path={h.path} /></td>
            <td><span className="meter"><i style={{ width: `${(100 * h.complexity) / most}%` }} /></span>{h.complexity}</td>
            <td className="num">{h.callers}</td>
            <td className="num">{h.end - h.line + 1}</td>
          </tr>
        ))}</tbody>
      </table></div> : <p className="hint">No function has more than four decision points.</p>}

      <h2>Import cycles</h2>
      {data.cycles.length ? <>
        <p>Files in a cycle can't be understood, tested or moved on their own. Imports used only for type checking count too.</p>
        <ul className="cycles">{data.cycles.map((group, i) => (
          <li key={i}><b>{count(group.length, "file")}</b><div>{group.map((f) => <a key={f.id} href={link(repo.id, "map", { file: f.id })}><Path path={f.path} /></a>)}</div></li>
        ))}</ul>
      </> : <p className="hint">None found.</p>}

      <h2>Possibly unused</h2>
      {data.unused.length ? <>
        <p>These names appear nowhere else in the repository. Code outside it may still use them, so check before deleting.</p>
        <ul className="plain unused">{data.unused.map((u) => (
          <li key={u.id}><a href={link(repo.id, "code", { file: u.file_id, symbol: u.id })}>{u.name}</a> <small><Path path={u.path} /></small></li>
        ))}</ul>
      </> : <p className="hint">None found.</p>}
    </main>
  );
}
