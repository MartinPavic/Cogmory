from collections.abc import Callable
from functools import lru_cache

import redis
import structlog
from fastapi import APIRouter, Depends
from sqlalchemy import Engine, create_engine, text

from app.config import get_settings
from app.core.errors import AppError

router = APIRouter(prefix="/health", tags=["health"])
_log = structlog.get_logger()


@lru_cache
def _engine() -> Engine:
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 2},
    )


def _check_database() -> None:
    with _engine().connect() as conn:
        conn.execute(text("SELECT 1"))


def _check_redis() -> None:
    with redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=2) as r:
        r.ping()


def get_readiness_checks() -> dict[str, Callable[[], None]]:
    return {"database": _check_database, "redis": _check_redis}


@router.get("/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def ready(
    checks: dict[str, Callable[[], None]] = Depends(get_readiness_checks),  # noqa: B008
) -> dict[str, str]:
    failing: list[str] = []
    for name, check in checks.items():
        try:
            check()
        except Exception:  # noqa: BLE001
            _log.warning("readiness_check_failed", component=name, exc_info=True)
            failing.append(name)
    if failing:
        raise AppError("not_ready", "Dependencies unavailable", 503, {"failing": failing})
    return {"status": "ok"}
