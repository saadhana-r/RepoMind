import json
from collections.abc import Generator
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import EMBEDDING_MODEL
from app.database.connection import SessionLocal, get_session
from app.database.models import Edge, File, Question, Repository, Settings, Symbol
from app.services import github, indexer, insights, llm, rag, retrieval

router = APIRouter(prefix="/api")


class RepoIn(BaseModel):
    url: str = Field(min_length=3, max_length=300)


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    # Earlier questions of the same conversation, oldest first.
    history: list[int] = Field(default_factory=list, max_length=20)


def repo_json(r: Repository) -> dict:
    return {
        "id": r.id, "url": r.url, "owner": r.owner, "name": r.name, "branch": r.branch, "commit": r.commit_sha,
        "status": r.status, "progress": r.progress, "detail": r.detail, "error": r.error, "stats": r.stats,
        "indexed_at": r.indexed_at, "usable": r.indexed_at is not None,
    }


def question_json(q: Question) -> dict:
    return {"id": q.id, "question": q.question, "answer": q.answer, "sources": q.sources, "meta": q.meta, "created_at": q.created_at}


def get_repo(repo_id: int, db: Session = Depends(get_session)) -> Repository:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(404, "That repository isn't here any more.")
    return repo


def indexed_repo(repo: Repository = Depends(get_repo)) -> Repository:
    if repo.indexed_at is None:
        raise HTTPException(409, "This repository hasn't finished indexing.")
    return repo


def owned(db: Session, model, item_id: int, repo: Repository):
    item = db.get(model, item_id)
    if item is None or item.repo_id != repo.id:
        raise HTTPException(404, f"That {model.__name__.lower()} isn't in this repository's current index.")
    return item


@router.get("/status")
def status(db: Session = Depends(get_session)):
    choice = llm.current(db)
    return {"llm": choice is not None, "provider": choice and choice.provider.name, "model": choice and choice.model,
            "embedding_model": EMBEDDING_MODEL}


# -- AI settings -------------------------------------------------------------

class SettingsIn(BaseModel):
    provider: Literal["", "ollama", "gemini", "groq"]  # "" turns written answers off
    model: str = Field("", max_length=120, pattern=r"^[\w./:-]*$")
    api_key: str = Field("", max_length=400)


@router.get("/settings")
def read_settings(db: Session = Depends(get_session)):
    """Never returns a key, only whether there is one."""
    choice, saved = llm.current(db), db.get(Settings, 1)
    return {
        "provider": choice.provider.id if choice else "", "model": choice.model if choice else "",
        "providers": [{
            "id": p.id, "name": p.name, "model": p.model, "cost": p.cost, "privacy": p.privacy, "key_url": p.key_url,
            "ready": llm.usable(db, p), "saved_key": bool(saved and saved.keys.get(p.id)),
        } for p in llm.PROVIDERS.values()],
    }


@router.put("/settings")
def save_settings(body: SettingsIn, db: Session = Depends(get_session)):
    saved = db.get(Settings, 1) or Settings(id=1, keys={})
    model = body.model.strip() or None
    if body.provider:
        provider = llm.PROVIDERS[body.provider]
        key = body.api_key.strip()
        if not key and not llm.usable(db, provider):
            raise HTTPException(422, f"{provider.name} needs a key.")
        try:  # only a working connection is saved
            llm.test(llm.Choice(provider, model or provider.model, key or llm.key_for(db, provider)))
        except llm.LLMError as error:
            raise HTTPException(422, str(error)) from None
        if key:
            saved.keys = {**saved.keys, provider.id: key}
    saved.provider, saved.model = body.provider, model
    db.add(saved)
    db.commit()
    return read_settings(db)


@router.delete("/settings/keys/{provider}")
def forget_key(provider: str, db: Session = Depends(get_session)):
    if saved := db.get(Settings, 1):
        saved.keys = {k: v for k, v in saved.keys.items() if k != provider}
        db.commit()
    return read_settings(db)


# -- repositories ----------------------------------------------------------

@router.get("/repos")
def list_repos(db: Session = Depends(get_session)):
    return [repo_json(r) for r in db.scalars(select(Repository).order_by(Repository.id.desc()))]


@router.post("/repos", status_code=202)
def add_repo(body: RepoIn, db: Session = Depends(get_session)):
    try:
        owner, name = github.parse_url(body.url)
    except github.RepoError as error:
        raise HTTPException(422, str(error)) from None
    url = f"https://github.com/{owner}/{name}"
    repo = db.scalar(select(Repository).where(func.lower(Repository.url) == url.lower()))
    if repo is None:
        repo = Repository(url=url, owner=owner, name=name, stats={})
        db.add(repo)
    elif repo.status in indexer.BUSY or repo.indexed_at:
        return repo_json(repo)
    return _start(db, repo)


def _start(db: Session, repo: Repository):
    repo.status, repo.progress, repo.detail, repo.error = "queued", 0, "Waiting to start", None
    db.commit()
    indexer.submit(repo.id)
    return repo_json(repo)


@router.get("/repos/{repo_id}")
def read_repo(repo: Repository = Depends(get_repo)):
    return repo_json(repo)


@router.post("/repos/{repo_id}/reindex", status_code=202)
def reindex(repo: Repository = Depends(get_repo), db: Session = Depends(get_session)):
    if repo.status in indexer.BUSY:
        raise HTTPException(409, "This repository is already being indexed.")
    return _start(db, repo)


@router.delete("/repos/{repo_id}", status_code=204)
def delete_repo(repo: Repository = Depends(get_repo), db: Session = Depends(get_session)):
    if repo.status in indexer.BUSY:
        raise HTTPException(409, "Wait for indexing to finish, then remove it.")
    db.delete(repo)
    db.commit()


