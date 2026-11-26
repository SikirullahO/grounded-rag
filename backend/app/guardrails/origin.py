from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

from app.errors import error_body

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def origin_allowed(origin: str, host: str | None, allowed_origins: list[str]) -> bool:
    if origin in allowed_origins:
        return True
    return bool(host) and urlsplit(origin).netloc.lower() == host.lower()


def origin_check_middleware(allowed_origins: list[str]):
    """Reject cross-site state-changing requests (defence in depth on top of SameSite cookies)."""

    async def middleware(request: Request, call_next):
        origin = request.headers.get("origin")
        if (
            request.method in UNSAFE_METHODS
            and origin
            and not origin_allowed(origin, request.headers.get("host"), allowed_origins)
        ):
            return JSONResponse(
                error_body("forbidden", "Cross-site request rejected."), status_code=403
            )
        return await call_next(request)

    return middleware
