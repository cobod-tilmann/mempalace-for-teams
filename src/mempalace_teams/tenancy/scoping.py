"""Server-enforced isolation and the enterprise scope ladder.

The team edition stores everything in one MemPalace collection. Isolation is not
a separate database per user — it is server-controlled metadata on every drawer,
plus a where-clause the server *always* ANDs into every read.

Each drawer carries three server-controlled fields:

    owner    the principal's ``sub`` — who wrote the drawer
    tenant   the principal's enterprise/org — the HARD isolation boundary
    scope    where the drawer is published (the soft, in-enterprise visibility)

``scope`` is a ladder, not a flag:

    private  ->  team:<id>  ->  div:<id>  ->  org:<id>

* ``private`` (the sentinel :data:`SCOPE_PRIVATE`) is owner-only.
* everything else is a **group id straight from the OIDC ``groups`` claim**, using
  a naming convention (``team:`` / ``div:`` / ``org:``) so the server can map a
  symbolic level ("team" / "division" / "enterprise") to *this caller's* concrete
  group. The server stores no separate org tree.

The two guarantees this module provides:

1. **Reads cannot widen.** :func:`build_read_where` produces
   ``tenant == me  AND  ( (scope == private AND owner == me)  OR  scope ∈ my_groups )``.
   Client-supplied ``wing``/``room`` filters are appended to the same ``$and``, so
   they can only *narrow*. A forged ``wing`` is still ANDed with the scope clause.
   Rollup is automatic: because a token lists the caller's *whole* membership
   (``[team:payments, div:retail, org:acme]``), a drawer scoped to ``div:retail``
   matches every member of that division — no tree walk.

2. **Writes cannot self-assign.** :func:`build_write_metadata` strips any
   client-supplied ``owner``/``tenant``/``scope`` and re-derives them. The target
   scope must be one the caller belongs to (:func:`resolve_scope`), and publishing
   at wider scopes is gated by :class:`~mempalace_teams.tenancy.policy.ScopePolicy`.

These are pure functions over dicts; the vector store performs the actual
filtering. This is the security-critical core of the team edition.
"""

from __future__ import annotations

from typing import Mapping

# ── Metadata field names (server-controlled) ────────────────────────────────
OWNER_KEY = "owner"
TENANT_KEY = "tenant"
SCOPE_KEY = "scope"

#: Fields the server owns absolutely. Any client-supplied value is discarded.
RESERVED_METADATA_KEYS = frozenset({OWNER_KEY, TENANT_KEY, SCOPE_KEY})

# ── The scope ladder ────────────────────────────────────────────────────────
#: Owner-only sentinel (not a group).
SCOPE_PRIVATE = "private"

#: Group-id naming convention: ``<prefix><id>``. The level is read off the prefix.
GROUP_PREFIX = {"team": "team:", "division": "div:", "enterprise": "org:"}
_PREFIX_LEVEL = {prefix: level for level, prefix in GROUP_PREFIX.items()}

#: Accepted symbolic scope inputs -> canonical level (or "private").
_SYMBOL_ALIAS = {
    "private": "private",
    "mine": "private",
    "me": "private",
    "team": "team",
    "division": "division",
    "div": "division",
    "enterprise": "enterprise",
    "org": "enterprise",
    "organisation": "enterprise",
    "organization": "enterprise",
}


class ScopeError(Exception):
    """Raised when a request would violate the tenancy/scope model.

    e.g. publishing to a group you do not belong to, an ambiguous symbolic level,
    or a scope the write policy forbids. Surfaces to the client as a tool-level
    error (the caller is authenticated, just not permitted *this* action).
    """


def scope_level(scope: str) -> str:
    """Return the level name of a concrete scope value.

    ``"private"`` -> ``"private"``; ``"div:retail"`` -> ``"division"``; an
    unrecognised prefix -> ``"custom"``.
    """
    if scope == SCOPE_PRIVATE:
        return "private"
    for prefix, level in _PREFIX_LEVEL.items():
        if scope.startswith(prefix):
            return level
    return "custom"


def strip_reserved(meta: Mapping | None) -> dict:
    """Return a copy of ``meta`` with all server-controlled keys removed."""
    if not meta:
        return {}
    return {k: v for k, v in meta.items() if k not in RESERVED_METADATA_KEYS}


