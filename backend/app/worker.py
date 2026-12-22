from celery import Celery

from app.config import get_settings

_settings = get_settings()

celery_app = Celery(
    "cogmory",
    broker=_settings.redis_url,
    backend=_settings.redis_url,
    include=[],
)
celery_app.conf.task_acks_late = True
celery_app.conf.worker_prefetch_multiplier = 1


@celery_app.task(name="system.ping")  # type: ignore[untyped-decorator]
def ping() -> str:
    return "pong"
