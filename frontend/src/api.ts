export interface Repo {
  id: number; url: string; owner: string; name: string; branch: string | null; commit: string | null;
  status: string; progress: number; detail: string | null; error: string | null; usable: boolean; indexed_at: string | null;
  stats: {
    files?: number; symbols?: number; chunks?: number; embeddings_reused?: number;
    edges?: Record<string, number>; languages?: Record<string, number>; external?: [string, number][];
    skipped?: Record<string, number>;
  };
}
export interface FileRow { id: number; path: string; language: string; lines: number }
export interface SymbolRef { id: number; name: string; kind: string; line: number; end: number; complexity: number }
export interface FileLink { id: number; path: string; line: number }
export interface FileView extends FileRow { content: string; symbols: SymbolRef[]; imports: FileLink[]; imported_by: FileLink[] }
export interface Located { id: number; file_id: number; path: string; name: string; kind: string; line: number }
export interface Source {
  n: number; file_id: number; path: string; language: string; start: number; end: number; content: string;
  symbol: string | null; kind: string | null; why: string[];
}
export interface AnswerMeta { mode: "llm" | "search"; note: string | null; model: string | null; provider?: string | null; cited: number[]; invalid: number[] }
export interface SavedQuestion { id: number; question: string; answer: string; sources: Source[]; meta: AnswerMeta; created_at: string }
export interface Insights {
  hotspots: (Located & { end: number; complexity: number; callers: number })[];
  cycles: { id: number; path: string }[][];
  unused: Located[];
  entry_points: { id: number; path: string }[];
  core_files: { id: number; path: string; dependents: number }[];
  tour: { file_id: number; path: string; line: number; why: string }[];
  suggestions: string[];
}
export interface GraphData { nodes: (FileRow & { test: boolean })[]; links: { source: number; target: number }[] }
export interface Impact {
  total: number; direct: number; tests: number; files: number;
  items: { id: number | null; file_id: number; path: string; name: string; kind: string; line: number; distance: number; test: boolean }[];
}
export interface TraceNode extends Located { call_line: number | null; exact: boolean; repeat: boolean; more: boolean; children: TraceNode[] }
export interface Status { llm: boolean; provider: string | null; model: string | null; embedding_model: string }
export interface AiSettings {
  provider: string; model: string;
  providers: { id: string; name: string; model: string; cost: string; privacy: string; key_url: string; ready: boolean; saved_key: boolean }[];
}

export const BUSY = new Set(["queued", "cloning", "parsing", "embedding", "saving"]);

async function check(response: Response): Promise<Response> {
  if (response.ok) return response;
  const body = await response.json().catch(() => null);
  const detail = body?.detail;
  throw new Error(
    typeof detail === "string" ? detail
      : response.status >= 500 ? "RepoMind had a problem. Its log has details."
      : "The request wasn't accepted.",
  );
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("Can't reach RepoMind. Check that it is running.");
  }
  await check(response);
  return response.status === 204 ? (undefined as T) : response.json();
}

export interface AskHandlers {
  sources(sources: Source[]): void;
  token(text: string): void;
  done(id: number, meta: AnswerMeta): void;
}

export async function ask(repoId: number, question: string, history: number[], on: AskHandlers, signal: AbortSignal) {
  const response = await check(await fetch(`/api/repos/${repoId}/ask`, {
    method: "POST", signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, history }),
  }));
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "", finished = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop()!;
    for (const block of blocks) {
      const [head, ...rest] = block.split("\n");
      const data = JSON.parse(rest.join("\n").replace(/^data: /, ""));
      const event = head.replace("event: ", "");
      if (event === "sources") on.sources(data.sources);
      else if (event === "token") on.token(data.text);
      else if (event === "done") { finished = true; on.done(data.id, data.meta); }
      else if (event === "error") throw new Error(data.message);
    }
  }
  if (!finished) throw new Error("The answer stopped before it was complete. Ask again.");
}
