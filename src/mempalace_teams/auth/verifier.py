"""Token verifiers — turn an opaque bearer token into a verified Principal.

Two implementations ship:

* :class:`StaticTokenVerifier` — a config map of ``token -> {sub, tenant,
  groups}``. No IdP required. This is what the Day-30 team pilot and the test
  suite run against.
* :class:`OIDCVerifier` — validates a signed JWT against an issuer's JWKS. This
  is the production path and is provider-agnostic: Okta, Auth0, Cognito,
  Entra ID, or any other OIDC-compliant issuer.

Both return the same :class:`Principal`, so swapping the verifier changes nothing
downstream. ``build_verifier`` selects one from config.

PyJWT is an *optional* dependency: it is imported lazily inside
:class:`OIDCVerifier` so that the pure-logic paths (static tokens, tenancy
scoping, tests) work with no crypto stack installed.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Mapping

from .principal import Principal


class AuthError(Exception):
    """Raised when a token is missing, malformed, expired or fails verification.

    The server translates this into an HTTP 401. The message is intentionally
    coarse — callers should not learn *why* a token was rejected.
    """


class TokenVerifier(ABC):
    """Strategy interface: ``verify(token) -> Principal`` or raise ``AuthError``."""

    @abstractmethod
    def verify(self, token: str) -> Principal:  # pragma: no cover - interface
        raise NotImplementedError


class StaticTokenVerifier(TokenVerifier):
    """Verify against a static ``token -> identity`` table.

    Intended for the no-IdP pilot phase and for tests. The table is a secret:
    treat it like a password file (mount it from a k8s/Secrets Manager secret in
    a real deployment, never commit it).

    Each table entry maps an opaque token string to a dict with ``sub``,
    ``tenant`` and an optional ``groups`` list::

        StaticTokenVerifier({
            "tok-alice": {"sub": "alice", "tenant": "acme", "groups": ["eng"]},
            "tok-bob":   {"sub": "bob",   "tenant": "acme", "groups": []},
        })
    """

    def __init__(self, table: Mapping[str, Mapping]):
        self._table: dict[str, Principal] = {}
        for token, ident in table.items():
            self._table[token] = Principal(
                sub=ident["sub"],
                tenant=ident["tenant"],
                groups=tuple(ident.get("groups", ()) or ()),
                claims=dict(ident),
            )

    def verify(self, token: str) -> Principal:
        principal = self._table.get(token)
        if principal is None:
            raise AuthError("invalid token")
        return principal


class OIDCVerifier(TokenVerifier):
    """Verify a signed JWT against an OIDC issuer's JWKS.

    The signing keys are fetched (and cached) from ``jwks_url`` by PyJWT's
    :class:`jwt.PyJWKClient`. The token's signature, ``exp``, ``iss`` and (when
    configured) ``aud`` are all validated. Identity is then projected out of the
    claims:

    * ``sub`` <- ``sub_claim`` (default ``"sub"``)
    * ``tenant`` <- ``tenant_claim`` if set, else ``default_tenant``
    * ``groups`` <- ``groups_claim`` (default ``"groups"``)
    """

    def __init__(
        self,
        *,
        issuer: str,
        jwks_url: str,
        audience: str | None = None,
        algorithms: tuple[str, ...] = ("RS256",),
        sub_claim: str = "sub",
        groups_claim: str = "groups",
        tenant_claim: str | None = None,
        default_tenant: str | None = None,
    ):
        try:
            import jwt  # noqa: F401  (PyJWT)
            from jwt import PyJWKClient
        except ImportError as exc:  # pragma: no cover - depends on env
            raise RuntimeError(
                "OIDCVerifier requires PyJWT with crypto extras. "
                "Install it with: pip install 'PyJWT[crypto]'"
            ) from exc

        self._jwt = jwt
        self._jwk_client = PyJWKClient(jwks_url)
        self._issuer = issuer
        self._audience = audience
        self._algorithms = list(algorithms)
        self._sub_claim = sub_claim
        self._groups_claim = groups_claim
        self._tenant_claim = tenant_claim
        self._default_tenant = default_tenant

    def verify(self, token: str) -> Principal:
        jwt = self._jwt
        try:
            signing_key = self._jwk_client.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=self._algorithms,
                issuer=self._issuer,
                audience=self._audience,
                options={"require": ["exp", "iss"], "verify_aud": self._audience is not None},
            )
        except Exception as exc:  # PyJWT raises a family of exceptions
            raise AuthError("token verification failed") from exc

        sub = claims.get(self._sub_claim)
        if not sub:
            raise AuthError("token missing subject claim")

        tenant = claims.get(self._tenant_claim) if self._tenant_claim else None
        tenant = tenant or self._default_tenant
        if not tenant:
            raise AuthError("token has no resolvable tenant")

        raw_groups = claims.get(self._groups_claim, ()) or ()
        if isinstance(raw_groups, str):
            raw_groups = [raw_groups]

        return Principal(
            sub=str(sub),
            tenant=str(tenant),
            groups=tuple(str(g) for g in raw_groups),
            claims=dict(claims),
        )


def build_verifier(config) -> TokenVerifier:
    """Construct the verifier named by ``config.auth_mode``.

    ``config`` is a :class:`~mempalace_teams.config.TeamsConfig`. Kept duck-typed
    so this module does not import the config module (avoids a cycle and keeps
    the verifier unit-testable in isolation).
    """
    mode = getattr(config, "auth_mode", "static")
    if mode == "static":
        return StaticTokenVerifier(config.static_tokens or {})
    if mode == "oidc":
        return OIDCVerifier(
            issuer=config.oidc_issuer,
            jwks_url=config.oidc_jwks_url,
            audience=config.oidc_audience,
            sub_claim=config.oidc_sub_claim,
            groups_claim=config.oidc_groups_claim,
            tenant_claim=config.oidc_tenant_claim,
            default_tenant=config.default_tenant,
        )
    raise ValueError(f"unknown auth_mode: {mode!r} (expected 'static' or 'oidc')")
