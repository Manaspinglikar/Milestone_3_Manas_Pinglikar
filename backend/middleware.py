"""HTTP guards for the demo API: request size and media type.

``POST /api/ask`` accepts a small JSON object only. The middleware rejects
oversized and non-JSON bodies before FastAPI parses or buffers them, so a
binary upload cannot reach the parser or the logs.
"""

from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

MAX_BODY_BYTES = 16 * 1024
TOO_LARGE_MESSAGE = (
    "The request is too large. Questions are limited to 500 characters."
)
UNSUPPORTED_MEDIA_MESSAGE = "Send the question as a JSON object."


class BodyLimitMiddleware:
    """Reject oversized or non-JSON ``POST /api/ask`` requests."""

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    @staticmethod
    def _content_length(scope: Scope) -> int | None:
        for key, value in scope.get("headers", []):
            if key.lower() == b"content-length":
                try:
                    return int(value)
                except ValueError:
                    return None
        return None

    @staticmethod
    def _media_type(scope: Scope) -> str:
        for key, value in scope.get("headers", []):
            if key.lower() == b"content-type":
                return value.decode("latin-1").split(";", 1)[0].strip().lower()
        return ""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or scope.get("path") != "/api/ask"
        ):
            await self.app(scope, receive, send)
            return

        length = self._content_length(scope)
        if length is not None and length > self.max_bytes:
            response = JSONResponse(
                {"detail": TOO_LARGE_MESSAGE}, status_code=413
            )
            await response(scope, receive, send)
            return

        media_type = self._media_type(scope)
        if not (media_type == "application/json" or media_type.endswith("+json")):
            response = JSONResponse(
                {"detail": UNSUPPORTED_MEDIA_MESSAGE}, status_code=415
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


__all__ = [
    "BodyLimitMiddleware",
    "MAX_BODY_BYTES",
    "TOO_LARGE_MESSAGE",
    "UNSUPPORTED_MEDIA_MESSAGE",
]
