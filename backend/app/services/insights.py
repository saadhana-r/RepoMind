"""Repository-wide analysis built on the dependency graph. No language model involved."""
import re
from collections import Counter, defaultdict, deque

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import Edge, File, Symbol
from app.services.parser import CODE_LANGUAGES
from app.services.retrieval import is_side, is_test

_ENTRY = re.compile(r"(^|/)(__main__|main|app|server|cli|manage|wsgi|asgi|index|application)\.(py|jsx?|tsx?|mjs|cjs)$", re.I)
_MAIN = re.compile(r"if __name__ == ['\"]__main__|public static void main\s*\(")


def cycles(graph: dict[int, set[int]]) -> list[list[int]]:
    """Groups of nodes that all reach each other (Tarjan's algorithm, without recursion)."""
    index, low, on_stack, stack, groups = {}, {}, set(), [], []
    for root in graph:
        if root in index:
            continue
        work = [(root, iter(graph.get(root, ())))]
        index[root] = low[root] = len(index)
        stack.append(root), on_stack.add(root)
        while work:
            node, targets = work[-1]
            for target in targets:
                if target not in index:
                    index[target] = low[target] = len(index)
                    stack.append(target), on_stack.add(target)
                    work.append((target, iter(graph.get(target, ()))))
                    break
                if target in on_stack:
                    low[node] = min(low[node], index[target])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == index[node]:
                    group = []
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        group.append(member)
                        if member == node:
                            break
                    if len(group) > 1:
                        groups.append(group[::-1])
    return sorted(groups, key=len, reverse=True)


def _symbol(s: Symbol, path: str, **extra) -> dict:
    return {"id": s.id, "file_id": s.file_id, "path": path, "name": s.qualname, "kind": s.kind,
            "line": s.start_line, "end": s.end_line, "signature": s.signature, **extra}


def overview(db: Session, repo_id: int) -> dict:
    files = {f.id: f for f in db.scalars(select(File).where(File.repo_id == repo_id))}
    symbols = {s.id: s for s in db.scalars(select(Symbol).where(Symbol.repo_id == repo_id))}
    edges = db.scalars(select(Edge).where(Edge.repo_id == repo_id)).all()
    main = {i for i, f in files.items() if f.language in CODE_LANGUAGES and not is_test(f.path) and not is_side(f.path)}

    imports, dependents = defaultdict(set), defaultdict(set)
    callers = defaultdict(set)
    for e in edges:
        if e.kind == "import":
            imports[e.src_file_id].add(e.dst_file_id)
            if e.src_file_id in main:
                dependents[e.dst_file_id].add(e.src_file_id)
        elif e.kind == "call" and e.src_symbol_id != e.dst_symbol_id:
            callers[e.dst_symbol_id].add(e.src_symbol_id or -e.src_file_id)

    functions = [s for s in symbols.values() if s.kind in {"function", "method"} and s.file_id in main]
    hotspots = sorted((s for s in functions if s.complexity > 4),
                      key=lambda s: -s.complexity * (1 + len(callers[s.id])))[:15]

    # A name that occurs once in the whole repository can only be its own definition.
    words: Counter[str] = Counter()
    for f in files.values():
        words.update(re.findall(r"[A-Za-z_$][\w$]*", f.content))
    unused = []
    for s in functions:
        if words[s.name] == 1 and not s.name.startswith("__") and s.name not in {"main", "constructor"}:
            first = files[s.file_id].content.split("\n")[max(0, s.start_line - 2) : s.start_line]
            if not any(line.lstrip().startswith("@") for line in first):  # decorators register functions
                unused.append(s)

    entries = [f for i, f in files.items() if i in main and (_ENTRY.search(f.path) or _MAIN.search(f.content))]
    entries.sort(key=lambda f: (not _MAIN.search(f.content), f.path.count("/"), f.path))
    core = sorted((files[i] for i in main if dependents[i]), key=lambda f: (-len(dependents[f.id]), f.path))

    return {
        "hotspots": [_symbol(s, files[s.file_id].path, complexity=s.complexity, callers=len(callers[s.id])) for s in hotspots],
        "cycles": [[{"id": i, "path": files[i].path} for i in group] for group in cycles({i: imports[i] & main for i in main})],
        "unused": [_symbol(s, files[s.file_id].path) for s in sorted(unused, key=lambda s: (files[s.file_id].path, s.start_line))[:60]],
        "entry_points": [{"id": f.id, "path": f.path} for f in entries[:8]],
        "core_files": [{"id": f.id, "path": f.path, "dependents": len(dependents[f.id])} for f in core[:8]],
        "tour": _tour(files, main, entries, core, dependents, hotspots),
        "suggestions": _suggestions(core, hotspots, entries),
    }


