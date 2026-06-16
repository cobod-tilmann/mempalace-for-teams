"""Team-write policy: who may publish shared (``team``-visibility) knowledge.

Reading team-visible drawers is open to everyone in the tenant — that is the
point of shared knowledge. *Writing* team-visible drawers is gated, because a
shared room is a higher-trust surface (everyone reads it, so a bad entry is a
team-wide problem).

The default policy: a principal may publish team content for their own tenant if
they belong to at least one of the configured writer groups. If no writer groups
are configured, any authenticated member of the tenant may publish team content
(sensible for a small, trusted pilot).
"""

from __future__ import annotations

from typing import Iterable


class TeamPolicy:
    """Decides whether a principal may write ``team``-visibility drawers.

    Args:
        writer_groups: Group names permitted to publish team content. Empty/None
            means "any tenant member may publish" (pilot default).
    """

    def __init__(self, writer_groups: Iterable[str] | None = None):
        self._writer_groups = frozenset(writer_groups or ())

    @property
    def writer_groups(self) -> frozenset[str]:
        return self._writer_groups

    def can_write_team(self, principal) -> bool:
        """Return True if ``principal`` may publish team-visible content."""
        if not self._writer_groups:
            return True
        return any(principal.in_group(g) for g in self._writer_groups)
