"""Tenant-aware MCP tool handlers.

Each handler takes a :class:`ToolContext` (carrying the verified principal) plus
the client's tool arguments, and returns a plain JSON-serialisable dict. The
handler derives every scope decision from ``ctx.principal`` — the client's
arguments can only *narrow* a read or supply content, never widen access.

Only the security-critical CRUD + search surface is implemented in this
skeleton. Knowledge-graph, diary, and tunnel tools from the upstream server are
intentionally deferred (they need the same tenancy treatment and are tracked as
follow-on work — see DESIGN.md "Deferred").
"""

from __future__ import annotations

from ..tenancy.scoping import (
    SCOPE_KEY,
    SCOPE_PRIVATE,
    ScopeError,
    build_read_where,
    build_write_metadata,
)
from .context import ToolContext

# Names that would let a caller escape their tenant if mishandled. We validate
# defensively here; production should delegate to mempalace.config.sanitize_name.
_MAX_NAME = 128


def _sanitize_name(value: str, field_name: str) -> str:
    """Validate a wing/room name. Reuses the core sanitizer when available."""
    try:
        from mempalace.config import sanitize_name

        return sanitize_name(value, field_name)
    except ImportError:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field_name} must be a non-empty string")
        v = value.strip()
        if len(v) > _MAX_NAME:
            raise ValueError(f"{field_name} too long")
        if ".." in v or "/" in v or "\\" in v or "\x00" in v:
            raise ValueError(f"{field_name} contains invalid characters")
        return v


def _err(message: str) -> dict:
    return {"error": message}


# ── read tools ────────────────────────────────────────────────────────────--
def tool_status(ctx: ToolContext) -> dict:
    """Palace overview, scoped to what the caller may see."""
    where = build_read_where(ctx.principal)
    tax = ctx.engine.taxonomy(where=where)
    tax["tenant"] = ctx.principal.tenant
    tax["principal"] = ctx.principal.sub
    return tax


def tool_get_taxonomy(ctx: ToolContext) -> dict:
    where = build_read_where(ctx.principal)
    tax = ctx.engine.taxonomy(where=where)
    return {"taxonomy": {w: {"count": c} for w, c in tax["wings"].items()}, "rooms": tax["rooms"]}


def tool_list_wings(ctx: ToolContext) -> dict:
    where = build_read_where(ctx.principal)
    return {"wings": ctx.engine.taxonomy(where=where)["wings"]}


def tool_list_rooms(ctx: ToolContext, wing: str = None) -> dict:
    try:
        wing = _sanitize_name(wing, "wing") if wing else None
    except ValueError as exc:
        return _err(str(exc))
    where = build_read_where(ctx.principal, wing=wing)
    return {"wing": wing or "all", "rooms": ctx.engine.taxonomy(where=where)["rooms"]}


def tool_search(
    ctx: ToolContext,
    query: str,
    limit: int = 5,
    wing: str = None,
    room: str = None,
) -> dict:
    if not query or not isinstance(query, str):
        return _err("query must be a non-empty string")
    limit = max(1, min(int(limit), 100))
    try:
        wing = _sanitize_name(wing, "wing") if wing else None
        room = _sanitize_name(room, "room") if room else None
    except ValueError as exc:
        return _err(str(exc))
    where = build_read_where(ctx.principal, wing=wing, room=room)
    results = ctx.engine.search(query_text=query, where=where, n_results=limit)
    return {"query": query, "results": results, "count": len(results)}


def tool_get_drawer(ctx: ToolContext, drawer_id: str) -> dict:
    if not drawer_id:
        return _err("drawer_id is required")
    where = build_read_where(ctx.principal)
    drawer = ctx.engine.get_drawer(drawer_id=drawer_id, where=where)
    if drawer is None:
        return _err("drawer not found or not permitted")
    return drawer


