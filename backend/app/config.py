"""Application settings, read from the project's .env file and the environment."""
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import URL

load_dotenv(Path(__file__).resolve().parents[2] / ".env")


def _int(name: str, default: int) -> int:
    return int(os.getenv(name) or default)


DATABASE_URL = URL.create(
    "postgresql+psycopg",
    username=os.getenv("POSTGRES_USER", "postgres"),
    password=os.getenv("POSTGRES_PASSWORD", ""),
    host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
    port=_int("POSTGRES_PORT", 5432),
    database=os.getenv("POSTGRES_DB", "repomind"),
)

EMBEDDING_MODEL = os.getenv("REPOMIND_EMBEDDING_MODEL") or "snowflake/snowflake-arctic-embed-xs"
EMBEDDING_DIM = _int("REPOMIND_EMBEDDING_DIM", 384)

OLLAMA_URL = (os.getenv("REPOMIND_OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")

MAX_FILES = _int("REPOMIND_MAX_FILES", 4000)
MAX_FILE_BYTES = _int("REPOMIND_MAX_FILE_BYTES", 400_000)
CLONE_TIMEOUT = _int("REPOMIND_CLONE_TIMEOUT", 300)

CORS_ORIGINS = [
    o.strip()
    for o in (os.getenv("REPOMIND_CORS_ORIGINS") or "http://localhost:5173").split(",")
]
# Requests must name one of these hosts. This stops other websites from reaching a local copy.
ALLOWED_HOSTS = [
    h.strip() for h in (os.getenv("REPOMIND_ALLOWED_HOSTS") or "localhost,127.0.0.1").split(",")
]
