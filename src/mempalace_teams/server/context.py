"""Per-request execution context handed to every tool handler."""

from __future__ import annotations

from dataclasses import dataclass

from ..audit import AuditLog
from ..auth.principal import Principal
from ..engine import PalaceEngine
from ..tenancy.policy import ScopePolicy


@dataclass
class ToolContext:
    """Everything a tool handler needs to serve one authenticated request.

    Built fresh per request from the verified principal plus the process-wide
    engine, policy and audit log. Handlers must derive all scoping from
    ``principal`` — never from client-supplied arguments.
    """

    principal: Principal
    engine: PalaceEngine
    policy: ScopePolicy
    audit: AuditLog | None = None
