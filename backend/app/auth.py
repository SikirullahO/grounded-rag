import base64
import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import get_session
from app.errors import NotAuthenticated
from app.models import Guest

COOKIE_NAME = "rag_guest"


def _signature(guest_id: str, secret: str) -> str:
    digest = hmac.new(secret.encode(), guest_id.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def sign_guest_token(guest_id: uuid.UUID, secret: str) -> str:
    return f"{guest_id}.{_signature(str(guest_id), secret)}"


def verify_guest_token(token: str | None, secret: str) -> uuid.UUID | None:
    if not token or token.count(".") != 1:
        return None
    raw_id, signature = token.split(".")
    if not hmac.compare_digest(signature, _signature(raw_id, secret)):
        return None
    try:
        return uuid.UUID(raw_id)
    except ValueError:
        return None


async def create_guest(session: AsyncSession, settings: Settings) -> Guest:
    guest = Guest(
        id=uuid.uuid4(),
        expires_at=datetime.now(UTC) + timedelta(days=settings.guest_ttl_days),
    )
    session.add(guest)
    await session.commit()
    return guest


async def find_guest(request: Request, session: AsyncSession, settings: Settings) -> Guest | None:
    guest_id = verify_guest_token(
        request.cookies.get(COOKIE_NAME), settings.session_secret.get_secret_value()
    )
    if guest_id is None:
        return None
    guest = await session.get(Guest, guest_id)
    if guest is None or guest.expires_at <= datetime.now(UTC):
        return None
    return guest


def set_guest_cookie(response: Response, guest: Guest, settings: Settings) -> None:
    response.set_cookie(
        COOKIE_NAME,
        sign_guest_token(guest.id, settings.session_secret.get_secret_value()),
        max_age=settings.guest_ttl_days * 24 * 3600,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/",
    )


async def current_guest(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Guest:
    guest = await find_guest(request, session, settings)
    if guest is None:
        raise NotAuthenticated("Your session has expired. Start a new session to continue.")
    return guest
