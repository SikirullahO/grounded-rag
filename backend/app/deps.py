from fastapi import Request

from app.guardrails.rate_limit import RateLimiter
from app.llm.client import OpenAIService


def get_rate_limiter(request: Request) -> RateLimiter:
    return request.app.state.rate_limiter


def get_llm(request: Request) -> OpenAIService:
    return request.app.state.llm


def client_ip(request: Request) -> str:
    """Client address for rate limiting.

    Behind N trusted reverse proxies, the real client is the N-th address from the right of
    X-Forwarded-For; anything further left is client-controlled and must not be trusted.
    """
    hops = request.app.state.settings.forwarded_ip_hops
    if hops > 0:
        forwarded = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",")]
        forwarded = [part for part in forwarded if part]
        if len(forwarded) >= hops:
            return forwarded[-hops]
    return request.client.host if request.client else "unknown"
