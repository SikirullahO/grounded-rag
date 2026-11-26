import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.auth import COOKIE_NAME, sign_guest_token, verify_guest_token
from app.errors import QuotaExceeded, RateLimited, ServiceUnavailable
from app.guardrails.origin import origin_allowed
from app.guardrails.rate_limit import RateLimiter
from app.llm.client import Usage
from app.models import Guest
from app.usage import ensure_budget_available, ensure_guest_quota, record_usage

pytestmark = pytest.mark.db


def test_guest_token_round_trip_and_tamper_detection() -> None:
    guest_id = uuid.uuid4()
    token = sign_guest_token(guest_id, "secret")
    assert verify_guest_token(token, "secret") == guest_id
    assert verify_guest_token(token, "other-secret") is None
    forged = f"{uuid.uuid4()}.{token.split('.')[1]}"
    assert verify_guest_token(forged, "secret") is None
    for bad in [None, "", "abc", "a.b.c", "not-a-uuid.sig"]:
        assert verify_guest_token(bad, "secret") is None


def test_rate_limiter_enforces_window() -> None:
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    for _ in range(3):
        limiter.hit("k", limit=3, window_seconds=60)
    with pytest.raises(RateLimited) as excinfo:
        limiter.hit("k", limit=3, window_seconds=60)
    assert excinfo.value.headers == {"Retry-After": "60"}
    limiter.hit("other", limit=3, window_seconds=60)
    now[0] = 61
    limiter.hit("k", limit=3, window_seconds=60)


@pytest.mark.parametrize(
    ("origin", "host", "allowed", "expected"),
    [
        ("https://app.example", "app.example", [], True),
        ("https://evil.example", "app.example", [], False),
        ("http://localhost:5173", "localhost:8000", ["http://localhost:5173"], True),
    ],
)
def test_origin_allowed(origin, host, allowed, expected) -> None:
    assert origin_allowed(origin, host, allowed) is expected


async def test_session_is_created_and_reused(client) -> None:
    first = await client.post("/api/session")
    assert first.status_code == 200
    cookie = first.cookies.get(COOKIE_NAME)
    assert cookie
    assert "httponly" in first.headers["set-cookie"].lower()
    assert "samesite=lax" in first.headers["set-cookie"].lower()

    second = await client.post("/api/session")
    assert second.json()["guest_id"] == first.json()["guest_id"]

    info = await client.get("/api/session")
    assert info.status_code == 200
    assert info.json()["limits"]["questions_used_today"] == 0


async def test_requests_without_valid_session_are_rejected(client) -> None:
    response = await client.get("/api/session")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"

    client.cookies.set(COOKIE_NAME, f"{uuid.uuid4()}.forged")
    assert (await client.get("/api/session")).status_code == 401


async def test_expired_guest_is_rejected(client, db, settings) -> None:
    guest = Guest(id=uuid.uuid4(), expires_at=datetime.now(UTC) - timedelta(minutes=1))
    db.add(guest)
    await db.commit()
    client.cookies.set(
        COOKIE_NAME, sign_guest_token(guest.id, settings.session_secret.get_secret_value())
    )
    assert (await client.get("/api/session")).status_code == 401


async def test_new_sessions_are_rate_limited_per_ip(client) -> None:
    for _ in range(5):
        client.cookies.clear()
        assert (await client.post("/api/session")).status_code == 200
    client.cookies.clear()
    response = await client.post("/api/session")
    assert response.status_code == 429
    assert "Retry-After" in response.headers


async def test_cross_site_post_is_rejected(client) -> None:
    response = await client.post("/api/session", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    same_site = await client.post("/api/session", headers={"Origin": "http://test"})
    assert same_site.status_code == 200


async def test_global_budget_blocks_model_calls(db, settings) -> None:
    await ensure_budget_available(db, settings)
    await record_usage(db, None, "chat", Usage("m", 0, 0, settings.daily_budget_usd))
    with pytest.raises(ServiceUnavailable, match="budget"):
        await ensure_budget_available(db, settings)


async def test_guest_daily_quota(db) -> None:
    guest = Guest(id=uuid.uuid4(), expires_at=datetime.now(UTC) + timedelta(days=1))
    db.add(guest)
    await db.commit()
    for _ in range(2):
        await ensure_guest_quota(db, guest.id, "chat", limit=2)
        await record_usage(db, guest.id, "chat", None)
    with pytest.raises(QuotaExceeded):
        await ensure_guest_quota(db, guest.id, "chat", limit=2)
    await ensure_guest_quota(db, guest.id, "upload", limit=2)


@pytest.mark.parametrize(
    ("hops", "header", "expected"),
    [
        (0, "1.1.1.1", "peer"),
        (1, "6.6.6.6, 2.2.2.2", "2.2.2.2"),
        (2, "6.6.6.6, 2.2.2.2, 10.0.0.1", "2.2.2.2"),
        (1, "", "peer"),
    ],
)
def test_client_ip_trusts_only_proxy_appended_addresses(hops, header, expected) -> None:
    from types import SimpleNamespace

    from app.deps import client_ip

    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(settings=SimpleNamespace(forwarded_ip_hops=hops))
        ),
        headers={"x-forwarded-for": header},
        client=SimpleNamespace(host="peer"),
    )
    assert client_ip(request) == expected
