from fastapi import Request

from app.guardrails.rate_limit import RateLimiter
from app.llm.client import OpenAIService


def get_rate_limiter(request: Request) -> RateLimiter:
    return request.app.state.rate_limiter


def get_llm(request: Request) -> OpenAIService:
    return request.app.state.llm


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"
