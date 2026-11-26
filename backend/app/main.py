import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.db import dispose_engine
from app.errors import register_error_handlers
from app.guardrails.origin import origin_check_middleware
from app.guardrails.rate_limit import RateLimiter
from app.llm.client import OpenAIService
from app.routes import health, session


def create_app(settings: Settings | None = None, llm: OpenAIService | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        await dispose_engine()

    app = FastAPI(
        title="Grounded RAG",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/api/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/api/openapi.json",
    )
    app.state.settings = settings
    app.state.llm = llm or OpenAIService(settings)
    app.state.rate_limiter = RateLimiter()

    register_error_handlers(app)
    app.middleware("http")(origin_check_middleware(settings.cors_origins))
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Content-Type"],
        )

    app.include_router(health.router, prefix="/api")
    app.include_router(session.router, prefix="/api")
    return app


app = create_app()
