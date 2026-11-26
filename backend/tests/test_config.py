import pytest

from app.config import Settings
from app.db import normalize_database_url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "postgres://u:p@host/db?sslmode=require&channel_binding=require",
            "postgresql+asyncpg://u:p@host/db?ssl=require",
        ),
        ("postgresql://u:p@host:5432/db", "postgresql+asyncpg://u:p@host:5432/db"),
        ("postgresql+asyncpg://u:p@host/db", "postgresql+asyncpg://u:p@host/db"),
    ],
)
def test_normalize_database_url(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


def test_cors_origins_accepts_comma_separated_string() -> None:
    settings = Settings(cors_origins="https://a.example, https://b.example")
    assert settings.cors_origins == ["https://a.example", "https://b.example"]


def test_secrets_are_not_rendered() -> None:
    settings = Settings(openai_api_key="sk-test-secret")
    assert "sk-test-secret" not in repr(settings)
    assert settings.openai_api_key.get_secret_value() == "sk-test-secret"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("", []), ("https://a.example,https://b.example", ["https://a.example", "https://b.example"])],
)
def test_cors_origins_from_environment(monkeypatch, raw: str, expected: list[str]) -> None:
    monkeypatch.setenv("CORS_ORIGINS", raw)
    assert Settings().cors_origins == expected