# ── write tools ───────────────────────────────────────────────────────────--
def tool_add_drawer(
    ctx: ToolContext,
    wing: str,
    room: str,
    content: str,
    scope: str = SCOPE_PRIVATE,
    source_file: str = None,
) -> dict:
    """File a drawer. owner/tenant are server-stamped; wider scopes are gated."""
    try:
        wing = _sanitize_name(wing, "wing")
        room = _sanitize_name(room, "room")
    except ValueError as exc:
        return {"success": False, "error": str(exc)}
    if not content or not isinstance(content, str) or not content.strip():
        return {"success": False, "error": "content must be a non-empty string"}

    try:
        metadata = build_write_metadata(
            ctx.principal,
            wing=wing,
            room=room,
            scope=scope,
            policy=ctx.policy,
            extra={"source_file": source_file or "", "added_by": ctx.principal.sub},
        )
    except ScopeError as exc:
        return {"success": False, "error": str(exc)}

    result = ctx.engine.add_drawer(content=content, metadata=metadata)
    result.update({"wing": wing, "room": room, "scope": metadata[SCOPE_KEY]})
    return result


def tool_delete_drawer(ctx: ToolContext, drawer_id: str) -> dict:
    """Delete a drawer — owner-only (you cannot delete team content you don't own)."""
    if not drawer_id:
        return {"success": False, "error": "drawer_id is required"}
    # Owner-scoped guard: tenant + owner must match. Reuse read scope then tighten
    # to owner-only by ANDing the owner clause (team-visible-but-not-owned is read
    # but not delete).
    from ..tenancy.scoping import OWNER_KEY, TENANT_KEY

    where = {"$and": [{TENANT_KEY: ctx.principal.tenant}, {OWNER_KEY: ctx.principal.sub}]}
    return ctx.engine.delete_drawer(drawer_id=drawer_id, where=where)


# ── tool registry (name -> schema + handler) ────────────────────────────────
TOOLS = {
    "mempalace_status": {
        "description": "Palace overview scoped to you: drawer counts by wing and room you can see.",
        "input_schema": {"type": "object", "properties": {}},
        "handler": tool_status,
    },
    "mempalace_get_taxonomy": {
        "description": "Full wing -> room -> count tree of everything you can see.",
        "input_schema": {"type": "object", "properties": {}},
        "handler": tool_get_taxonomy,
    },
    "mempalace_list_wings": {
        "description": "List wings (with drawer counts) visible to you.",
        "input_schema": {"type": "object", "properties": {}},
        "handler": tool_list_wings,
    },
    "mempalace_list_rooms": {
        "description": "List rooms visible to you, optionally within one wing.",
        "input_schema": {
            "type": "object",
            "properties": {"wing": {"type": "string", "description": "Wing to filter by (optional)"}},
        },
        "handler": tool_list_rooms,
    },
    "mempalace_search": {
        "description": (
            "Semantic search across your private drawers and your team's shared drawers. "
            "Results outside your tenant/visibility are never returned, regardless of filters."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords or question"},
                "limit": {"type": "integer", "description": "Max results (default 5, max 100)"},
                "wing": {"type": "string", "description": "Narrow to a wing (optional)"},
                "room": {"type": "string", "description": "Narrow to a room (optional)"},
            },
            "required": ["query"],
        },
        "handler": tool_search,
    },
    "mempalace_get_drawer": {
        "description": "Fetch one drawer by id, if you are permitted to see it.",
        "input_schema": {
            "type": "object",
            "properties": {"drawer_id": {"type": "string", "description": "Drawer id"}},
            "required": ["drawer_id"],
        },
        "handler": tool_get_drawer,
    },
    "mempalace_add_drawer": {
        "description": (
            "File verbatim content. Defaults to private (only you). Set scope to share wider: "
            "'team', 'division', 'enterprise', or an explicit group id. owner/tenant are "
            "server-set; wider scopes may require publisher permission."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "wing": {"type": "string", "description": "Wing (project/area)"},
                "room": {"type": "string", "description": "Room (aspect)"},
                "content": {"type": "string", "description": "Verbatim content, never summarized"},
                "scope": {
                    "type": "string",
                    "description": (
                        "Where to publish: 'private' (default), 'team', 'division', "
                        "'enterprise', or an explicit group id like 'team:payments'."
                    ),
                },
                "source_file": {"type": "string", "description": "Provenance (optional)"},
            },
            "required": ["wing", "room", "content"],
        },
        "handler": tool_add_drawer,
    },
    "mempalace_delete_drawer": {
        "description": "Delete a drawer you own. Irreversible.",
        "input_schema": {
            "type": "object",
            "properties": {"drawer_id": {"type": "string", "description": "Drawer id to delete"}},
            "required": ["drawer_id"],
        },
        "handler": tool_delete_drawer,
    },
}
