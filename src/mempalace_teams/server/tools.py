"""Tenant-aware MCP tool handlers.

Each handler takes a :class:`ToolContext` and returns a plain JSON-serialisable
dict. Behaviour depends on ``ctx.enforce``:

* **enforced** (``enforce=True``) — every read is ACL-scoped via
  :func:`build_read_where` and every write is resolved + gated via
  :func:`build_write_metadata`. The caller's arguments can only narrow a read.
* **pilot** (``enforce=False``) — reads run over the shared tenant pool (with
  hybrid BM25 search) and writes are *tagged* with owner/scope but not gated.
  Value-first; the attribution is still recorded so the dashboard can show
  who-wrote-what, and the data is ready for the day enforcement is switched on.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..tenancy.scoping import (
    OWNER_KEY,
    SCOPE_KEY,
    SCOPE_PRIVATE,
    TENANT_KEY,
    ScopeError,
    build_read_where,
    build_write_metadata,
    pilot_write_metadata,
)
from .context import ToolContext

# Reserved wings for non-drawer record types, kept out of the user's wing space.
_KG_WING = "kg"
_DIARY_WING = "diary"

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


def _audit(ctx: ToolContext, operation: str, target: dict) -> None:
    """Record a write to the principal-tagged audit log (no-op if unconfigured)."""
    if ctx.audit is not None:
        ctx.audit.record(ctx.principal, operation, target)


def _owner_where(ctx: ToolContext) -> dict:
    """Owner-only guard clause: same tenant AND same owner."""
    return {"$and": [{TENANT_KEY: ctx.principal.tenant}, {OWNER_KEY: ctx.principal.sub}]}


def _scoped_where(ctx: ToolContext, *, wing: str = None, room: str = None, extra=None) -> dict:
    """Build a read filter for the current mode.

    Enforced: full ACL scope (tenant + private/owner-or-group) plus narrowing.
    Pilot: tenant only (the shared pool) plus narrowing — no ACL gate.
    ``extra`` is a list of additional equality clauses (e.g. record-type filters).
    """
    clauses = list(extra or [])
    if wing:
        clauses.append({"wing": wing})
    if room:
        clauses.append({"room": room})
    if ctx.enforce:
        clauses = build_read_where(ctx.principal)["$and"] + clauses
    else:
        clauses = [{TENANT_KEY: ctx.principal.tenant}] + clauses
    if not clauses:
        return {}
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


def _write_metadata(ctx: ToolContext, *, wing: str, room: str, scope: str, extra: dict) -> dict:
    """Stamp write metadata for the current mode (enforced = resolve+gate; pilot = tag)."""
    if ctx.enforce:
        return build_write_metadata(
            ctx.principal, wing=wing, room=room, scope=scope, policy=ctx.policy, extra=extra
        )
    return pilot_write_metadata(ctx.principal, wing=wing, room=room, scope=scope, extra=extra)


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── read tools ────────────────────────────────────────────────────────────--
def tool_status(ctx: ToolContext) -> dict:
    """Palace overview, scoped to what the caller may see."""
    tax = ctx.engine.taxonomy(where=_scoped_where(ctx))
    tax["tenant"] = ctx.principal.tenant
    tax["principal"] = ctx.principal.sub
    tax["enforce"] = ctx.enforce
    return tax


def tool_get_taxonomy(ctx: ToolContext) -> dict:
    tax = ctx.engine.taxonomy(where=_scoped_where(ctx))
    return {"taxonomy": {w: {"count": c} for w, c in tax["wings"].items()}, "rooms": tax["rooms"]}


def tool_list_wings(ctx: ToolContext) -> dict:
    return {"wings": ctx.engine.taxonomy(where=_scoped_where(ctx))["wings"]}


def tool_list_rooms(ctx: ToolContext, wing: str = None) -> dict:
    try:
        wing = _sanitize_name(wing, "wing") if wing else None
    except ValueError as exc:
        return _err(str(exc))
    where = _scoped_where(ctx, wing=wing)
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
    if ctx.enforce:
        where = build_read_where(ctx.principal, wing=wing, room=room)
        results = ctx.engine.search(query_text=query, where=where, n_results=limit)
    else:
        # pilot: shared pool, full hybrid (BM25 + vector) ranking, no ACL filter.
        results = ctx.engine.hybrid_search(
            query_text=query, wing=wing, room=room, n_results=limit
        )
    return {"query": query, "results": results, "count": len(results)}


def tool_get_drawer(ctx: ToolContext, drawer_id: str) -> dict:
    if not drawer_id:
        return _err("drawer_id is required")
    drawer = ctx.engine.get_drawer(drawer_id=drawer_id, where=_scoped_where(ctx))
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
        metadata = _write_metadata(
            ctx,
            wing=wing,
            room=room,
            scope=scope,
            extra={"source_file": source_file or "", "added_by": ctx.principal.sub},
        )
    except ScopeError as exc:
        return {"success": False, "error": str(exc)}

    result = ctx.engine.add_drawer(content=content, metadata=metadata)
    result.update({"wing": wing, "room": room, "scope": metadata[SCOPE_KEY]})
    _audit(
        ctx,
        "add_drawer",
        {"drawer_id": result.get("drawer_id"), "scope": metadata[SCOPE_KEY], "wing": wing, "room": room},
    )
    return result


def tool_delete_drawer(ctx: ToolContext, drawer_id: str) -> dict:
    """Delete a drawer — owner-only (you cannot delete content you don't own)."""
    if not drawer_id:
        return {"success": False, "error": "drawer_id is required"}
    result = ctx.engine.delete_drawer(drawer_id=drawer_id, where=_owner_where(ctx))
    if result.get("success"):
        _audit(ctx, "delete_drawer", {"drawer_id": drawer_id})
    return result


# ── diary tools (per-principal journal, stored as private scoped drawers) ────
def tool_diary_write(ctx: ToolContext, entry: str, topic: str = "general") -> dict:
    """Write a private diary entry — only ever visible to you, within your tenant."""
    if not entry or not isinstance(entry, str) or not entry.strip():
        return {"success": False, "error": "entry must be a non-empty string"}
    metadata = _write_metadata(
        ctx,
        wing=_DIARY_WING,
        room="entries",
        scope=SCOPE_PRIVATE,
        extra={"type": "diary", "topic": topic, "created": _now()},
    )
    result = ctx.engine.add_drawer(content=entry, metadata=metadata)
    _audit(ctx, "diary_write", {"drawer_id": result.get("drawer_id"), "topic": topic})
    result.update({"topic": topic})
    return result


def tool_diary_read(ctx: ToolContext, last_n: int = 10) -> dict:
    """Read your most recent diary entries (newest first)."""
    last_n = max(1, min(int(last_n), 100))
    where = _scoped_where(ctx, extra=[{"type": "diary"}])
    rows = ctx.engine.get_where(where=where, limit=1000)
    rows.sort(key=lambda r: r["metadata"].get("created", ""), reverse=True)
    entries = [
        {
            "content": r["content"],
            "topic": r["metadata"].get("topic", ""),
            "created": r["metadata"].get("created", ""),
        }
        for r in rows[:last_n]
    ]
    return {"entries": entries, "count": len(entries)}


# ── knowledge-graph tools (triples stored as scoped drawers) ─────────────────
# The team edition does NOT use the core's single-tenant SQLite knowledge graph.
# It stores triples in the same collection with full ACL metadata, so facts are
# tenant-isolated and can themselves be private/team/division/enterprise scoped.
def tool_kg_add(
    ctx: ToolContext,
    subject: str,
    predicate: str,
    object: str,
    scope: str = SCOPE_PRIVATE,
    valid_from: str = None,
) -> dict:
    """Add a fact (subject -> predicate -> object) at the given scope."""
    for name, val in (("subject", subject), ("predicate", predicate), ("object", object)):
        if not val or not isinstance(val, str) or not val.strip():
            return {"success": False, "error": f"{name} must be a non-empty string"}
    try:
        metadata = _write_metadata(
            ctx,
            wing=_KG_WING,
            room="facts",
            scope=scope,
            extra={
                "type": "kg_triple",
                "subject": subject,
                "predicate": predicate,
                "object": object,
                "valid_from": valid_from or "",
                "ended": "",
            },
        )
    except ScopeError as exc:
        return {"success": False, "error": str(exc)}
    content = f"{subject} {predicate} {object}"
    result = ctx.engine.add_drawer(content=content, metadata=metadata)
    _audit(ctx, "kg_add", {"triple_id": result.get("drawer_id"), "scope": metadata[SCOPE_KEY]})
    return {
        "success": result.get("success", False),
        "triple_id": result.get("drawer_id"),
        "fact": content,
        "scope": metadata[SCOPE_KEY],
    }


def tool_kg_query(ctx: ToolContext, entity: str, direction: str = "both") -> dict:
    """Query active facts about an entity, restricted to your scope."""
    if not entity or not isinstance(entity, str):
        return _err("entity must be a non-empty string")
    if direction not in ("outgoing", "incoming", "both"):
        return _err("direction must be 'outgoing', 'incoming', or 'both'")
    extra = [{"type": "kg_triple"}, {"ended": ""}]
    if direction == "outgoing":
        extra.append({"subject": entity})
    elif direction == "incoming":
        extra.append({"object": entity})
    else:
        extra.append({"$or": [{"subject": entity}, {"object": entity}]})
    rows = ctx.engine.get_where(where=_scoped_where(ctx, extra=extra), limit=1000)
    facts = [
        {
            "subject": r["metadata"].get("subject", ""),
            "predicate": r["metadata"].get("predicate", ""),
            "object": r["metadata"].get("object", ""),
            "scope": r["metadata"].get("scope", ""),
            "valid_from": r["metadata"].get("valid_from", ""),
        }
        for r in rows
    ]
    return {"entity": entity, "facts": facts, "count": len(facts)}


def tool_kg_invalidate(
    ctx: ToolContext, subject: str, predicate: str, object: str, ended: str = None
) -> dict:
    """Mark one of your facts as no longer true (sets an end date). Owner-only."""
    ended = ended or _today()
    where = _owner_where(ctx)
    where["$and"].extend(
        [
            {"type": "kg_triple"},
            {"subject": subject},
            {"predicate": predicate},
            {"object": object},
            {"ended": ""},
        ]
    )
    updated = 0
    for r in ctx.engine.get_where(where=where, limit=1000):
        if ctx.engine.update_metadata(
            drawer_id=r["drawer_id"], where=_owner_where(ctx), patch={"ended": ended}
        ):
            updated += 1
    if updated:
        _audit(ctx, "kg_invalidate", {"subject": subject, "predicate": predicate, "ended": ended})
    return {"success": updated > 0, "invalidated": updated, "ended": ended}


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
    "mempalace_diary_write": {
        "description": "Write a private diary entry (visible only to you, within your tenant).",
        "input_schema": {
            "type": "object",
            "properties": {
                "entry": {"type": "string", "description": "The diary entry text"},
                "topic": {"type": "string", "description": "Optional topic tag (default: general)"},
            },
            "required": ["entry"],
        },
        "handler": tool_diary_write,
    },
    "mempalace_diary_read": {
        "description": "Read your most recent diary entries, newest first.",
        "input_schema": {
            "type": "object",
            "properties": {
                "last_n": {"type": "integer", "description": "How many (default 10, max 100)"},
            },
        },
        "handler": tool_diary_read,
    },
    "mempalace_kg_add": {
        "description": (
            "Add a fact (subject -> predicate -> object). Defaults to private; set scope to "
            "'team'/'division'/'enterprise' (or a group id) to share it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string", "description": "The entity the fact is about"},
                "predicate": {"type": "string", "description": "The relationship"},
                "object": {"type": "string", "description": "The related entity/value"},
                "scope": {
                    "type": "string",
                    "description": "private (default), team, division, enterprise, or a group id",
                },
                "valid_from": {
                    "type": "string",
                    "description": "When it became true (YYYY-MM-DD, optional)",
                },
            },
            "required": ["subject", "predicate", "object"],
        },
        "handler": tool_kg_add,
    },
    "mempalace_kg_query": {
        "description": "Query active facts about an entity, restricted to your scope.",
        "input_schema": {
            "type": "object",
            "properties": {
                "entity": {"type": "string", "description": "Entity to query"},
                "direction": {
                    "type": "string",
                    "description": "outgoing, incoming, or both (default both)",
                },
            },
            "required": ["entity"],
        },
        "handler": tool_kg_query,
    },
    "mempalace_kg_invalidate": {
        "description": "Mark one of your own facts as no longer true (sets an end date).",
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string", "description": "Subject"},
                "predicate": {"type": "string", "description": "Predicate"},
                "object": {"type": "string", "description": "Object"},
                "ended": {"type": "string", "description": "End date (YYYY-MM-DD, default today)"},
            },
            "required": ["subject", "predicate", "object"],
        },
        "handler": tool_kg_invalidate,
    },
}
