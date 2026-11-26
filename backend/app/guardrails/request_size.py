from fastapi import Request
from fastapi.responses import JSONResponse

from app.errors import error_body

MULTIPART_OVERHEAD_BYTES = 64 * 1024


def request_size_middleware(max_body_bytes: int):
    """Refuse bodies whose declared size exceeds the upload limit before reading them."""
    limit = max_body_bytes + MULTIPART_OVERHEAD_BYTES

    async def middleware(request: Request, call_next):
        declared = request.headers.get("content-length")
        if declared is not None:
            if not declared.isdigit():
                return JSONResponse(
                    error_body("invalid_input", "Invalid Content-Length."), status_code=400
                )
            if int(declared) > limit:
                megabytes = max_body_bytes // (1024 * 1024)
                return JSONResponse(
                    error_body("payload_too_large", f"Uploads are limited to {megabytes} MB."),
                    status_code=413,
                )
        return await call_next(request)

    return middleware
