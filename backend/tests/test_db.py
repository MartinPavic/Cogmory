import pytest
from alembic import command
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from tests.conftest import alembic_config


def test_vector_extension_installed(db: Session) -> None:
    row = db.execute(text("select extname from pg_extension where extname='vector'"))
    assert row.scalar() == "vector"


def test_upgrade_is_idempotent(pg_url: str) -> None:
    cfg = alembic_config(pg_url)
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")


def test_session_local_executes(pg_url: str) -> None:
    from app.db import SessionLocal

    with SessionLocal() as session:
        assert session.execute(text("select 1")).scalar() == 1


def test_get_db_closes_and_rolls_back_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class Spy(Session):
        def rollback(self) -> None:
            calls.append("rollback")
            super().rollback()

        def close(self) -> None:
            calls.append("close")
            super().close()

    monkeypatch.setattr("app.db.SessionLocal", lambda: Spy())
    gen = get_db()
    next(gen)
    with pytest.raises(RuntimeError):
        gen.throw(RuntimeError("boom"))
    assert calls == ["rollback", "close"]

    calls.clear()
    gen = get_db()
    next(gen)
    gen.close()
    assert calls == ["close"]


def test_route_commit_stays_inside_test_transaction(app: FastAPI, client: TestClient) -> None:
    @app.post("/_commit")
    def _commit(session: Session = Depends(get_db)) -> dict[str, int]:  # noqa: B008
        session.execute(text("create table rollback_probe (id int)"))
        session.execute(text("insert into rollback_probe values (1)"))
        session.commit()
        return {"ok": 1}

    assert client.post("/_commit").status_code == 200


def test_route_commit_was_rolled_back(db: Session) -> None:
    # Runs after the test above: its committed table must be gone.
    assert db.execute(text("select to_regclass('rollback_probe')")).scalar() is None
