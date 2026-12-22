from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.health.router import get_readiness_checks


def test_live(client: TestClient) -> None:
    assert client.get("/api/v1/health/live").json() == {"status": "ok"}


def test_ready_names_failing_component(app: FastAPI, client: TestClient) -> None:
    def down() -> None:
        raise RuntimeError("down")

    app.dependency_overrides[get_readiness_checks] = lambda: {
        "database": down,
        "redis": lambda: None,
    }
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 503
    assert r.json()["error"]["details"]["failing"] == ["database"]