def _tour(files, main, entries, core, dependents, hotspots) -> list[dict]:
    """A reading order for someone new to the code."""
    steps, seen = [], set()

    def add(file: File | None, why: str, line: int = 1):
        if file and file.id not in seen:
            seen.add(file.id)
            steps.append({"file_id": file.id, "path": file.path, "line": line, "why": why})

    by_path = {f.path.lower(): f for f in files.values()}
    add(next((by_path[n] for n in ("readme.md", "readme.rst") if n in by_path), None), "What the project is for, in its authors' words.")
    add(next((by_path[n] for n in ("pyproject.toml", "package.json", "requirements.txt", "setup.cfg") if n in by_path), None),
        "What it depends on and how it is built.")
    for f in entries[:2]:
        add(f, "An entry point. Execution starts here.")
    for f in core[:4]:
        n = len(dependents[f.id])
        add(f, f"{n} other file{'s' * (n != 1)} import{'s' * (n == 1)} this, so its ideas appear everywhere.")
    if hotspots:
        top = hotspots[0]
        add(files[top.file_id], f"Holds {top.qualname}, the most demanding function to change.", top.start_line)
    test = max((f for f in files.values() if is_test(f.path) and f.language in CODE_LANGUAGES), key=lambda f: f.lines, default=None)
    add(test, "The largest test file. It shows the behaviour the authors rely on.")
    return steps


def _suggestions(core, hotspots, entries) -> list[str]:
    out = []
    if entries:
        out.append(f"What happens when {entries[0].path} starts?")
    if hotspots:
        out.append(f"How does `{hotspots[0].qualname}` work?")
    if core:
        out.append(f"What is {core[0].path} responsible for?")
    return out + ["How are errors handled?", "Where is configuration loaded?"]


# -- change impact and execution flow -------------------------------------

def impact(db: Session, repo_id: int, *, file_id: int | None = None, symbol_id: int | None = None) -> dict:
    """Everything that depends on a file or symbol, directly or through others."""
    kinds = ("import",) if file_id else ("call", "inherit")
    edges = db.execute(select(Edge.src_file_id, Edge.dst_file_id, Edge.src_symbol_id, Edge.dst_symbol_id, Edge.exact)
                       .where(Edge.repo_id == repo_id, Edge.kind.in_(kinds))).all()
    paths = dict(db.execute(select(File.id, File.path).where(File.repo_id == repo_id)).all())
    reverse = defaultdict(set)
    for src_file, dst_file, src, dst, _exact in edges:
        if file_id:
            reverse[dst_file].add(src_file)
        else:
            # A call made at module level has no symbol; stand in the file, negated.
            reverse[dst].add(src if src else -src_file)
    start = {file_id} if file_id else {symbol_id}
    if symbol_id and (target := db.get(Symbol, symbol_id)) and target.kind in {"class", "interface"}:
        start |= set(db.scalars(select(Symbol.id).where(
            Symbol.file_id == target.file_id, Symbol.qualname.startswith(target.qualname + ".", autoescape=True))))
    distance = dict.fromkeys(start, 0)
    queue = deque(start)
    while queue:
        node = queue.popleft()
        for other in reverse[node]:
            if other not in distance:
                distance[other] = distance[node] + 1
                queue.append(other)
    found = {n: d for n, d in distance.items() if d}
    symbols = {} if file_id else {s.id: s for s in db.scalars(select(Symbol).where(Symbol.id.in_([n for n in found if n > 0])))}
    items = []
    for node, d in found.items():
        if file_id or node < 0:
            path = paths[abs(node)]
            items.append({"id": None, "file_id": abs(node), "path": path, "name": path, "kind": "file", "line": 1, "distance": d, "test": is_test(path)})
        else:
            s = symbols[node]
            items.append(_symbol(s, paths[s.file_id], distance=d, test=is_test(paths[s.file_id])))
    items.sort(key=lambda x: (x["distance"], x["test"], x["path"], x["line"]))
    return {"total": len(items), "direct": sum(i["distance"] == 1 for i in items),
            "tests": sum(i["test"] for i in items), "files": len({i["file_id"] for i in items}), "items": items[:300]}


def trace(db: Session, repo_id: int, symbol_id: int, depth: int = 4, limit: int = 160) -> dict:
    """The calls a function makes, followed downwards, in source order."""
    edges = db.scalars(select(Edge).where(Edge.repo_id == repo_id, Edge.kind == "call", Edge.src_symbol_id.is_not(None)).order_by(Edge.line)).all()
    symbols = {s.id: s for s in db.scalars(select(Symbol).where(Symbol.repo_id == repo_id))}
    paths = dict(db.execute(select(File.id, File.path).where(File.repo_id == repo_id)).all())
    calls = defaultdict(list)
    for e in edges:
        calls[e.src_symbol_id].append(e)
    constructors = {}
    for s in symbols.values():
        owner, _, name = s.qualname.rpartition(".")
        if owner and name in {"__init__", "constructor", owner.split(".")[-1]}:
            constructors[s.file_id, owner] = s.id
    count = 0

    def node(sid: int, line: int | None, exact: bool, above: tuple[int, ...]) -> dict:
        nonlocal count
        count += 1
        s = symbols[sid]
        out = _symbol(s, paths[s.file_id], call_line=line, exact=exact, repeat=sid in above, more=False, children=[])
        if out["repeat"]:
            return out
        # Creating an object runs its constructor.
        source = constructors.get((s.file_id, s.qualname), sid) if s.kind == "class" else sid
        if len(above) >= depth:
            out["more"] = bool(calls[source])
            return out
        for e in calls[source]:
            if count >= limit:
                out["more"] = True
                break
            out["children"].append(node(e.dst_symbol_id, e.line, e.exact, (*above, sid)))
        return out

    return {"root": node(symbol_id, None, True, ()), "truncated": count >= limit}
