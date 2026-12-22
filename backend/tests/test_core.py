import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_request_id_reused_when_valid(client: TestClient) -> None:
    r = client.get("/api/v1/health/live", headers={"X-Request-ID": "abc-123"})
    assert r.headers["X-Request-ID"] == "abc-123"


@pytest.mark.parametrize("bad", ["x" * 65, "a b", "a\nb"])
def test_request_id_replaced_when_invalid(client: TestClient, bad: str) -> None:
    try:
        r = client.get("/api/v1/health/live", headers={"X-Request-ID": bad})
    except Exception:  # noqa: BLE001 - client may refuse a newline header outright
        assert "\n" in bad
        return
    assert r.headers["X-Request-ID"] != bad
    assert len(r.headers["X-Request-ID"]) == 36


def test_unhandled_error_uses_envelope(app: FastAPI) -> None:
    @app.get("/api/v1/_boom")
    def boom() -> None:
        raise RuntimeError("secret detail")

    r = TestClient(app, raise_server_exceptions=False).get("/api/v1/_boom")
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal_error"
    assert "secret detail" not in r.text and "Traceback" not in r.text
    assert r.json()["error"]["request_id"] == r.headers["X-Request-ID"]


def test_validation_error_uses_envelope(app: FastAPI, client: TestClient) -> None:
    @app.get("/api/v1/_n")
    def n(n: int) -> dict[str, int]:
        return {"n": n}

    r = client.get("/api/v1/_n?n=x")
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


def test_cors_rejects_unknown_origin(client: TestClient) -> None:
    r = client.get("/api/v1/health/live", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers
