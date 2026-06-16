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

from .principal import Principal
from .verifier import AuthError, TokenVerifier

# Paths that bypass authentication (probes/UI — never a gated data path).
_EXEMPT_PATHS = frozenset({"/health", "/dashboard"})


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


class HeaderIdentityMiddleware(BaseHTTPMiddleware):
    """Pilot-mode identity: take the caller's identity from unverified headers.

    This is deliberately *not* authentication — it trusts the client, which is
    acceptable for a value-proving pilot with no enforcement. The identity is
    used only for attribution and organising (who wrote what, at which scope):

        X-MP-User    -> principal.sub      (default: configured default user)
        X-MP-Tenant  -> principal.tenant   (default: configured default tenant)
        X-MP-Groups  -> principal.groups   (comma-separated; optional)

    When the deployment graduates to enforcement, swap this for
    :class:`BearerAuthMiddleware` (OIDC) — the same header names map onto verified
    claims and nothing downstream changes.
    """

    def __init__(self, app, default_tenant: str = "pilot", default_user: str = "anonymous"):
        super().__init__(app)
        self._default_tenant = default_tenant or "pilot"
        self._default_user = default_user or "anonymous"

    async def dispatch(self, request: Request, call_next):
        if request.url.path in _EXEMPT_PATHS:
            return await call_next(request)
        groups_raw = request.headers.get("x-mp-groups", "")
        request.state.principal = Principal(
            sub=request.headers.get("x-mp-user") or self._default_user,
            tenant=request.headers.get("x-mp-tenant") or self._default_tenant,
            groups=tuple(g.strip() for g in groups_raw.split(",") if g.strip()),
        )
        return await call_next(request)
