"""Starlette middleware that authenticates every MCP request.

Sits in front of the ``/mcp`` route. It extracts the bearer token, verifies it,
and stashes the resulting :class:`Principal` on ``request.state.principal`` for
the route handler. Unauthenticated requests get a flat 401 — they never reach
the dispatch layer, so no tool ever runs without a verified caller.

``/health`` is exempt so liveness/readiness probes need no credentials.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from .verifier import AuthError, TokenVerifier

# Paths that bypass authentication (probes only — never a data path).
_EXEMPT_PATHS = frozenset({"/health"})


def _extract_bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


class BearerAuthMiddleware(BaseHTTPMiddleware):
    """Authenticate requests with a :class:`TokenVerifier`."""

    def __init__(self, app, verifier: TokenVerifier):
        super().__init__(app)
        self._verifier = verifier

    async def dispatch(self, request: Request, call_next):
        if request.url.path in _EXEMPT_PATHS:
            return await call_next(request)

        token = _extract_bearer(request)
        if token is None:
            return JSONResponse(
                {"error": "missing or malformed Authorization header"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )

        try:
            principal = self._verifier.verify(token)
        except AuthError:
            return JSONResponse(
                {"error": "unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )

        request.state.principal = principal
        return await call_next(request)
