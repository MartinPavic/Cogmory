from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import api_router
from app.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.observability import setup_observability
from app.core.request_id import RequestIdMiddleware


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_observability(settings)
    prod = settings.env == "prod"
    app = FastAPI(
        title="Cogmory",
        openapi_url="/api/v1/openapi.json",
        docs_url=None if prod else "/api/v1/docs",
        redoc_url=None,
    )
    app.dependency_overrides[get_settings] = lambda: settings
    install_error_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(RequestIdMiddleware)
    app.include_router(api_router)
    return app
