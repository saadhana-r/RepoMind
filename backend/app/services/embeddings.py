"""Local embeddings behind LangChain's Embeddings interface. No API key needed."""
import os
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from threading import Lock

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

from fastembed import TextEmbedding
from langchain_core.embeddings import Embeddings

from app.config import EMBEDDING_MODEL

BATCH = 16
_CACHE = os.getenv("REPOMIND_MODEL_CACHE") or str(Path.home() / ".cache" / "repomind" / "models")
# These models expect questions, but not passages, to carry an instruction.
_QUERY_PREFIX = (
    "Represent this sentence for searching relevant passages: "
    if any(k in EMBEDDING_MODEL for k in ("arctic-embed", "bge-")) else ""
)


class LocalEmbeddings(Embeddings):
    def __init__(self):
        # Leave some cores free so the API stays responsive while indexing.
        threads = max(1, (os.cpu_count() or 2) // 2)
        self.model = TextEmbedding(EMBEDDING_MODEL, cache_dir=_CACHE, threads=threads)

    def embed_batches(self, texts: list[str]) -> Iterator[list[tuple[int, list[float]]]]:
        """Yields (index, vector) batches. Similar lengths go together to avoid padding."""
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        for at in range(0, len(order), BATCH):
            batch = order[at : at + BATCH]
            vectors = self.model.embed([texts[i] for i in batch], batch_size=BATCH)
            yield [(i, v.tolist()) for i, v in zip(batch, vectors)]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        found = dict(pair for batch in self.embed_batches(texts) for pair in batch)
        return [found[i] for i in range(len(texts))]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self.model.embed([_QUERY_PREFIX + text]))).tolist()


_lock = Lock()


@lru_cache
def _load() -> LocalEmbeddings:
    return LocalEmbeddings()


def get_embeddings() -> LocalEmbeddings:
    with _lock:
        return _load()
