
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.routes import router
from app.config import ALLOWED_HOSTS, CORS_ORIGINS
from app.database.connection import engine, init_db, test_connection
from app.services.indexer import recover_interrupted

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    recover_interrupted()
    yield


# Initialize FastAPI
app = FastAPI(
    title="RepoMind API",
    description="AI-powered GitHub Repository Intelligence",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
app.include_router(router)


@app.middleware("http")
async def same_site_only(request: Request, call_next):
    """There are no accounts, so refuse changes requested by pages of other websites."""
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and origin and origin not in CORS_ORIGINS:
        if origin.split("://")[-1] != request.headers.get("host"):
            return JSONResponse({"detail": "Requests from other websites aren't allowed."}, status_code=403)
    return await call_next(request)


# Home endpoint
@app.get("/api")
def home():
    return {
        "message": "Welcome to RepoMind!",
        "status": "Backend is running successfully",
        "project": "RepoMind"
    }


# Basic health check
@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "RepoMind API"
    }


# Database health check
@app.get("/db-health")
def database_health():
    try:
        # Test PostgreSQL connection
        result = test_connection()

        # Check pgvector extension
        with engine.connect() as connection:
            extension = connection.execute(
                text(
                    "SELECT extversion "
                    "FROM pg_extension "
                    "WHERE extname = 'vector'"
                )
            ).scalar_one_or_none()

        return {
            "status": "success",
            "database": "connected",
            "test_query": result,
            "pgvector": {
                "enabled": extension is not None,
                "version": extension
            }
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail="Database connection failed. The server log has details."
        ) from error


# After `npm run build`, the API also serves the dashboard.
if FRONTEND.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
else:
    app.get("/", include_in_schema=False)(home)
