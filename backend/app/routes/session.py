from datetime import datetime

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import create_guest, current_guest, find_guest, set_guest_cookie
from app.config import Settings, get_settings
from app.db import get_session
from app.deps import client_ip, get_rate_limiter
from app.guardrails.rate_limit import RateLimiter
from app.models import Guest
from app.usage import count_operations_today

router = APIRouter(prefix="/session", tags=["session"])

NEW_SESSIONS_PER_IP_PER_HOUR = 5


class Limits(BaseModel):
    questions_per_day: int
    questions_used_today: int
    uploads_per_day: int
    uploads_used_today: int
    max_documents: int
    max_upload_mb: int


class SessionInfo(BaseModel):
    guest_id: str
    expires_at: datetime
    limits: Limits


async def _session_info(guest: Guest, session: AsyncSession, settings: Settings) -> SessionInfo:
    return SessionInfo(
        guest_id=str(guest.id),
        expires_at=guest.expires_at,
        limits=Limits(
            questions_per_day=settings.daily_questions_per_guest,
            questions_used_today=await count_operations_today(session, guest.id, "chat"),
            uploads_per_day=settings.daily_uploads_per_guest,
            uploads_used_today=await count_operations_today(session, guest.id, "upload"),
            max_documents=settings.max_documents_per_guest,
            max_upload_mb=settings.max_upload_bytes // (1024 * 1024),
        ),
    )


@router.post("", response_model=SessionInfo)
async def start_session(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> SessionInfo:
    guest = await find_guest(request, session, settings)
    if guest is None:
        limiter.hit(f"new-session:{client_ip(request)}", NEW_SESSIONS_PER_IP_PER_HOUR, 3600)
        guest = await create_guest(session, settings)
    set_guest_cookie(response, guest, settings)
    return await _session_info(guest, session, settings)


@router.get("", response_model=SessionInfo)
async def get_session_info(
    guest: Guest = Depends(current_guest),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> SessionInfo:
    return await _session_info(guest, session, settings)
