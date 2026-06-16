"""Scope-write policy: who may publish at each level of the ladder.

Reading at any scope you belong to is open — that is the point of shared
knowledge. *Publishing* is gated, and the bar rises as the audience widens: a
bad drawer at ``enterprise`` scope is everyone's problem, so it needs a higher
trust level than one shared with your own team.

Levels and their default gates:

* ``private`` — always allowed (it is just you).
* ``team`` — allowed for any member (membership is already enforced when the
  scope is resolved; no extra publisher gate by default).
* ``division`` / ``enterprise`` / ``custom`` — gated by configured writer groups.
  If no writer groups are configured for a level, it falls back to "any member
  may publish" (a sensible default for a small, trusted pilot).

Configure via a ``level -> [writer groups]`` mapping, e.g.::

    ScopePolicy({"division": ["div-publishers"], "enterprise": ["knowledge-stewards"]})
"""

from __future__ import annotations

from typing import Iterable, Mapping

from .scoping import scope_level

# Levels that are open to any member by default (no publisher gate).
_OPEN_LEVELS = frozenset({"private", "team"})


class ScopePolicy:
    """Decides whether a principal may publish a drawer at a given scope.

    Args:
        writer_groups_by_level: Mapping of level name (``"division"``,
            ``"enterprise"``, …) to the group names permitted to publish at that
            level. A missing/empty entry means "any member may publish".
    """

    def __init__(self, writer_groups_by_level: Mapping[str, Iterable[str]] | None = None):
        self._writers: dict[str, frozenset[str]] = {
            level: frozenset(groups or ())
            for level, groups in (writer_groups_by_level or {}).items()
        }

    def writers_for(self, level: str) -> frozenset[str]:
        return self._writers.get(level, frozenset())

    def can_write(self, principal, scope: str) -> bool:
        """Return True if ``principal`` may publish a drawer at ``scope``."""
        level = scope_level(scope)
        if level in _OPEN_LEVELS:
            return True
        allowed = self._writers.get(level)
        if not allowed:  # no gate configured for this level -> open to members
            return True
        return any(principal.in_group(g) for g in allowed)
