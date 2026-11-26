import asyncio
import os
import subprocess
import sys
from pathlib import Path

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://rag:rag@localhost:5434/rag_test"
)
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["SESSION_SECRET"] = "test-secret"
os.environ["OPENAI_API_KEY"] = ""
os.environ["RUN_INGESTION_WORKER"] = "false"

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import Settings, get_settings  # noqa: E402
from app.db import dispose_engine, get_sessionmaker  # noqa: E402
from tests.fakes import FakeLLM  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TABLES = "messages, conversations, usage_events, chunks, document_blobs, documents, guests"


async def _database_reachable() -> bool:
    import asyncpg

    from app.db import normalize_database_url

    url = normalize_database_url(TEST_DATABASE_URL).replace("postgresql+asyncpg", "postgresql")
    try:
        connection = await asyncio.wait_for(asyncpg.connect(url.split("?")[0]), timeout=3)
    except Exception:
        return False
    await connection.close()
    return True


@pytest.fixture(scope="session")
async def migrated_database():
    if not await _database_reachable():
        pytest.skip(f"Test database not reachable at {TEST_DATABASE_URL}")
    await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        check=True,
        env={**os.environ, "MIGRATION_DATABASE_URL": TEST_DATABASE_URL},
    )
    yield
    await dispose_engine()


@pytest.fixture
async def db(migrated_database):
    async with get_sessionmaker()() as session:
        await session.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        await session.commit()
        yield session


@pytest.fixture
def settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture
def fake_llm(settings) -> FakeLLM:
    return FakeLLM(settings)


@pytest.fixture
async def app(db, settings, fake_llm):
    from app.main import create_app

    return create_app(settings=settings, llm=fake_llm)


@pytest.fixture
async def client(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.fixture
async def guest_client(client):
    response = await client.post("/api/session")
    assert response.status_code == 200
    return client
