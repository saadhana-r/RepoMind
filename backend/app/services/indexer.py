"""The indexing pipeline: download, parse, link, chunk, embed, store."""
import hashlib
import logging
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import bindparam, delete, func, insert, literal_column, select, update

from app.config import EMBEDDING_MODEL
from app.database.connection import SessionLocal
from app.database.models import Chunk, Edge, File, Repository, Symbol
from app.services import github
from app.services.chunker import chunk_file, expand_identifiers
from app.services.embeddings import get_embeddings
from app.services.graph import GraphBuilder
from app.services.parser import CODE_LANGUAGES, Parsed, parse

log = logging.getLogger("repomind.indexer")
BUSY = ("queued", "cloning", "parsing", "embedding", "saving")
# Raise this when parsing or chunking changes, so unchanged commits are indexed again.
PIPELINE_VERSION = f"3:{EMBEDDING_MODEL}"

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="indexer")


def submit(repo_id: int) -> None:
    _executor.submit(index_repository, repo_id)


def recover_interrupted() -> None:
    """Jobs live in this process, so any still marked busy at startup were cut off."""
    with SessionLocal.begin() as db:
        for repo in db.scalars(select(Repository).where(Repository.status.in_(BUSY))):
            repo.status = "ready" if repo.indexed_at else "failed"
            repo.error = "Indexing was interrupted because the server stopped. Index it again."


def _report(repo_id: int, **values) -> None:
    with SessionLocal.begin() as db:
        db.execute(update(Repository).where(Repository.id == repo_id).values(**values))


def index_repository(repo_id: int) -> None:
    try:
        _index(repo_id)
    except Exception as error:
        if isinstance(error, github.RepoError):
            message = str(error)
        else:
            log.exception("Indexing repository %s failed", repo_id)
            message = f"Indexing stopped unexpectedly ({type(error).__name__}). The server log has details."
        with SessionLocal.begin() as db:
            if repo := db.get(Repository, repo_id):
                repo.status, repo.error = ("ready" if repo.indexed_at else "failed"), message


