import sentry_sdk

from app.config import Settings
from app.core.logging import configure_logging


def setup_observability(settings: Settings) -> None:
    configure_logging(settings.env)
    if settings.sentry_dsn:
        sentry_sdk.init(
            dsn=settings.sentry_dsn.get_secret_value(),
            send_default_pii=False,
            max_request_body_size="never",
        )
