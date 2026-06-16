"""Unit tests for the pure tenancy-scoping logic."""

from __future__ import annotations

import pytest

from mempalace_teams.auth.principal import Principal
from mempalace_teams.tenancy.policy import TeamPolicy
from mempalace_teams.tenancy.scoping import (
    OWNER_KEY,
    TENANT_KEY,
    VISIBILITY_KEY,
    VISIBILITY_PRIVATE,
    VISIBILITY_TEAM,
    ScopeError,
    build_read_where,
    build_write_metadata,
    strip_reserved,
)

ALICE = Principal(sub="alice", tenant="acme", groups=("eng",))


def test_read_where_always_pins_tenant_and_visibility():
    where = build_read_where(ALICE)
    clauses = where["$and"]
    assert {TENANT_KEY: "acme"} in clauses
    # the visibility OR must be present
    or_clause = next(c for c in clauses if "$or" in c)
    assert {VISIBILITY_KEY: VISIBILITY_TEAM} in or_clause["$or"]


def test_read_where_narrows_with_wing_room():
    where = build_read_where(ALICE, wing="proj-17", room="decisions")
    clauses = where["$and"]
    assert {"wing": "proj-17"} in clauses
    assert {"room": "decisions"} in clauses
    # narrowing never removes the tenant pin
    assert {TENANT_KEY: "acme"} in clauses


def test_write_metadata_stamps_owner_and_tenant_from_principal():
    meta = build_write_metadata(ALICE, wing="w", room="r")
    assert meta[OWNER_KEY] == "alice"
    assert meta[TENANT_KEY] == "acme"
    assert meta[VISIBILITY_KEY] == VISIBILITY_PRIVATE


def test_write_metadata_strips_client_supplied_reserved_keys():
    # A client trying to smuggle owner/tenant/visibility must be ignored.
    meta = build_write_metadata(
        ALICE,
        wing="w",
        room="r",
        extra={OWNER_KEY: "bob", TENANT_KEY: "evilcorp", VISIBILITY_KEY: "team", "src": "x"},
    )
    assert meta[OWNER_KEY] == "alice"
    assert meta[TENANT_KEY] == "acme"
    assert meta[VISIBILITY_KEY] == VISIBILITY_PRIVATE
    assert meta["src"] == "x"  # non-reserved extras survive


def test_team_visibility_requires_policy_permission():
    locked = TeamPolicy(writer_groups=("publishers",))
    with pytest.raises(ScopeError):
        build_write_metadata(ALICE, wing="w", room="r", visibility=VISIBILITY_TEAM, policy=locked)

    allowed = TeamPolicy(writer_groups=("eng",))
    meta = build_write_metadata(
        ALICE, wing="w", room="r", visibility=VISIBILITY_TEAM, policy=allowed
    )
    assert meta[VISIBILITY_KEY] == VISIBILITY_TEAM


def test_unknown_visibility_rejected():
    with pytest.raises(ScopeError):
        build_write_metadata(ALICE, wing="w", room="r", visibility="public")


def test_strip_reserved():
    assert strip_reserved({OWNER_KEY: "x", "keep": 1}) == {"keep": 1}
    assert strip_reserved(None) == {}
