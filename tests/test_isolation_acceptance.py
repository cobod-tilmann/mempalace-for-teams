"""Acceptance test: server-enforced isolation across the enterprise scope ladder.

The bar this suite holds the server to:

    A caller sees only their own private drawers plus anything published to a
    group (team / division / enterprise) they belong to. Publishing to a
    division fans down to every team under it (rollup). Nothing ever crosses the
    enterprise (tenant) boundary. A caller can only delete what they own — and
    can only publish to a scope they belong to.

These run the *real* tool handlers and the *real* scoping logic against an
in-memory store, so a regression in the where-clause construction fails here.

Org used in the tests (one enterprise = acme; a second = globex for the wall):

    acme
    ├── div:retail
    │   ├── team:payments   (alice, bob)
    │   └── team:lending    (erin)
    └── div:custody
        └── team:custody    (carol)
    globex
    └── ... (dave)
"""

from __future__ import annotations

from mempalace_teams.auth.principal import Principal
from mempalace_teams.server.context import ToolContext
from mempalace_teams.server.tools import (
    tool_add_drawer,
    tool_delete_drawer,
    tool_get_drawer,
    tool_search,
)
from mempalace_teams.tenancy.policy import ScopePolicy

from ._fake_engine import FakeEngine

PRINCIPALS = {
    "alice": Principal("alice", "acme", ("team:payments", "div:retail", "org:acme")),
    "bob": Principal("bob", "acme", ("team:payments", "div:retail", "org:acme")),
    "erin": Principal("erin", "acme", ("team:lending", "div:retail", "org:acme")),
    "carol": Principal("carol", "acme", ("team:custody", "div:custody", "org:acme")),
    "dave": Principal("dave", "globex", ("team:x", "div:y", "org:globex")),
}


def _world(policy=None):
    """A shared palace plus a ToolContext per principal over it."""
    engine = FakeEngine()
    policy = policy or ScopePolicy()  # permissive: any member may publish at any level
    ctxs = {name: ToolContext(p, engine, policy) for name, p in PRINCIPALS.items()}
    return engine, ctxs


def _count(ctx):
    return tool_search(ctx, query="x")["count"]


# ── private ─────────────────────────────────────────────────────────────────
def test_private_is_owner_only():
    _e, c = _world()
    tool_add_drawer(c["alice"], wing="notes", room="secrets", content="alice secret")
    assert _count(c["alice"]) == 1
    assert _count(c["bob"]) == 0  # same team, still cannot see a private drawer


def test_forging_the_wing_filter_does_not_break_isolation():
    _e, c = _world()
    tool_add_drawer(c["alice"], wing="notes", room="secrets", content="alice secret")
    assert tool_search(c["bob"], query="x", wing="notes")["count"] == 0


def test_get_by_exact_id_still_enforces_scope():
    _e, c = _world()
    did = tool_add_drawer(c["alice"], wing="notes", room="s", content="alice secret")["drawer_id"]
    assert "error" in tool_get_drawer(c["bob"], drawer_id=did)
    assert tool_get_drawer(c["alice"], drawer_id=did)["content"] == "alice secret"


# ── team scope ──────────────────────────────────────────────────────────────
def test_team_scope_visible_to_team_only():
    _e, c = _world()
    tool_add_drawer(c["alice"], wing="kb", room="r", content="team note", scope="team")
    assert _count(c["bob"]) == 1  # same team
    assert _count(c["erin"]) == 0  # different team, same division
    assert _count(c["carol"]) == 0  # different division
    assert _count(c["dave"]) == 0  # different enterprise


# ── division scope: the teams-of-teams rollup ───────────────────────────────
def test_division_scope_fans_down_to_all_teams_in_division():
    _e, c = _world()
    tool_add_drawer(c["alice"], wing="kb", room="r", content="division note", scope="division")
    assert _count(c["bob"]) == 1  # same team, in division
    assert _count(c["erin"]) == 1  # DIFFERENT team, SAME division -> rollup
    assert _count(c["carol"]) == 0  # different division
    assert _count(c["dave"]) == 0  # different enterprise


# ── enterprise scope ────────────────────────────────────────────────────────
def test_enterprise_scope_visible_to_whole_enterprise():
    _e, c = _world()
    tool_add_drawer(c["alice"], wing="kb", room="r", content="org note", scope="enterprise")
    assert _count(c["bob"]) == 1
    assert _count(c["erin"]) == 1
    assert _count(c["carol"]) == 1  # different division, still in enterprise
    assert _count(c["dave"]) == 0  # different enterprise -> walled off


# ── the enterprise wall ─────────────────────────────────────────────────────
def test_cross_enterprise_wall_both_directions():
    _e, c = _world()
    tool_add_drawer(c["alice"], wing="kb", room="r", content="acme org note", scope="enterprise")
    tool_add_drawer(c["dave"], wing="kb", room="r", content="globex org note", scope="enterprise")
    assert _count(c["alice"]) == 1
    assert _count(c["dave"]) == 1
    assert all("globex" not in r["content"] for r in tool_search(c["alice"], query="x")["results"])
    assert all("acme" not in r["content"] for r in tool_search(c["dave"], query="x")["results"])


# ── publishing constraints ───────────────────────────────────────────────────
def test_cannot_publish_to_a_scope_you_are_not_in():
    _e, c = _world()
    res = tool_add_drawer(c["alice"], wing="kb", room="r", content="x", scope="team:custody")
    assert res["success"] is False
    assert "not a member" in res["error"]


def test_division_publish_gated_by_policy():
    _e, c = _world(ScopePolicy({"division": ["div-publishers"]}))
    # alice is in div:retail but is not a div-publisher
    blocked = tool_add_drawer(c["alice"], wing="kb", room="r", content="x", scope="division")
    assert blocked["success"] is False
    # a publisher in the same division can
    pub = ToolContext(
        Principal("p", "acme", ("team:payments", "div:retail", "div-publishers", "org:acme")),
        c["alice"].engine,
        c["alice"].policy,
    )
    assert tool_add_drawer(pub, wing="kb", room="r", content="x", scope="division")["success"] is True


def test_delete_is_owner_only():
    _e, c = _world()
    did = tool_add_drawer(
        c["alice"], wing="kb", room="r", content="division note", scope="division"
    )["drawer_id"]
    assert _count(c["erin"]) == 1  # erin can read it (division rollup)
    assert tool_delete_drawer(c["erin"], drawer_id=did)["success"] is False  # but not delete
    assert tool_delete_drawer(c["alice"], drawer_id=did)["success"] is True  # owner can
    assert _count(c["erin"]) == 0


# Allow running without pytest: `python -m tests.test_isolation_acceptance`
if __name__ == "__main__":
    import traceback

    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failures = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception:
            failures += 1
            print(f"FAIL {fn.__name__}")
            traceback.print_exc()
    print(f"\n{len(fns) - failures}/{len(fns)} passed")
    raise SystemExit(1 if failures else 0)
