"""Server-enforced isolation: read scoping and write stamping.

The team edition stores everything in one MemPalace collection. Isolation is not
a separate database per user — it is three server-controlled metadata fields on
every drawer, plus a where-clause the server *always* ANDs into every read:

    owner       the principal's ``sub`` — who wrote the drawer
    tenant      the principal's team/org — the hard isolation boundary
    visibility  "private" (owner-only) or "team" (visible to the whole tenant)

The two guarantees this module provides:

1. **Reads cannot widen.** :func:`build_read_where` produces a clause that is
   ``tenant == me  AND  (mine-and-private  OR  team-visible)``. Client-supplied
   ``wing``/``room`` filters are appended to the same ``$and``, so they can only
   *narrow* the result set. A forged ``wing="bob-private"`` is still ANDed with
   the ownership clause and returns nothing of Bob's.

2. **Writes cannot self-assign.** :func:`build_write_metadata` strips any
   client-supplied ``owner``/``tenant``/``visibility`` and re-derives them from
   the verified principal. Publishing at ``team`` visibility is gated by
   :class:`~mempalace_teams.tenancy.policy.TeamPolicy`.

These are pure functions over dicts. The actual filtering is performed by the
vector store (ChromaDB ``where``); this module only constructs the clause.
"""

from __future__ import annotations

from typing import Mapping

# ── Metadata field names (server-controlled) ────────────────────────────────
OWNER_KEY = "owner"
TENANT_KEY = "tenant"
VISIBILITY_KEY = "visibility"

#: Fields the server owns absolutely. Any client-supplied value for these is
#: discarded — never trusted — before a write.
RESERVED_METADATA_KEYS = frozenset({OWNER_KEY, TENANT_KEY, VISIBILITY_KEY})

#: The full set of ACL/identity fields the team layer manages.
METADATA_KEYS = RESERVED_METADATA_KEYS

# ── Visibility values ───────────────────────────────────────────────────────
VISIBILITY_PRIVATE = "private"
VISIBILITY_TEAM = "team"
VISIBILITY_VALUES = frozenset({VISIBILITY_PRIVATE, VISIBILITY_TEAM})


class ScopeError(Exception):
    """Raised when a request would violate the tenancy model.

    e.g. publishing ``team`` visibility without the required group, or an
    unknown visibility value. Surfaces to the client as a tool-level error, not
    a 401 (the caller is authenticated, just not permitted *this* action).
    """


def strip_reserved(meta: Mapping | None) -> dict:
    """Return a copy of ``meta`` with all server-controlled keys removed.

    Defends against a client trying to smuggle ``owner``/``tenant``/
    ``visibility`` in via a free-form metadata argument.
    """
    if not meta:
        return {}
    return {k: v for k, v in meta.items() if k not in RESERVED_METADATA_KEYS}


def build_read_where(principal, wing: str | None = None, room: str | None = None) -> dict:
    """Build the ChromaDB ``where`` clause for a read by ``principal``.

    The returned clause restricts results to the caller's tenant and to drawers
    they may see (their own private drawers, or anything team-visible within the
    tenant). ``wing``/``room`` are optional *narrowing* filters supplied by the
    client; they are ANDed in and therefore cannot broaden access.
    """
    acl_clauses = [
        {TENANT_KEY: principal.tenant},
        {
            "$or": [
                {"$and": [{VISIBILITY_KEY: VISIBILITY_PRIVATE}, {OWNER_KEY: principal.sub}]},
                {VISIBILITY_KEY: VISIBILITY_TEAM},
            ]
        },
    ]
    if wing is not None:
        acl_clauses.append({"wing": wing})
    if room is not None:
        acl_clauses.append({"room": room})
    return {"$and": acl_clauses}


def build_write_metadata(
    principal,
    *,
    wing: str,
    room: str,
    visibility: str = VISIBILITY_PRIVATE,
    policy=None,
    extra: Mapping | None = None,
) -> dict:
    """Build the metadata stamped on a drawer written by ``principal``.

    ``owner``/``tenant`` are always derived from the principal. ``visibility``
    defaults to private; requesting ``team`` is allowed only when ``policy``
    grants it (see :class:`TeamPolicy`). Any reserved keys present in ``extra``
    are dropped — the client cannot override the ACL fields.
    """
    if visibility not in VISIBILITY_VALUES:
        raise ScopeError(
            f"visibility must be one of {sorted(VISIBILITY_VALUES)}, got {visibility!r}"
        )
    if visibility == VISIBILITY_TEAM:
        if policy is None or not policy.can_write_team(principal):
            raise ScopeError(
                "not permitted to publish team-visible content for this tenant"
            )

    meta = strip_reserved(extra)
    meta.update(
        {
            "wing": wing,
            "room": room,
            OWNER_KEY: principal.sub,
            TENANT_KEY: principal.tenant,
            VISIBILITY_KEY: visibility,
        }
    )
    return meta
