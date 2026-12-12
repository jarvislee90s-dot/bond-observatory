from __future__ import annotations

import hmac
import re

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware


ALLOWED_ORIGIN_PATTERN = r"^(tauri://localhost|https?://tauri\.localhost|http://(127\.0\.0\.1|localhost)(:\d+)?)$"
ALLOWED_ORIGINS_REGEX = re.compile(ALLOWED_ORIGIN_PATTERN)
FORBIDDEN = {"detail": "Forbidden: invalid local token or origin"}


class LocalSecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.url.path == "/api/health" and request.method == "GET":
            return await call_next(request)
        origin = request.headers.get("origin")
        if origin is not None and not ALLOWED_ORIGINS_REGEX.fullmatch(origin):
            return JSONResponse(FORBIDDEN, status_code=403)
        if request.method == "OPTIONS":
            return await call_next(request)
        supplied = request.headers.get("x-local-token", "")
        expected = request.app.state.local_token
        if not supplied or not hmac.compare_digest(supplied, expected):
            return JSONResponse(FORBIDDEN, status_code=403)
        return await call_next(request)
