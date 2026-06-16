"""HTTP/MCP server layer: transport, JSON-RPC dispatch, and tenant-aware tools.

This mirrors the thin transport of the upstream MemPalace MCP server but weaves
identity through every call: each tool handler receives a :class:`ToolContext`
carrying the verified principal, so it can scope reads and stamp writes.
"""

from .context import ToolContext

__all__ = ["ToolContext", "create_app"]


def __getattr__(name):
    # Lazy re-export so importing the package does not pull in Starlette/uvicorn
    # unless the app is actually constructed.
    if name == "create_app":
        from .app import create_app

        return create_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
