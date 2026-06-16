"""JSON-RPC 2.0 dispatch for the MCP protocol, threaded with identity.

Same shape as the upstream MemPalace MCP dispatch (initialize / ping /
tools/list / tools/call) but every ``tools/call`` is executed with a
:class:`ToolContext`, so no tool ever runs without a verified principal.

Argument hardening: ``tools/call`` arguments are whitelisted to the tool's
declared schema properties. A client cannot inject an extra field (e.g.
``owner`` or ``tenant``) hoping a handler picks it up — unknown keys are dropped
before the handler is invoked.
"""

from __future__ import annotations

import json
import logging

from .context import ToolContext
from .tools import TOOLS

logger = logging.getLogger("mempalace_teams")

SERVER_NAME = "mempalace-for-teams"
SUPPORTED_PROTOCOL_VERSIONS = [
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
]


def _coerce_args(tool_name: str, raw_args: dict) -> dict:
    """Whitelist to schema properties and coerce simple types."""
    schema_props = TOOLS[tool_name]["input_schema"].get("properties", {})
    args = {k: v for k, v in (raw_args or {}).items() if k in schema_props}
    for key, value in list(args.items()):
        declared = schema_props.get(key, {}).get("type")
        try:
            if declared == "integer" and not isinstance(value, int):
                args[key] = int(value)
            elif declared == "number" and not isinstance(value, (int, float)):
                args[key] = float(value)
        except (ValueError, TypeError):
            raise ValueError(f"invalid value for parameter {key!r}")
    return args


def handle_request(payload: dict, ctx: ToolContext):
    """Handle one JSON-RPC request object. Returns a response dict or None.

    None means "no response" (notifications), per the JSON-RPC spec.
    """
    method = payload.get("method") or ""
    params = payload.get("params") or {}
    req_id = payload.get("id")

    if method == "initialize":
        client_version = params.get("protocolVersion", SUPPORTED_PROTOCOL_VERSIONS[-1])
        negotiated = (
            client_version
            if client_version in SUPPORTED_PROTOCOL_VERSIONS
            else SUPPORTED_PROTOCOL_VERSIONS[0]
        )
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": _version()},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method.startswith("notifications/"):
        return None
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {"name": n, "description": t["description"], "inputSchema": t["input_schema"]}
                    for n, t in TOOLS.items()
                ]
            },
        }
    if method == "tools/call":
        tool_name = params.get("name")
        if tool_name not in TOOLS:
            return _error(req_id, -32601, f"Unknown tool: {tool_name}")
        try:
            args = _coerce_args(tool_name, params.get("arguments") or {})
        except ValueError as exc:
            return _error(req_id, -32602, str(exc))
        try:
            result = TOOLS[tool_name]["handler"](ctx, **args)
        except TypeError as exc:
            return _error(req_id, -32602, f"Invalid arguments: {exc}")
        except Exception:
            logger.exception("tool error in %s", tool_name)
            return _error(req_id, -32000, "Internal tool error")
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": json.dumps(result, indent=2)}]},
        }

    if req_id is None:
        return None
    return _error(req_id, -32601, f"Unknown method: {method}")


def _error(req_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _version() -> str:
    from .. import __version__

    return __version__
