"""Unit tests for the scope-ladder tenancy logic."""

from __future__ import annotations

import pytest

from mempalace_teams.auth.principal import Principal
from mempalace_teams.tenancy.policy import ScopePolicy
from mempalace_teams.tenancy.scoping import (
    OWNER_KEY,
    SCOPE_KEY,
    SCOPE_PRIVATE,
    TENANT_KEY,
    ScopeError,
    build_read_where,
    build_write_metadata,
    resolve_scope,
    scope_level,
    strip_reserved,
)

ALICE = Principal(
    sub="alice", tenant="acme", groups=("team:payments", "div:retail", "org:acme")
)


# ── read scope ────────────────────────────────────────────────────────────--
def test_read_where_pins_tenant_and_scope():
    where = build_read_where(ALICE)
    clauses = where["$and"]
    assert {TENANT_KEY: "acme"} in clauses
    or_clause = next(c for c in clauses if "$or" in c)
    branches = or_clause["$or"]
    assert {"$and": [{SCOPE_KEY: SCOPE_PRIVATE}, {OWNER_KEY: "alice"}]} in branches
    assert {SCOPE_KEY: {"$in": list(ALICE.groups)}} in branches


def test_read_where_no_groups_has_only_private_branch():
    loner = Principal(sub="x", tenant="acme")
    clauses = build_read_where(loner)["$and"]
    assert clauses[1] == {"$and": [{SCOPE_KEY: SCOPE_PRIVATE}, {OWNER_KEY: "x"}]}


def test_read_where_narrows_with_wing_room():
    clauses = build_read_where(ALICE, wing="proj-17", room="decisions")["$and"]
    assert {"wing": "proj-17"} in clauses
    assert {"room": "decisions"} in clauses
    assert {TENANT_KEY: "acme"} in clauses


# ── scope resolution ────────────────────────────────────────────────────────
def test_resolve_private_aliases():
    for val in (None, "", "private", "mine", "ME"):
        assert resolve_scope(ALICE, val) == SCOPE_PRIVATE


def test_resolve_symbolic_levels():
    assert resolve_scope(ALICE, "team") == "team:payments"
    assert resolve_scope(ALICE, "division") == "div:retail"
    assert resolve_scope(ALICE, "div") == "div:retail"
    assert resolve_scope(ALICE, "enterprise") == "org:acme"


def test_resolve_explicit_group_requires_membership():
    assert resolve_scope(ALICE, "team:payments") == "team:payments"
    with pytest.raises(ScopeError):
        resolve_scope(ALICE, "team:custody")  # alice is not in it


def test_resolve_missing_level():
    loner = Principal(sub="x", tenant="acme", groups=("org:acme",))
    with pytest.raises(ScopeError):
        resolve_scope(loner, "team")  # no team group to publish to


def test_resolve_ambiguous_level():
    multi = Principal(sub="m", tenant="acme", groups=("div:retail", "div:custody"))
    with pytest.raises(ScopeError):
        resolve_scope(multi, "division")  # which division?


def test_scope_level():
    assert scope_level(SCOPE_PRIVATE) == "private"
    assert scope_level("team:payments") == "team"
    assert scope_level("div:retail") == "division"
    assert scope_level("org:acme") == "enterprise"
    assert scope_level("weird:thing") == "custom"


# ── write stamping ──────────────────────────────────────────────────────────
def test_write_metadata_stamps_owner_tenant_scope():
    meta = build_write_metadata(ALICE, wing="w", room="r")
    assert meta[OWNER_KEY] == "alice"
    assert meta[TENANT_KEY] == "acme"
    assert meta[SCOPE_KEY] == SCOPE_PRIVATE


def test_write_metadata_resolves_symbolic_scope():
    meta = build_write_metadata(ALICE, wing="w", room="r", scope="team")
    assert meta[SCOPE_KEY] == "team:payments"


def test_write_metadata_strips_client_reserved_keys():
    meta = build_write_metadata(
        ALICE,
        wing="w",
        room="r",
        extra={OWNER_KEY: "bob", TENANT_KEY: "evilcorp", SCOPE_KEY: "org:acme", "src": "x"},
    )
    assert meta[OWNER_KEY] == "alice"
    assert meta[TENANT_KEY] == "acme"
    assert meta[SCOPE_KEY] == SCOPE_PRIVATE  # client-supplied scope ignored
    assert meta["src"] == "x"


# ── per-level write policy ───────────────────────────────────────────────────
def test_policy_team_open_division_gated():
    policy = ScopePolicy({"division": ["div-publishers"], "enterprise": ["stewards"]})
    assert policy.can_write(ALICE, "team:payments") is True  # team always open
    assert policy.can_write(ALICE, "div:retail") is False  # alice not a publisher
    pub = Principal(sub="p", tenant="acme", groups=("div:retail", "div-publishers"))
    assert policy.can_write(pub, "div:retail") is True


def test_policy_unconfigured_level_open_to_members():
    assert ScopePolicy().can_write(ALICE, "org:acme") is True


def test_write_metadata_blocks_gated_scope():
    policy = ScopePolicy({"enterprise": ["stewards"]})
    with pytest.raises(ScopeError):
        build_write_metadata(ALICE, wing="w", room="r", scope="enterprise", policy=policy)
    steward = Principal(sub="s", tenant="acme", groups=("org:acme", "stewards"))
    meta = build_write_metadata(steward, wing="w", room="r", scope="enterprise", policy=policy)
    assert meta[SCOPE_KEY] == "org:acme"


def test_strip_reserved():
    assert strip_reserved({OWNER_KEY: "x", "keep": 1}) == {"keep": 1}
    assert strip_reserved(None) == {}
