import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { api } from "./api";

/** Addresses look like #/3/code?file=12&line=40 */
export function parseHash(hash: string) {
  const [path, query = ""] = hash.replace(/^#\/?/, "").split("?");
  const [repo, view = "overview"] = path.split("/");
  return { page: repo, repoId: Number(repo) || null, view, params: new URLSearchParams(query) };
}

export function link(repoId: number, view: string, params: Record<string, string | number | undefined> = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)]));
  return `#/${repoId}/${view}${query.size ? `?${query}` : ""}`;
}

export function useRoute() {
  const hash = useSyncExternalStore(
    (changed) => { addEventListener("hashchange", changed); return () => removeEventListener("hashchange", changed); },
    () => location.hash,
  );
  return parseHash(hash);
}

/** Loads a GET endpoint. Pass null to load nothing. */
export function useApi<T>(path: string | null) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({ path: null });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (path === null) return;
    let current = true;
    api<T>(path).then(
      (data) => current && setState({ path, data }),
      (error: Error) => current && setState({ path, error: error.message }),
    );
    return () => { current = false; };
  }, [path, version]);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const fresh = state.path === path;
  return { data: fresh ? state.data : undefined, error: fresh ? state.error : undefined, reload };
}