def resolve_scope(principal, requested: str | None) -> str:
    """Resolve a requested scope (symbolic or explicit) to a concrete value.

    * ``None`` / empty / ``"private"`` / ``"mine"`` -> :data:`SCOPE_PRIVATE`.
    * a symbolic level (``"team"``/``"division"``/``"enterprise"``) -> the
      caller's single group of that type. Raises if they have none (nothing to
      publish to) or more than one (ambiguous — pass an explicit id).
    * an explicit group id -> returned only if the caller is a member.

    The membership requirement is the baseline: you can only publish to a scope
    you belong to. (The per-level *publisher* gate is :class:`ScopePolicy`.)
    """
    if requested is None:
        return SCOPE_PRIVATE
    s = str(requested).strip()
    if not s:
        return SCOPE_PRIVATE

    level = _SYMBOL_ALIAS.get(s.lower())
    if level == "private":
        return SCOPE_PRIVATE
    if level is not None:
        prefix = GROUP_PREFIX[level]
        matches = [g for g in principal.groups if g.startswith(prefix)]
        if not matches:
            raise ScopeError(f"you have no {level} group to publish to")
        if len(matches) > 1:
            raise ScopeError(
                f"ambiguous {level} scope ({sorted(matches)}); pass an explicit group id"
            )
        return matches[0]

    # Explicit group id — must be one the caller belongs to.
    if s in principal.groups:
        return s
    raise ScopeError(f"cannot publish to scope {requested!r}: not a member, or unknown level")


def build_read_where(principal, wing: str | None = None, room: str | None = None) -> dict:
    """Build the ChromaDB ``where`` clause for a read by ``principal``.

    Restricts to the caller's tenant and to drawers they may see: their own
    private drawers, or anything scoped to a group they belong to. ``wing``/
    ``room`` are optional narrowing filters and cannot broaden access.
    """
    visibility_branches = [
        {"$and": [{SCOPE_KEY: SCOPE_PRIVATE}, {OWNER_KEY: principal.sub}]},
    ]
    if principal.groups:
        visibility_branches.append({SCOPE_KEY: {"$in": list(principal.groups)}})
    visibility = (
        visibility_branches[0]
        if len(visibility_branches) == 1
        else {"$or": visibility_branches}
    )

    clauses = [{TENANT_KEY: principal.tenant}, visibility]
    if wing is not None:
        clauses.append({"wing": wing})
    if room is not None:
        clauses.append({"room": room})
    return {"$and": clauses}


def build_write_metadata(
    principal,
    *,
    wing: str,
    room: str,
    scope: str = SCOPE_PRIVATE,
    policy=None,
    extra: Mapping | None = None,
) -> dict:
    """Build the metadata stamped on a drawer written by ``principal``.

    ``owner``/``tenant`` are always derived from the principal. ``scope`` is
    resolved from the requested level/id (must be a scope the caller belongs to);
    publishing at division/enterprise scope is additionally gated by ``policy``.
    Any reserved keys in ``extra`` are dropped.
    """
    resolved = resolve_scope(principal, scope)
    if resolved != SCOPE_PRIVATE and policy is not None and not policy.can_write(principal, resolved):
        raise ScopeError(f"not permitted to publish at scope {resolved!r}")

    meta = strip_reserved(extra)
    meta.update(
        {
            "wing": wing,
            "room": room,
            OWNER_KEY: principal.sub,
            TENANT_KEY: principal.tenant,
            SCOPE_KEY: resolved,
        }
    )
    return meta


def pilot_write_metadata(
    principal,
    *,
    wing: str,
    room: str,
    scope: str = SCOPE_PRIVATE,
    extra: Mapping | None = None,
) -> dict:
    """Pilot-mode write stamping: attribution without enforcement.

    Stamps ``owner``/``tenant``/``scope`` from the (unverified, pilot) principal
    so every drawer is still *tagged* with who wrote it and at what label — but it
    performs no membership resolution and no publisher gate. ``scope`` is stored
    verbatim as a free label (it is not a wall in pilot mode). Client-supplied
    reserved keys are still stripped. When enforcement is switched on later, this
    data already carries the fields the ACL needs.
    """
    meta = strip_reserved(extra)
    meta.update(
        {
            "wing": wing,
            "room": room,
            OWNER_KEY: principal.sub,
            TENANT_KEY: principal.tenant,
            SCOPE_KEY: scope or SCOPE_PRIVATE,
        }
    )
    return meta
