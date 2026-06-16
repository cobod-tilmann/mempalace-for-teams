"""Tenancy layer: server-enforced isolation and the enterprise scope ladder.

This package owns the team edition's core guarantee: a caller can only read their
own private drawers plus anything published to a group (team / division /
enterprise) they belong to, and cannot escape that envelope by forging filter
arguments. It is all pure data transformation (build a where-clause, stamp write
metadata, resolve a scope) so it is exhaustively unit-testable without a vector
store.
"""

from .policy import ScopePolicy
from .scoping import (
    GROUP_PREFIX,
    OWNER_KEY,
    RESERVED_METADATA_KEYS,
    SCOPE_KEY,
    SCOPE_PRIVATE,
    TENANT_KEY,
    ScopeError,
    build_read_where,
    build_write_metadata,
    pilot_write_metadata,
    resolve_scope,
    scope_level,
    strip_reserved,
)

__all__ = [
    "ScopePolicy",
    "ScopeError",
    "build_read_where",
    "build_write_metadata",
    "pilot_write_metadata",
    "resolve_scope",
    "scope_level",
    "strip_reserved",
    "GROUP_PREFIX",
    "OWNER_KEY",
    "TENANT_KEY",
    "SCOPE_KEY",
    "SCOPE_PRIVATE",
    "RESERVED_METADATA_KEYS",
]
