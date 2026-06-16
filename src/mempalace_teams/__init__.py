"""MemPalace for Teams — multi-tenant, auth-enforcing edition of the MemPalace
semantic-memory MCP server.

This package adds the team concerns (identity, server-enforced isolation, a
shared-vs-private visibility model) on top of the single-user MemPalace engine,
which is consumed as a dependency rather than forked. See ``DESIGN.md`` for the
architecture and the rationale behind each decision.
"""

__version__ = "0.3.0"

__all__ = ["__version__"]
