from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Text, func
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import EMBEDDING_DIM


class Base(DeclarativeBase):
    type_annotation_map = {str: Text, dict: JSONB, list: JSONB, datetime: DateTime(timezone=True)}


def _fk(target: str, **kw):
    return mapped_column(ForeignKey(target, ondelete="CASCADE"), index=True, **kw)


class Repository(Base):
    __tablename__ = "repositories"
    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(unique=True)
    owner: Mapped[str]
    name: Mapped[str]
    branch: Mapped[str | None]
    commit_sha: Mapped[str | None]
    # queued | cloning | parsing | embedding | saving | ready | failed
    status: Mapped[str] = mapped_column(default="queued")
    progress: Mapped[int] = mapped_column(default=0)
    detail: Mapped[str | None]
    error: Mapped[str | None]
    stats: Mapped[dict] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    indexed_at: Mapped[datetime | None]


class File(Base):
    __tablename__ = "files"
    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = _fk("repositories.id")
    path: Mapped[str]
    language: Mapped[str]
    lines: Mapped[int]
    content: Mapped[str]


class Symbol(Base):
    __tablename__ = "symbols"
    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = _fk("repositories.id")
    file_id: Mapped[int] = _fk("files.id")
    name: Mapped[str]
    qualname: Mapped[str]
    kind: Mapped[str]
    start_line: Mapped[int]
    end_line: Mapped[int]
    signature: Mapped[str]
    doc: Mapped[str | None]
    complexity: Mapped[int]


class Chunk(Base):
    __tablename__ = "chunks"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    repo_id: Mapped[int] = _fk("repositories.id")
    file_id: Mapped[int] = _fk("files.id")
    symbol_id: Mapped[int | None] = _fk("symbols.id")
    start_line: Mapped[int]
    end_line: Mapped[int]
    content: Mapped[str]
    content_hash: Mapped[str]
    embedding = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    tsv = mapped_column(TSVECTOR, nullable=False)

    __table_args__ = (
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class Edge(Base):
    """A relationship. kind: import (file to file), call, inherit (symbol level)."""

    __tablename__ = "edges"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    repo_id: Mapped[int] = _fk("repositories.id")
    kind: Mapped[str]
    src_file_id: Mapped[int] = _fk("files.id")
    dst_file_id: Mapped[int] = _fk("files.id")
    src_symbol_id: Mapped[int | None] = _fk("symbols.id")
    dst_symbol_id: Mapped[int | None] = _fk("symbols.id")
    line: Mapped[int]
    # False when the target was matched by a unique method name only.
    exact: Mapped[bool] = mapped_column(default=True)


class Question(Base):
    __tablename__ = "questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = _fk("repositories.id")
    question: Mapped[str]
    answer: Mapped[str]
    sources: Mapped[list]
    meta: Mapped[dict]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Settings(Base):
    """One row, id 1. provider: None uses the environment, "" means search only."""

    __tablename__ = "settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str | None]
    model: Mapped[str | None]
    keys: Mapped[dict] = mapped_column(default=dict)
