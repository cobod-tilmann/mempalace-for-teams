"""Acceptance test: server-enforced isolation.

The bar this suite holds the server to:

    Two principals. User A cannot read User B's private data even by forging the
    filter. Team-visible data is shared within a tenant but never across tenants.
    A principal can only delete what they own.

These run the *real* tool handlers and the *real* scoping logic against an
in-memory store, so a regression in the where-clause construction fails here.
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
from mempalace_teams.tenancy.policy import TeamPolicy

from ._fake_engine import FakeEngine

ALICE = Principal(sub="alice", tenant="acme", groups=("eng",))
BOB = Principal(sub="bob", tenant="acme", groups=("eng",))
CAROL = Principal(sub="carol", tenant="globex", groups=("eng",))  # different tenant


def _world():
    """A shared palace with three principals' contexts over it."""
    engine = FakeEngine()
    policy = TeamPolicy()  # permissive: any tenant member may publish team content
    return (
        engine,
        ToolContext(ALICE, engine, policy),
        ToolContext(BOB, engine, policy),
        ToolContext(CAROL, engine, policy),
    )


def test_private_drawer_is_invisible_to_other_users():
    _engine, alice, bob, _carol = _world()
    tool_add_drawer(alice, wing="alice-notes", room="secrets", content="alice private secret")

    # Bob, same tenant, plain search: must not see Alice's private drawer.
    assert tool_search(bob, query="secret")["count"] == 0
    # Alice sees her own.
    assert tool_search(alice, query="secret")["count"] == 1


def test_forging_the_wing_filter_does_not_break_isolation():
    _engine, alice, bob, _carol = _world()
    tool_add_drawer(alice, wing="alice-notes", room="secrets", content="alice private secret")

    # Bob forges Alice's exact wing — the ownership clause is still ANDed in.
    forged = tool_search(bob, query="secret", wing="alice-notes")
    assert forged["count"] == 0


def test_get_by_exact_id_still_enforces_ownership():
    _engine, alice, bob, _carol = _world()
    added = tool_add_drawer(alice, wing="alice-notes", room="secrets", content="alice private secret")
    drawer_id = added["drawer_id"]

    # Bob knows the exact id but cannot fetch it.
    assert "error" in tool_get_drawer(bob, drawer_id=drawer_id)
    # Alice can.
    assert tool_get_drawer(alice, drawer_id=drawer_id)["content"] == "alice private secret"


def test_team_visibility_is_shared_within_tenant():
    _engine, alice, bob, carol = _world()
    tool_add_drawer(
        alice, wing="team-kb", room="runbooks", content="shared runbook", visibility="team"
    )

    # Bob (same tenant) sees the team drawer.
    assert tool_search(bob, query="runbook")["count"] == 1
    # Carol (different tenant) does NOT.
    assert tool_search(carol, query="runbook")["count"] == 0


def test_delete_is_owner_only():
    _engine, alice, bob, _carol = _world()
    added = tool_add_drawer(
        alice, wing="team-kb", room="runbooks", content="shared runbook", visibility="team"
    )
    drawer_id = added["drawer_id"]

    # Bob can read it (team) but cannot delete it (not owner).
    assert tool_search(bob, query="runbook")["count"] == 1
    assert tool_delete_drawer(bob, drawer_id=drawer_id)["success"] is False

    # Alice (owner) can delete it.
    assert tool_delete_drawer(alice, drawer_id=drawer_id)["success"] is True
    assert tool_search(bob, query="runbook")["count"] == 0


def test_team_write_requires_permission_when_restricted():
    engine = FakeEngine()
    restricted = TeamPolicy(writer_groups=("publishers",))  # alice is only in "eng"
    alice = ToolContext(ALICE, engine, restricted)

    res = tool_add_drawer(
        alice, wing="team-kb", room="runbooks", content="x", visibility="team"
    )
    assert res["success"] is False
    assert "permitted" in res["error"]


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
