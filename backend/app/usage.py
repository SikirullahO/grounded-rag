import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import QuotaExceeded, ServiceUnavailable
from app.llm.client import Usage
from app.models import UsageEvent

BUDGET_MESSAGE = "The demo has reached its usage budget for now. Please try again later."


def start_of_day(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def start_of_month(now: datetime | None = None) -> datetime:
    return start_of_day(now).replace(day=1)


async def spend_since(session: AsyncSession, since: datetime) -> float:
    total = await session.scalar(
        select(func.coalesce(func.sum(UsageEvent.cost_usd), 0)).where(
            UsageEvent.created_at >= since
        )
    )
    return float(total or 0)


async def ensure_budget_available(session: AsyncSession, settings: Settings) -> None:
    """Refuse new model calls once the global daily or monthly spend cap is reached.

    Concurrent requests can each pass this check, so the cap may be exceeded by
    at most a few requests' worth of spend.
    """
    if await spend_since(session, start_of_day()) >= settings.daily_budget_usd:
        raise ServiceUnavailable(BUDGET_MESSAGE)
    if await spend_since(session, start_of_month()) >= settings.monthly_budget_usd:
        raise ServiceUnavailable(BUDGET_MESSAGE)


async def count_operations_today(session: AsyncSession, guest_id: uuid.UUID, operation: str) -> int:
    count = await session.scalar(
        select(func.count())
        .select_from(UsageEvent)
        .where(
            UsageEvent.guest_id == guest_id,
            UsageEvent.operation == operation,
            UsageEvent.created_at >= start_of_day(),
        )
    )
    return int(count or 0)


async def ensure_guest_quota(
    session: AsyncSession, guest_id: uuid.UUID, operation: str, limit: int
) -> None:
    if await count_operations_today(session, guest_id, operation) >= limit:
        raise QuotaExceeded(
            f"You have reached today's limit of {limit} for this action. "
            "The limit resets at midnight UTC."
        )


async def record_usage(
    session: AsyncSession, guest_id: uuid.UUID | None, operation: str, usage: Usage | None
) -> None:
    session.add(
        UsageEvent(
            guest_id=guest_id,
            operation=operation,
            model=usage.model if usage else "",
            input_tokens=usage.input_tokens if usage else 0,
            output_tokens=usage.output_tokens if usage else 0,
            cost_usd=usage.cost_usd if usage else 0,
        )
    )
    await session.commit()
