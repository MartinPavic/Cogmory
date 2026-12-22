import asyncio
import uuid
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from app.core.request_id import RequestIdMiddleware


def test_request_id_reused_when_valid(client: TestClient) -> None:
    r = client.get("/api/v1/health/live", headers={"X-Request-ID": "abc-123"})
    assert r.headers["X-Request-ID"] == "abc-123"


@pytest.mark.parametrize("bad", ["x" * 65, "a b"])
def test_request_id_replaced_when_invalid(client: TestClient, bad: str) -> None:
    r = client.get("/api/v1/health/live", headers={"X-Request-ID": bad})
    assert r.headers["X-Request-ID"] != bad
    assert len(r.headers["X-Request-ID"]) == 36


def test_request_id_newline_replaced_at_asgi_level() -> None:
    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    scope: Scope = {
        "type": "http",
        "path": "/",
        "headers": [(b"x-request-id", b"a\nb")],
    }
    asyncio.run(RequestIdMiddleware(inner)(scope, receive, send))
    rid = dict(sent[0]["headers"])[b"x-request-id"].decode()
    assert rid != "a\nb"
    assert str(uuid.UUID(rid)) == rid


def test_unhandled_error_reported_to_sentry(app: FastAPI) -> None:
    @app.get("/api/v1/_boom2")
    def boom() -> None:
        raise RuntimeError("x")

    with patch("app.core.request_id.sentry_sdk.capture_exception") as capture:
        TestClient(app, raise_server_exceptions=False).get("/api/v1/_boom2")
    capture.assert_called_once()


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
