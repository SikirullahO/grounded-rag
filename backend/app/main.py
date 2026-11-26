import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.db import dispose_engine, get_sessionmaker
from app.errors import register_error_handlers
from app.frontend import mount_frontend, security_headers_middleware
from app.guardrails.origin import origin_check_middleware
from app.guardrails.rate_limit import RateLimiter
from app.guardrails.request_size import request_size_middleware
from app.ingestion.worker import IngestionWorker
from app.llm.client import OpenAIService
from app.routes import chat, conversations, documents, health, session

DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(settings: Settings | None = None, llm: OpenAIService | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    llm = llm or OpenAIService(settings)
    worker = IngestionWorker(get_sessionmaker(), llm, settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.run_ingestion_worker:
            worker.start()
        yield
        await worker.stop()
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
    app.state.llm = llm
    app.state.worker = worker
    app.state.rate_limiter = RateLimiter()

    register_error_handlers(app)
    app.middleware("http")(security_headers_middleware(hsts=settings.is_production))
    app.middleware("http")(origin_check_middleware(settings.cors_origins))
    app.middleware("http")(request_size_middleware(settings.max_upload_bytes))
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Content-Type"],
        )

    for router in (
        health.router,
        session.router,
        documents.router,
        chat.router,
        conversations.router,
    ):
        app.include_router(router, prefix="/api")
    mount_frontend(app, settings.static_dir or DEFAULT_STATIC_DIR)
    return app


app = create_app()
