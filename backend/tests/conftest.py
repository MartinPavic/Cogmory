import os

os.environ["COGMORY_LLM_PROVIDER"] = "fake"
os.environ["COGMORY_EMBEDDING_PROVIDER"] = "fake"

from collections.abc import Iterator  # noqa: E402
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from testcontainers.postgres import PostgresContainer

from app.config import Settings, get_settings
from app.db import get_db, get_engine
from app.health.router import get_readiness_checks
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parent.parent


def alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["url"] = url
    return cfg


@pytest.fixture(scope="session")
def pg_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as pg:
        url = pg.get_connection_url()
        command.upgrade(alembic_config(url), "head")
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("COGMORY_DATABASE_URL", url)
            get_settings.cache_clear()
            get_engine.cache_clear()
            yield url
        get_settings.cache_clear()
        get_engine.cache_clear()


@pytest.fixture
def db(pg_url: str) -> Iterator[Session]:
    engine = create_engine(pg_url)
    with engine.connect() as conn:
        outer = conn.begin()
        session = Session(bind=conn, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            outer.rollback()
    engine.dispose()


@pytest.fixture
def app(request: pytest.FixtureRequest) -> FastAPI:
    application = create_app(
        Settings(
            env="test",
            database_url="postgresql+psycopg://x/x",
            redis_url="redis://x",
            cors_origins=["http://localhost:5173"],
        )
    )
    application.dependency_overrides[get_readiness_checks] = lambda: {
        "database": lambda: None,
        "redis": lambda: None,
    }

    def _db() -> Iterator[Session]:
        # Resolved only when a route requests a session, so DB-free tests skip Postgres.
        yield request.getfixturevalue("db")

    application.dependency_overrides[get_db] = _db
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app, headers={"X-Cogmory-CSRF": "1"})
