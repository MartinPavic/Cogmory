from alembic import command
from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.conftest import alembic_config


def test_vector_extension_installed(db: Session) -> None:
    row = db.execute(text("select extname from pg_extension where extname='vector'"))
    assert row.scalar() == "vector"


def test_upgrade_is_idempotent(pg_url: str) -> None:
    cfg = alembic_config(pg_url)
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")
