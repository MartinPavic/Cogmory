import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.health.router import get_readiness_checks
from app.main import create_app


@pytest.fixture
def app() -> FastAPI:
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
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)
