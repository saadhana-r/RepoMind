"""Database tests run in their own database, never in the one that holds real indexes."""
import os

os.environ["POSTGRES_DB"] = "repomind_test"
# Tests must never use real credentials.
for name in ("GEMINI_API_KEY", "GROQ_API_KEY", "REPOMIND_LLM_PROVIDER", "REPOMIND_LLM_MODEL"):
    os.environ[name] = ""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.config import DATABASE_URL

SAMPLE = [
    ("README.md", "docs", "# Shop\n\nA tiny shop used in tests.\n"),
    ("shop/__init__.py", "python", ""),
    ("shop/auth.py", "python", '''import hashlib

from shop.db import find_user


def verify_password(user, password):
    """Check a login attempt against the stored hash."""
    return user and user["hash"] == hashlib.sha256(password.encode()).hexdigest()


def login(name, password):
    user = find_user(name)
    if not verify_password(user, password):
        raise PermissionError("bad credentials")
    return user
'''),
    ("shop/db.py", "python", '''USERS = {}


def find_user(name):
    """Look a user up by name."""
    return USERS.get(name)


def never_called_anywhere():
    return 1
'''),
    ("shop/web.py", "python", '''from shop.auth import login


def handle_login(request):
    return login(request["name"], request["password"])
'''),
    ("tests/test_auth.py", "python", '''from shop.auth import login


def test_login():
    login("a", "b")
'''),
]


@pytest.fixture(scope="session")
def client():
    admin = create_engine(DATABASE_URL.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        if not c.scalar(text("SELECT 1 FROM pg_database WHERE datname = 'repomind_test'")):
            c.execute(text("CREATE DATABASE repomind_test"))
    from app.database.connection import engine
    from app.database.models import Base
    from app.main import app

    assert engine.url.database == "repomind_test"
    Base.metadata.drop_all(engine)
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client


@pytest.fixture(scope="session")
def repo_id(client):
    from app.database.connection import SessionLocal
    from app.database.models import Repository
    from app.services.indexer import store_files

    with SessionLocal.begin() as db:
        repo = Repository(url="https://github.com/example/shop", owner="example", name="shop", stats={})
        db.add(repo)
        db.flush()
        rid = repo.id
    store_files(rid, SAMPLE, branch="main", sha="abc", skipped={})
    return rid
