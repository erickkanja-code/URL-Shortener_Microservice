"""HTTP middleware: code that runs around every request.

`log_requests` writes one structured log line per request, logs security
warnings for rejected requests, and turns unhandled errors into a logged,
generic 500 response.
"""

import logging
import time
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from app.core.logging import SECURITY_LOGGER_NAME

logger = logging.getLogger("app.requests")
security_logger = logging.getLogger(SECURITY_LOGGER_NAME)

# Responses that mean a client was refused: not logged in, not allowed,
# or sending too many requests.
SECURITY_STATUS_CODES = {401, 403, 429}


async def log_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Run the request, then log what happened to it.

    - An unhandled exception is logged at ERROR level with its traceback,
      and the client gets a plain 500 with no internal details.
    - A 401, 403 or 429 is logged as a security warning.
    - Every request is logged with its method, path, status and duration.
    """
    start = time.perf_counter()
    request_info = {
        "method": request.method,
        "path": request.url.path,
        "client_ip": request.client.host if request.client else None,
    }

    try:
        response = await call_next(request)
    except Exception:
        logger.exception("unhandled error", extra={**request_info, "status_code": 500})
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    if response.status_code in SECURITY_STATUS_CODES:
        security_logger.warning(
            "request refused", extra={**request_info, "status_code": response.status_code}
        )

    logger.info(
        "request handled",
        extra={
            **request_info,
            "status_code": response.status_code,
            "duration_ms": round((time.perf_counter() - start) * 1000, 1),
        },
    )
    return response