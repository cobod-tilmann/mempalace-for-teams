"""The verified caller.

A :class:`Principal` is the only thing downstream code is allowed to trust about
"who is calling". It is produced exclusively by a verifier from a validated
token — never assembled from request body fields the client controls.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Principal:
    """A verified caller identity.

    Attributes:
        sub: Stable subject identifier (the ``sub`` claim for OIDC). This becomes
            the ``owner`` stamped on every drawer the caller writes. Must be
            stable across sessions and unique per user.
        tenant: The team/organisation the caller belongs to. Scopes every read
            and write so two tenants sharing one palace can never see each other.
        groups: Group/role memberships (the OIDC ``groups`` claim, typically).
            Used by the team-write policy to decide who may publish ``team``
            visibility content.
        claims: The remaining verified claims, kept for auditing/diagnostics.
            Never consulted for authorization decisions — only ``sub``,
            ``tenant`` and ``groups`` are.
    """

    sub: str
    tenant: str
    groups: tuple[str, ...] = ()
    claims: dict = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        if not self.sub or not isinstance(self.sub, str):
            raise ValueError("Principal.sub must be a non-empty string")
        if not self.tenant or not isinstance(self.tenant, str):
            raise ValueError("Principal.tenant must be a non-empty string")

    def in_group(self, group: str) -> bool:
        """Return True if the principal is a member of ``group``."""
        return group in self.groups
