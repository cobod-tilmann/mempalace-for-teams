"""Tenancy layer: server-enforced isolation and the visibility model.

This package owns the single most important guarantee of the team edition: a
caller can only ever read their own private drawers plus their team's shared
drawers, and cannot escape that envelope by forging filter arguments. All of it
is pure data transformation (build a where-clause, stamp write metadata) so it is
exhaustively unit-testable without a live vector store.
"""

from .policy import TeamPolicy
from .scoping import (
    METADATA_KEYS,
    RESERVED_METADATA_KEYS,
    VISIBILITY_PRIVATE,
    VISIBILITY_TEAM,
    VISIBILITY_VALUES,
    ScopeError,
    build_read_where,
    build_write_metadata,
    strip_reserved,
)

__all__ = [
    "TeamPolicy",
    "ScopeError",
    "build_read_where",
    "build_write_metadata",
    "strip_reserved",
    "METADATA_KEYS",
    "RESERVED_METADATA_KEYS",
    "VISIBILITY_PRIVATE",
    "VISIBILITY_TEAM",
    "VISIBILITY_VALUES",
]
