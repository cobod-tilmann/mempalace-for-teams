"""Tests for pilot mode (enforce=False): value-first, no ACL gate.

Pilot mode tags every write with who/scope (for attribution + the dashboard) but
does NOT enforce isolation — reads see the whole shared pool. Identity comes from
unverified headers.
"""

from __future__ import annotations

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from mempalace_teams.auth.middleware import HeaderIdentityMiddleware
from mempalace_teams.auth.principal import Principal
from mempalace_teams.server.context import ToolContext
from mempalace_teams.server.dashboard import recent_activity, render_dashboard
from mempalace_teams.server.tools import (
    tool_add_drawer,
    tool_kg_add,
    tool_kg_query,
    tool_search,
)
from mempalace_teams.tenancy.policy import ScopePolicy

from ._fake_engine import FakeEngine


def _pilot_ctx(engine, sub, tenant="pilot", groups=()):
    return ToolContext(
        Principal(sub, tenant, tuple(groups)), engine, ScopePolicy(), None, enforce=False
    )


# ── pilot behaviour ──────────────────────────────────────────────────────────
def test_pilot_writes_are_tagged_but_not_gated():
    eng = FakeEngine()
    # Alice has NO groups, yet can "publish" at team scope in pilot — the scope is
    # just a label here, stamped verbatim, no membership/policy check.
    res = tool_add_drawer(_pilot_ctx(eng, "alice"), wing="kb", room="r", content="x", scope="team")
    assert res["success"] is True
    assert res["scope"] == "team"


def test_pilot_search_sees_the_whole_pool():
    eng = FakeEngine()
    tool_add_drawer(_pilot_ctx(eng, "alice"), wing="kb", room="r", content="alice note")
    # Bob sees Alice's drawer in pilot — no enforcement.
    assert tool_search(_pilot_ctx(eng, "bob"), query="x")["count"] == 1


def test_pilot_kg_visible_across_users():
    eng = FakeEngine()
    tool_kg_add(_pilot_ctx(eng, "alice"), subject="Max", predicate="loves", object="chess")
    assert tool_kg_query(_pilot_ctx(eng, "bob"), entity="Max")["count"] == 1


# ── dashboard ────────────────────────────────────────────────────────────────
def test_dashboard_shows_who_wrote_what():
    eng = FakeEngine()
    tool_add_drawer(_pilot_ctx(eng, "alice"), wing="kb", room="r", content="hello world", scope="team")
    rows = recent_activity(eng, where=None, limit=10)
    assert len(rows) == 1
    assert rows[0]["who"] == "alice"
    assert rows[0]["scope"] == "team"
    page = render_dashboard(rows, "shared", enforced=False)
    assert "alice" in page and "hello world" in page


def test_dashboard_disabled_under_enforcement():
    assert "disabled" in render_dashboard([], "acme", enforced=True).lower()


# ── header identity middleware ───────────────────────────────────────────────
def _whoami_app():
    async def whoami(request: Request):
        p = request.state.principal
        return JSONResponse({"sub": p.sub, "tenant": p.tenant, "groups": list(p.groups)})

    return Starlette(
        routes=[Route("/whoami", whoami)],
        middleware=[Middleware(HeaderIdentityMiddleware, default_tenant="pilot")],
    )


def test_header_identity_defaults_when_absent():
    d = TestClient(_whoami_app()).get("/whoami").json()
    assert d["sub"] == "anonymous"
    assert d["tenant"] == "pilot"


def test_header_identity_from_headers():
    d = TestClient(_whoami_app()).get(
        "/whoami",
        headers={"X-MP-User": "alice", "X-MP-Tenant": "acme", "X-MP-Groups": "team:payments, div:retail"},
    ).json()
    assert d["sub"] == "alice"
    assert d["tenant"] == "acme"
    assert d["groups"] == ["team:payments", "div:retail"]
