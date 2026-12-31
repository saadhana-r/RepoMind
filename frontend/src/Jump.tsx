import { useEffect, useRef, useState } from "react";
import type { Located } from "./api";
import { link, useApi } from "./hooks";
import { Path } from "./ui";

export default function Jump({ repoId, close }: { repoId: number; close(): void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [at, setAt] = useState(0);
  const { data } = useApi<Located[]>(query ? `/repos/${repoId}/symbols?q=${encodeURIComponent(query)}` : null);
  useEffect(() => { dialog.current?.showModal(); }, []);
  useEffect(() => { const timer = setTimeout(() => { setQuery(text.trim()); setAt(0); }, 120); return () => clearTimeout(timer); }, [text]);

  function go(s?: Located) {
    if (!s) return;
    location.hash = link(repoId, "code", { file: s.file_id, symbol: s.id });
    dialog.current?.close();
  }
  return (
    <dialog ref={dialog} className="jump" aria-label="Go to symbol" onClose={close} onClick={(e) => { if (e.target === dialog.current) dialog.current.close(); }}>
      <div>
        <input autoFocus aria-label="Function, class or file name" placeholder="Function, class or file name" value={text} spellCheck={false} onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setAt((i) => Math.min(i + 1, (data?.length ?? 1) - 1)); }
            if (e.key === "ArrowUp") { e.preventDefault(); setAt((i) => Math.max(i - 1, 0)); }
            if (e.key === "Enter") go(data?.[at]);
          }} />
        <ul>{data?.map((s, i) => (
          <li key={s.id}><button className={i === at ? "on" : ""} onClick={() => go(s)} onPointerMove={(e) => { if (e.movementX || e.movementY) setAt(i); }}><b>{s.name}</b> <small>{s.kind}</small><Path path={s.path} /></button></li>
        ))}</ul>
        {data && !data.length && <p className="hint">Nothing is named like that.</p>}
      </div>
    </dialog>
  );
}