# -- code --------------------------------------------------------------------

@router.get("/repos/{repo_id}/files")
def list_files(repo: Repository = Depends(indexed_repo), db: Session = Depends(get_session)):
    rows = db.execute(select(File.id, File.path, File.language, File.lines).where(File.repo_id == repo.id).order_by(File.path))
    return [dict(r._mapping) for r in rows]


@router.get("/repos/{repo_id}/files/{file_id}")
def read_file(file_id: int, repo: Repository = Depends(indexed_repo), db: Session = Depends(get_session)):
    file = owned(db, File, file_id, repo)
    symbols = db.scalars(select(Symbol).where(Symbol.file_id == file.id).order_by(Symbol.start_line, Symbol.id))

    def linked(mine, other):
        return [dict(r._mapping) for r in db.execute(
            select(File.id, File.path, Edge.line).join(Edge, other == File.id)
            .where(mine == file.id, Edge.kind == "import").order_by(File.path))]

    return {
        "id": file.id, "path": file.path, "language": file.language, "lines": file.lines, "content": file.content,
        "symbols": [{"id": s.id, "name": s.qualname, "kind": s.kind, "line": s.start_line, "end": s.end_line, "complexity": s.complexity} for s in symbols],
        "imports": linked(Edge.src_file_id, Edge.dst_file_id), "imported_by": linked(Edge.dst_file_id, Edge.src_file_id),
    }


@router.get("/repos/{repo_id}/symbols")
def find_symbols(q: str = Query("", max_length=200), repo: Repository = Depends(indexed_repo), db: Session = Depends(get_session)):
    query = (select(Symbol, File.path).join(File, File.id == Symbol.file_id)
             .where(Symbol.repo_id == repo.id, or_(Symbol.qualname.icontains(q, autoescape=True), File.path.icontains(q, autoescape=True)))
             .order_by((func.lower(Symbol.name) == q.lower()).desc(), Symbol.name.istartswith(q, autoescape=True).desc(),
                       Symbol.qualname.icontains(q, autoescape=True).desc(), func.length(Symbol.qualname), Symbol.id).limit(20))
    return [{"id": s.id, "file_id": s.file_id, "path": path, "name": s.qualname, "kind": s.kind, "line": s.start_line} for s, path in db.execute(query)]


@router.get("/repos/{repo_id}/search")
def search(q: str = Query(min_length=2, max_length=2000), repo: Repository = Depends(indexed_repo), db: Session = Depends(get_session)):
    return retrieval.search(db, repo.id, q, limit=20, linked=0)


# -- analysis ----------------------------------------------------------------

@router.get("/repos/{repo_id}/graph")
def graph(repo: Repository = Depends(indexed_repo), db: Session = Depends(get_session)):
    links = db.execute(select(Edge.src_file_id, Edge.dst_file_id).where(Edge.repo_id == repo.id, Edge.kind == "import")).all()
    used = {i for link in links for i in link}
    rows = db.execute(select(File.id, File.path, File.language, File.lines).where(File.id.in_(used)).order_by(File.path))
    return {"nodes": [{**r._mapping, "test": retrieval.is_test(r.path)} for r in rows],
            "links": [{"source": s, "target": t} for s, t in links]}


@router.get("/repos/{repo_id}/insights")
def read_insights(repo: Repository = Depends(indexed_repo), db: Session = Depends(get_session)):
    return insights.overview(db, repo.id)


@router.get("/repos/{repo_id}/impact")
def read_impact(file_id: int | None = None, symbol_id: int | None = None,
                repo: Repository = Depends(indexed_repo), db: Session = Depends(get_session)):
    if (file_id is None) == (symbol_id is None):
        raise HTTPException(422, "Give either file_id or symbol_id.")
    owned(db, File if file_id else Symbol, file_id or symbol_id, repo)
    return insights.impact(db, repo.id, file_id=file_id, symbol_id=symbol_id)


@router.get("/repos/{repo_id}/symbols/{symbol_id}/trace")
def read_trace(symbol_id: int, depth: int = Query(4, ge=1, le=8), repo: Repository = Depends(indexed_repo), db: Session = Depends(get_session)):
    owned(db, Symbol, symbol_id, repo)
    return insights.trace(db, repo.id, symbol_id, depth)


# -- questions -----------------------------------------------------------------

@router.get("/repos/{repo_id}/questions")
def list_questions(repo: Repository = Depends(get_repo), db: Session = Depends(get_session)):
    return [question_json(q) for q in db.scalars(select(Question).where(Question.repo_id == repo.id).order_by(Question.id.desc()).limit(100))]


@router.delete("/repos/{repo_id}/questions/{question_id}", status_code=204)
def delete_question(question_id: int, repo: Repository = Depends(get_repo), db: Session = Depends(get_session)):
    db.delete(owned(db, Question, question_id, repo))
    db.commit()


class EventStream(StreamingResponse):
    """Closes its source as soon as the reader leaves, so the model stops writing too."""

    def __init__(self, source: Generator[str], **options):
        super().__init__(source, media_type="text/event-stream", **options)
        self.source = source

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.source.close()


@router.post("/repos/{repo_id}/ask")
def ask(body: AskIn, repo: Repository = Depends(indexed_repo)):
    def produce():
        # The stream outlives the request's own session.
        with SessionLocal() as db:
            history = db.scalars(select(Question).where(Question.repo_id == repo.id, Question.id.in_(body.history))
                                 .order_by(Question.id.desc()).limit(3)).all()[::-1]
            for event, data in rag.answer(db, repo, body.question.strip(), history):
                yield f"event: {event}\ndata: {json.dumps(data)}\n\n"

    return EventStream(produce(), headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