def _index(repo_id: int) -> None:
    with SessionLocal() as db:
        repo = db.get(Repository, repo_id)
        if repo is None:
            return
        owner, name = repo.owner, repo.name
        previous = (repo.commit_sha, repo.stats.get("pipeline"))
    _report(repo_id, status="cloning", progress=3, detail="Downloading from GitHub", error=None)

    with tempfile.TemporaryDirectory(prefix="repomind-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp) / "repo"
        branch, sha = github.clone(owner, name, root)
        if previous == (sha, PIPELINE_VERSION):
            _report(repo_id, status="ready", progress=100, detail="Already up to date")
            github.remove_tree(root)
            return
        _report(repo_id, status="parsing", progress=12, detail="Reading files")
        files, skipped = github.collect_files(root)
        github.remove_tree(root)
    if not any(language in CODE_LANGUAGES for _, language, _ in files):
        raise github.RepoError("No Python, JavaScript, TypeScript or Java files were found in this repository.")

    store_files(repo_id, files, branch=branch, sha=sha, skipped=skipped)


def store_files(repo_id: int, files: list[tuple[str, str, str]], *, branch: str, sha: str, skipped: dict) -> None:
    parsed: dict[str, tuple[str, Parsed]] = {}
    for i, (path, language, text) in enumerate(files):
        parsed[path] = (language, parse(text, language))
        if i % 100 == 0:
            _report(repo_id, status="parsing", progress=12 + 12 * i // len(files), detail=f"Parsing {i} of {len(files)} files")
    graph = GraphBuilder(parsed)
    edges = graph.build()

    # Chunk, then embed only text that hasn't been embedded for this repository before.
    rows, texts = [], []
    for path, language, text in files:
        symbols = parsed[path][1].symbols
        for piece in chunk_file(text, language, parsed[path][1]):
            label = symbols[piece.symbol].qualname if piece.symbol is not None else ""
            full = f"{path} {label}\n{piece.content}"
            rows.append((path, label, piece, hashlib.sha256(f"{EMBEDDING_MODEL}\n{full}".encode()).hexdigest()))
            texts.append(full)
    with SessionLocal() as db:
        vectors = dict(db.execute(select(Chunk.content_hash, Chunk.embedding).where(Chunk.repo_id == repo_id)).all())
    fresh = {}
    for row, text in zip(rows, texts):
        if row[3] not in vectors:
            fresh[row[3]] = text
    reused = sum(row[3] in vectors for row in rows)
    hashes, done = list(fresh), 0
    _report(repo_id, status="embedding", progress=25, detail=f"Embedding {len(hashes)} chunks ({reused} unchanged)")
    if hashes:
        for n, batch in enumerate(get_embeddings().embed_batches(list(fresh.values()))):
            vectors.update((hashes[i], vector) for i, vector in batch)
            done += len(batch)
            if n % 4 == 0:
                _report(repo_id, progress=25 + 68 * done // len(hashes), detail=f"Embedding {done} of {len(hashes)} chunks")

    _report(repo_id, status="saving", progress=94, detail="Saving the index")
    code_lines: Counter[str] = Counter()
    for _, language, text in files:
        if language in CODE_LANGUAGES:
            code_lines["typescript" if language == "tsx" else language] += text.count("\n") + 1

    # One transaction: readers see the old index until the new one is complete.
    with SessionLocal.begin() as db:
        db.execute(delete(File).where(File.repo_id == repo_id))
        file_rows = {p: File(repo_id=repo_id, path=p, language=l, lines=t.count("\n") + 1, content=t) for p, l, t in files}
        db.add_all(file_rows.values())
        db.flush()
        symbol_rows = {
            (path, i): Symbol(
                repo_id=repo_id, file_id=file_rows[path].id, name=s.name, qualname=s.qualname, kind=s.kind,
                start_line=s.start, end_line=s.end, signature=s.signature, doc=s.doc, complexity=s.complexity,
            )
            for path, (_, p) in parsed.items() for i, s in enumerate(p.symbols)
        }
        db.add_all(symbol_rows.values())
        db.flush()
        tsv = func.setweight(func.to_tsvector("english", bindparam("head")), literal_column("'A'")).op("||")(
            func.setweight(func.to_tsvector("english", bindparam("body")), literal_column("'C'")))
        if rows:
            db.connection().execute(insert(Chunk.__table__).values(tsv=tsv), [
                dict(
                    repo_id=repo_id, file_id=file_rows[path].id,
                    symbol_id=symbol_rows[path, piece.symbol].id if piece.symbol is not None else None,
                    start_line=piece.start, end_line=piece.end, content=piece.content,
                    content_hash=digest, embedding=vectors[digest],
                    head=f"{label} {expand_identifiers(label)} {' '.join(path.replace('_', '/').replace('.', '/').split('/'))}",
                    body=f"{piece.content}\n{expand_identifiers(piece.content)}",
                )
                for path, label, piece, digest in rows
            ])
        if edges:
            db.execute(insert(Edge), [
                dict(
                    repo_id=repo_id, kind=e.kind, line=e.line, exact=e.exact,
                    src_file_id=file_rows[e.src].id, dst_file_id=file_rows[e.dst].id,
                    src_symbol_id=symbol_rows[e.src, e.src_symbol].id if e.src_symbol is not None else None,
                    dst_symbol_id=symbol_rows[e.dst, e.dst_symbol].id if e.dst_symbol is not None else None,
                )
                for e in edges
            ])
        db.execute(update(Repository).where(Repository.id == repo_id).values(
            status="ready", progress=100, detail=None, error=None, branch=branch, commit_sha=sha,
            indexed_at=datetime.now(timezone.utc),
            stats={
                "pipeline": PIPELINE_VERSION, "files": len(files), "symbols": len(symbol_rows),
                "chunks": len(rows), "embeddings_reused": reused, "skipped": skipped,
                "edges": dict(Counter(e.kind for e in edges)), "languages": dict(code_lines.most_common()),
                "external": graph.external.most_common(40),
            },
        ))
