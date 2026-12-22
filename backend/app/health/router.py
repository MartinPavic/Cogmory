from collections.abc import Callable

import redis
import structlog
from fastapi import APIRouter, Depends
from sqlalchemy import text

from app.config import Settings, get_settings
from app.core.errors import AppError
from app.db import get_engine

router = APIRouter(prefix="/health", tags=["health"])
_log = structlog.get_logger()


def _check_database() -> None:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))


def get_readiness_checks(
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> dict[str, Callable[[], None]]:
    def check_redis() -> None:
        with redis.Redis.from_url(
            settings.redis_url, socket_connect_timeout=2, socket_timeout=2
        ) as r:
            r.ping()

    return {"database": _check_database, "redis": check_redis}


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
