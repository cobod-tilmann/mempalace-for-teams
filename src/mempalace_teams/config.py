"""Configuration for the team server.

Everything is externalised so the same image runs unchanged in local dev, the
pilot, and EKS — only env vars / mounted secrets differ. Precedence mirrors the
core MemPalace convention: **env vars > config file > defaults**.

Secrets (the static-token table, OIDC keys) are never baked into the image:
the token table is read from a separate file path so it can be a mounted k8s
Secret / AWS Secrets Manager entry.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

ENV_PREFIX = "MEMPALACE_TEAMS_"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8770
DEFAULT_MCP_PATH = "/mcp"
DEFAULT_COLLECTION = "mempalace_drawers"
DEFAULT_PALACE_PATH = os.path.expanduser("~/.mempalace-teams/palace")


def _env(name: str, default=None):
    return os.environ.get(ENV_PREFIX + name, default)


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class TeamsConfig:
    # transport / storage
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    mcp_path: str = DEFAULT_MCP_PATH
    palace_path: str = DEFAULT_PALACE_PATH
    collection_name: str = DEFAULT_COLLECTION
    # Append-only principal-tagged audit log. None = in-memory only (dev/tests).
    audit_log_path: str | None = None

    # auth
    auth_mode: str = "open"  # "open" (pilot) | "static" | "oidc"
    # Pilot vs enforced. False (default) = value-first pilot: reads over the shared
    # pool, writes tagged but not gated. True = ACL enforcement on every operation.
    enforce: bool = False
    static_tokens: dict = field(default_factory=dict, repr=False)

    oidc_issuer: str | None = None
    oidc_jwks_url: str | None = None
    oidc_audience: str | None = None
    oidc_sub_claim: str = "sub"
    oidc_groups_claim: str = "groups"
    oidc_tenant_claim: str | None = None

    # tenancy
    default_tenant: str | None = None
    # Per-level publisher gate: {level -> [writer groups]}, e.g.
    # {"division": ["div-publishers"], "enterprise": ["knowledge-stewards"]}.
    # A missing/empty level means "any member may publish at that level".
    scope_writer_groups: dict = field(default_factory=dict)

    # ── loaders ──────────────────────────────────────────────────────────────
    @classmethod
    def load(cls, config_path: str | None = None) -> "TeamsConfig":
        """Build config from an optional YAML file, then overlay env vars."""
        data: dict = {}
        path = config_path or _env("CONFIG")
        if path and os.path.isfile(path):
            data = _read_yaml(path)

        cfg = cls(
            host=_env("HOST", data.get("host", DEFAULT_HOST)),
            port=int(_env("PORT", data.get("port", DEFAULT_PORT))),
            mcp_path=_env("MCP_PATH", data.get("mcp_path", DEFAULT_MCP_PATH)),
            palace_path=_env("PALACE_PATH", data.get("palace_path", DEFAULT_PALACE_PATH)),
            collection_name=_env(
                "COLLECTION", data.get("collection_name", DEFAULT_COLLECTION)
            ),
            audit_log_path=_env("AUDIT_LOG_PATH", data.get("audit_log_path")),
            auth_mode=_env("AUTH_MODE", data.get("auth_mode", "open")),
            enforce=_as_bool(_env("ENFORCE", data.get("enforce", False))),
            oidc_issuer=_env("OIDC_ISSUER", data.get("oidc_issuer")),
            oidc_jwks_url=_env("OIDC_JWKS_URL", data.get("oidc_jwks_url")),
            oidc_audience=_env("OIDC_AUDIENCE", data.get("oidc_audience")),
            oidc_sub_claim=_env("OIDC_SUB_CLAIM", data.get("oidc_sub_claim", "sub")),
            oidc_groups_claim=_env(
                "OIDC_GROUPS_CLAIM", data.get("oidc_groups_claim", "groups")
            ),
            oidc_tenant_claim=_env("OIDC_TENANT_CLAIM", data.get("oidc_tenant_claim")),
            default_tenant=_env("DEFAULT_TENANT", data.get("default_tenant")),
            scope_writer_groups=dict(data.get("scope_writer_groups", {}) or {}),
        )

        # Static-token table: a secret, loaded from its own file path so it can
        # be a mounted secret. Falls back to an inline table in the YAML for the
        # convenience of local dev only.
        tokens_file = _env("STATIC_TOKENS_FILE", data.get("static_tokens_file"))
        if tokens_file and os.path.isfile(tokens_file):
            cfg.static_tokens = _read_json_or_yaml(tokens_file)
        elif data.get("static_tokens"):
            cfg.static_tokens = data["static_tokens"]

        return cfg

    def validate(self) -> None:
        if self.auth_mode not in ("open", "static", "oidc"):
            raise ValueError(
                f"auth_mode must be 'open', 'static' or 'oidc', got {self.auth_mode!r}"
            )
        if self.auth_mode == "oidc" and not (self.oidc_issuer and self.oidc_jwks_url):
            raise ValueError("oidc auth_mode requires oidc_issuer and oidc_jwks_url")
        if self.auth_mode == "static" and not self.static_tokens:
            raise ValueError(
                "static auth_mode requires a non-empty static-token table "
                "(set MEMPALACE_TEAMS_STATIC_TOKENS_FILE or static_tokens in the config)"
            )


def _read_yaml(path: str) -> dict:
    import yaml  # lazy: only needed when a YAML config is actually used

    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _read_json_or_yaml(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        import yaml

        return yaml.safe_load(text) or {}
