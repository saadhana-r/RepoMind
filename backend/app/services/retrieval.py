"""Hybrid retrieval: meaning, keywords and symbol names, then one hop along the call graph."""
import re
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.database.models import Chunk, Edge, File, Symbol
from app.services.embeddings import get_embeddings

RRF_K = 60
CANDIDATES = 40
_TEST = re.compile(r"(^|/)(tests?|__tests__|spec|testing)/|(^|/)(test_[^/]*|conftest)\.py$|_test\.py$|\.(test|spec)\.\w+$|Tests?\.java$")


# Only at the top level: `samples` or `docs` deeper down can be part of a package name.
_SIDE = re.compile(r"^(docs?|examples?|samples?|scripts?|benchmarks?|fixtures?|demos?)/", re.I)


def is_side(path: str) -> bool:
    """Supporting material rather than the project's own code."""
    return bool(_SIDE.match(path))


def is_test(path: str) -> bool:
    return bool(_TEST.search(path))


@dataclass
class Hit:
    chunk_id: int
    file_id: int
    path: str
    language: str
    start: int
    end: int
    content: str
    symbol_id: int | None
    symbol: str | None
    kind: str | None
    signature: str | None
    doc: str | None
    score: float = 0.0
    why: list[str] = field(default_factory=list)  # meaning | keywords | name | linked


def _identifiers(question: str) -> set[str]:
    """Words that look like code: `quoted`, snake_case, camelCase, Dotted.names or call()."""
    quoted = re.findall(r"`([^`]+)`", question)
    words = re.findall(r"[A-Za-z_][\w.]*\w(?:\(\))?", question)
    looks_like_code = [w for w in words if re.search(r"_|\.\w|[a-z][A-Z]|\(\)$|^[A-Z][a-z]+[A-Z]", w)]
    return {w.strip("()") for w in quoted + looks_like_code}


def _hits(db: Session, chunk_ids: list[int]) -> dict[int, Hit]:
    rows = db.execute(
        select(Chunk, File.path, File.language, Symbol)
        .join(File, Chunk.file_id == File.id).outerjoin(Symbol, Chunk.symbol_id == Symbol.id)
        .where(Chunk.id.in_(chunk_ids))
    )
    return {
        c.id: Hit(c.id, c.file_id, path, language, c.start_line, c.end_line, c.content, c.symbol_id,
                  s and s.qualname, s and s.kind, s and s.signature, s and s.doc)
        for c, path, language, s in rows
    }


def search(db: Session, repo_id: int, question: str, limit: int = 10, linked: int = 4) -> list[Hit]:
    scores: dict[int, float] = defaultdict(float)
    why: dict[int, list[str]] = defaultdict(list)

    def add(ids, reason: str, weight: float):
        for rank, chunk_id in enumerate(ids):
            scores[chunk_id] += weight / (RRF_K + rank)
            why[chunk_id].append(reason)

    # Keep scanning the vector index until enough rows belong to this repository.
    db.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    vector = get_embeddings().embed_query(question)
    add(db.scalars(select(Chunk.id).where(Chunk.repo_id == repo_id)
                   .order_by(Chunk.embedding.cosine_distance(vector)).limit(CANDIDATES)), "meaning", 1.0)

    words = [w for w in re.findall(r"\w+", question) if len(w) > 1 and w.lower() != "or"]
    if words:
        query = func.websearch_to_tsquery("english", " or ".join(words))
        add(db.scalars(select(Chunk.id).where(Chunk.repo_id == repo_id, Chunk.tsv.op("@@")(query))
                       .order_by(func.ts_rank(Chunk.tsv, query, 1).desc(), Chunk.id).limit(CANDIDATES)), "keywords", 0.8)

    if names := _identifiers(question):
        last = {n.split(".")[-1] for n in names}
        add(db.scalars(select(Chunk.id).join(Symbol, Chunk.symbol_id == Symbol.id)
                       .where(Chunk.repo_id == repo_id, or_(Symbol.qualname.in_(names), Symbol.name.in_(last)))
                       .order_by(Symbol.qualname.in_(names).desc(), Chunk.id).limit(10)), "name", 2.0)

    hits = _hits(db, list(scores))
    lowered = question.lower()
    for hit in hits.values():
        hit.score, hit.why = scores[hit.chunk_id], why[hit.chunk_id]
        if is_test(hit.path) and "test" not in lowered:
            hit.score *= 0.6
        elif hit.language == "docs" and not re.search(r"\b(docs?|documentation|readme|install)", lowered):
            hit.score *= 0.7
        elif is_side(hit.path) and not re.search(r"\b(example|sample|demo|script)", lowered):
            hit.score *= 0.7
    ranked, per_file = [], defaultdict(int)
    for hit in sorted(hits.values(), key=lambda h: -h.score):
        if per_file[hit.file_id] < 4:  # keep one large file from crowding out the rest
            per_file[hit.file_id] += 1
            ranked.append(hit)
        if len(ranked) == limit:
            break
    return ranked + (_linked(db, ranked, linked) if linked else [])


def _linked(db: Session, ranked: list[Hit], limit: int) -> list[Hit]:
    """Code that the best hits call, or that calls them."""
    seeds = [h.symbol_id for h in ranked[:4] if h.symbol_id]
    present = {h.symbol_id for h in ranked}
    if not seeds:
        return []
    edges = db.execute(select(Edge.src_symbol_id, Edge.dst_symbol_id).where(
        Edge.kind == "call", Edge.exact, or_(Edge.src_symbol_id.in_(seeds), Edge.dst_symbol_id.in_(seeds)))
        .order_by(Edge.id)).all()
    counts: dict[int, int] = defaultdict(int)
    for src, dst in edges:
        other = dst if src in seeds else src
        if other and other not in present:
            counts[other] += 1
    wanted = sorted(counts, key=lambda s: -counts[s])[: limit * 4]
    first = db.scalars(select(func.min(Chunk.id)).where(Chunk.symbol_id.in_(wanted)).group_by(Chunk.symbol_id)).all()
    found = [h for h in _hits(db, list(first)).values() if not is_test(h.path)]
    found.sort(key=lambda h: (-counts[h.symbol_id], h.chunk_id))
    for hit in found:
        hit.why = ["linked"]
    return found[:limit]


def relations(db: Session, symbol_ids: list[int], each: int = 6) -> dict[int, dict[str, list[str]]]:
    """{symbol id: {"calls": [...], "called_by": [...]}} as readable names."""
    out: dict[int, dict[str, list[str]]] = defaultdict(lambda: {"calls": [], "called_by": []})
    for mine, other, key in ((Edge.src_symbol_id, Edge.dst_symbol_id, "calls"), (Edge.dst_symbol_id, Edge.src_symbol_id, "called_by")):
        rows = db.execute(select(mine, Symbol.qualname, File.path).join(Symbol, Symbol.id == other)
                          .join(File, File.id == Symbol.file_id)
                          .where(Edge.kind == "call", Edge.exact, mine.in_(symbol_ids)).order_by(Edge.id))
        for symbol_id, name, path in rows:
            if len(out[symbol_id][key]) < each:
                out[symbol_id][key].append(f"{name} ({path})")
    return out
