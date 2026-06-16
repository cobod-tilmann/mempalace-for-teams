"""Authentication layer: who is calling.

The team server never trusts the client for identity. A request arrives with a
bearer token; a :class:`~mempalace_teams.auth.verifier.TokenVerifier` turns that
token into a verified :class:`~mempalace_teams.auth.principal.Principal`, and the
rest of the server scopes every operation to that principal.
"""

from .principal import Principal
from .verifier import (
    AuthError,
    OIDCVerifier,
    StaticTokenVerifier,
    TokenVerifier,
    build_verifier,
)

__all__ = [
    "Principal",
    "AuthError",
    "TokenVerifier",
    "StaticTokenVerifier",
    "OIDCVerifier",
    "build_verifier",
]
