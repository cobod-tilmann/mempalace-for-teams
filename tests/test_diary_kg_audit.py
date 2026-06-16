"""Tests for the diary, knowledge-graph, and audit-log tools."""

from __future__ import annotations

from mempalace_teams.audit import AuditLog
from mempalace_teams.auth.principal import Principal
from mempalace_teams.server.context import ToolContext
from mempalace_teams.server.tools import (
    tool_add_drawer,
    tool_diary_read,
    tool_diary_write,
    tool_kg_add,
    tool_kg_invalidate,
    tool_kg_query,
)
from mempalace_teams.tenancy.policy import ScopePolicy

from ._fake_engine import FakeEngine

ALICE = Principal("alice", "acme", ("team:payments", "div:retail", "org:acme"))
BOB = Principal("bob", "acme", ("team:payments", "div:retail", "org:acme"))
DAVE = Principal("dave", "globex", ("team:x", "org:globex"))


def _world():
    engine = FakeEngine()
    policy = ScopePolicy()
    audit = AuditLog()
    ctxs = {
        name: ToolContext(p, engine, policy, audit)
        for name, p in {"alice": ALICE, "bob": BOB, "dave": DAVE}.items()
    }
    return engine, audit, ctxs


# ── diary ────────────────────────────────────────────────────────────────────
def test_diary_is_private_per_principal():
    _e, _a, c = _world()
    tool_diary_write(c["alice"], entry="day one")
    tool_diary_write(c["alice"], entry="day two", topic="work")
    assert tool_diary_read(c["alice"])["count"] == 2
    assert tool_diary_read(c["bob"])["count"] == 0  # diaries never leave their owner


# ── knowledge graph ──────────────────────────────────────────────────────────
def test_kg_private_fact_isolation():
    _e, _a, c = _world()
    tool_kg_add(c["alice"], subject="Max", predicate="loves", object="chess")
    assert tool_kg_query(c["alice"], entity="Max")["count"] == 1
    assert tool_kg_query(c["bob"], entity="Max")["count"] == 0


def test_kg_team_fact_shared_within_team_not_across_tenant():
    _e, _a, c = _world()
    tool_kg_add(c["alice"], subject="Payments", predicate="owns", object="ledger", scope="team")
    assert tool_kg_query(c["bob"], entity="Payments")["count"] == 1  # same team
    assert tool_kg_query(c["dave"], entity="Payments")["count"] == 0  # other enterprise


def test_kg_direction_filter():
    _e, _a, c = _world()
    tool_kg_add(c["alice"], subject="Max", predicate="loves", object="chess")
    assert tool_kg_query(c["alice"], entity="Max", direction="outgoing")["count"] == 1
    assert tool_kg_query(c["alice"], entity="Max", direction="incoming")["count"] == 0
    assert tool_kg_query(c["alice"], entity="chess", direction="incoming")["count"] == 1


def test_kg_invalidate_is_owner_only():
    _e, _a, c = _world()
    tool_kg_add(c["alice"], subject="Max", predicate="injured", object="ankle", scope="team")
    assert tool_kg_query(c["bob"], entity="Max")["count"] == 1
    # Bob can read the team fact but cannot invalidate it (not the owner).
    assert tool_kg_invalidate(c["bob"], subject="Max", predicate="injured", object="ankle")[
        "invalidated"
    ] == 0
    # Alice (owner) can.
    assert tool_kg_invalidate(c["alice"], subject="Max", predicate="injured", object="ankle")[
        "invalidated"
    ] == 1
    assert tool_kg_query(c["bob"], entity="Max")["count"] == 0  # no longer active


# ── audit log ────────────────────────────────────────────────────────────────
def test_audit_records_principal_for_every_write():
    _e, audit, c = _world()
    tool_add_drawer(c["alice"], wing="w", room="r", content="hello")
    tool_diary_write(c["alice"], entry="dear diary")
    tool_kg_add(c["alice"], subject="A", predicate="rel", object="B")
    ops = {(r["operation"], r["sub"]) for r in audit.records}
    assert ("add_drawer", "alice") in ops
    assert ("diary_write", "alice") in ops
    assert ("kg_add", "alice") in ops
    assert all(r["tenant"] == "acme" for r in audit.records)
