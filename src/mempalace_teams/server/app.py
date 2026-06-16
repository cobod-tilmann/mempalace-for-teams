"""Starlette application factory for the team MCP server.

Wiring: ``BearerAuthMiddleware`` authenticates -> the ``/mcp`` route builds a
per-request :class:`ToolContext` from the verified principal -> the dispatch
layer runs the requested tool. ``/health`` is unauthenticated for probes.

The app is stateless across requests (identity rides in on every token), so it
scales horizontally behind a load balancer with no shared session store.
"""

from __future__ import annotations

import json

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from ..audit import AuditLog
from ..auth.middleware import BearerAuthMiddleware, HeaderIdentityMiddleware
from ..auth.verifier import build_verifier
from ..engine import PalaceEngine
from ..tenancy.policy import ScopePolicy
from .context import ToolContext
from .dispatch import handle_request


def _normalize_path(path: str) -> str:
    if not path:
        return "/mcp"
    return path if path.startswith("/") else f"/{path}"


def create_app(config) -> Starlette:
    """Build the ASGI app from a validated :class:`TeamsConfig`."""
    config.validate()

    engine = PalaceEngine(config.palace_path, config.collection_name)
    policy = ScopePolicy(config.scope_writer_groups)
    audit = AuditLog(config.audit_log_path)
    mcp_path = _normalize_path(config.mcp_path)

    # Pilot (open) takes identity from unverified headers; static/oidc verify it.
    if config.auth_mode == "open":
        identity_mw = Middleware(
            HeaderIdentityMiddleware, default_tenant=(config.default_tenant or "pilot")
        )
    else:
        identity_mw = Middleware(BearerAuthMiddleware, verifier=build_verifier(config))

    async def health(_request: Request) -> JSONResponse:
        from .. import __version__

        return JSONResponse(
            {"status": "ok", "service": "mempalace-for-teams", "version": __version__}
        )

    async def mcp(request: Request) -> Response:
        principal = getattr(request.state, "principal", None)
        if principal is None:  # middleware guarantees this, belt-and-suspenders
            return JSONResponse({"error": "unauthorized"}, status_code=401)

        try:
            payload = json.loads(await request.body())
        except (ValueError, UnicodeDecodeError):
            return JSONResponse(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                status_code=400,
            )

        ctx = ToolContext(
            principal=principal, engine=engine, policy=policy, audit=audit, enforce=config.enforce
        )

        if isinstance(payload, list):
            responses = [r for item in payload if (r := handle_request(item, ctx)) is not None]
            return Response(status_code=202) if not responses else JSONResponse(responses)

        response = handle_request(payload, ctx)
        if response is None:
            return Response(status_code=202)
        status = 200 if "result" in response else 400
        return JSONResponse(response, status_code=status)

    async def dashboard(_request: Request) -> HTMLResponse:
        from .dashboard import recent_activity, render_dashboard

        if config.enforce:
            return HTMLResponse(render_dashboard([], config.default_tenant or "", enforced=True))
        rows = recent_activity(engine, where=None, limit=100)
        return HTMLResponse(
            render_dashboard(rows, config.default_tenant or "shared palace", enforced=False)
        )

    return Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/dashboard", dashboard, methods=["GET"]),
            Route(mcp_path, mcp, methods=["POST"]),
        ],
        middleware=[identity_mw],
    )
