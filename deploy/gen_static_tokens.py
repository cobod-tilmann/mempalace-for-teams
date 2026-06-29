#!/usr/bin/env python3
"""Generate a static-auth token table for MemPalace for Teams.

Static auth maps an opaque bearer token to a verified identity
(``{sub, tenant, groups}``). This writes that table as JSON — the file the
server reads via ``MEMPALACE_TEAMS_STATIC_TOKENS_FILE`` (mounted into the
container by docker-compose at ``/secrets/static_tokens.json``).

The table is a SECRET (treat it like a password file). It is written under
``deploy/secrets/`` which is gitignored, and is never baked into the image.

Examples
--------
Two users in tenant ``acme``, both on the ``team:eng`` group:

    python deploy/gen_static_tokens.py --tenant acme --groups team:eng alice bob

Per-user groups override the shared ``--groups`` (use ``user=grp1,grp2``):

    python deploy/gen_static_tokens.py --tenant acme --groups team:eng \\
        alice "carol=team:eng,div:retail"

Add a user to an existing table without regenerating everyone else's token:

    python deploy/gen_static_tokens.py --tenant acme --groups team:eng --merge dave

Group ids follow the scope ladder's naming convention: ``team:<id>`` /
``div:<id>`` / ``org:<id>``. To make data future-proof for enforcement, write
drawers with an explicit ``scope`` equal to one of these group ids.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys

DEFAULT_OUT = os.path.join(os.path.dirname(__file__), "secrets", "static_tokens.json")


def _parse_user(spec: str, default_groups: list[str]) -> tuple[str, dict]:
    """Parse a ``user`` or ``user=grp1,grp2`` spec into (sub, groups)."""
    if "=" in spec:
        sub, _, grp_csv = spec.partition("=")
        groups = [g.strip() for g in grp_csv.split(",") if g.strip()]
    else:
        sub, groups = spec, list(default_groups)
    sub = sub.strip()
    if not sub:
        raise ValueError(f"empty username in spec {spec!r}")
    return sub, {"sub": sub, "tenant": None, "groups": groups}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="Generate a static-auth bearer-token table.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("users", nargs="+", help="usernames, or user=grp1,grp2 specs")
    p.add_argument("--tenant", required=True, help="enterprise/tenant id for all users")
    p.add_argument(
        "--groups",
        default="",
        help="comma-separated default groups for users without an explicit list "
        "(e.g. 'team:eng' or 'team:eng,div:retail')",
    )
    p.add_argument("--out", default=DEFAULT_OUT, help=f"output path (default: {DEFAULT_OUT})")
    p.add_argument(
        "--merge",
        action="store_true",
        help="keep existing entries in --out and add/replace only the named users",
    )
    p.add_argument(
        "--token-bytes", type=int, default=24, help="entropy per token (default 24)"
    )
    args = p.parse_args(argv)

    default_groups = [g.strip() for g in args.groups.split(",") if g.strip()]

    table: dict[str, dict] = {}
    if args.merge and os.path.isfile(args.out):
        with open(args.out, "r", encoding="utf-8") as fh:
            table = json.load(fh)

    # Resolve users first so a bad spec fails before we touch the file.
    resolved: list[tuple[str, dict]] = []
    for spec in args.users:
        sub, ident = _parse_user(spec, default_groups)
        ident["tenant"] = args.tenant
        resolved.append((sub, ident))

    created: list[tuple[str, str, dict]] = []
    for sub, ident in resolved:
        token = "tok-" + secrets.token_urlsafe(args.token_bytes)
        # If merging, drop any existing token(s) for this sub so they get one entry.
        for tok in [t for t, v in table.items() if v.get("sub") == sub]:
            del table[tok]
        table[token] = ident
        created.append((sub, token, ident))

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(table, fh, indent=2)
        fh.write("\n")
    try:
        os.chmod(args.out, 0o600)  # best effort; no-op semantics on some platforms
    except OSError:
        pass

    print(f"Wrote {len(table)} entr{'y' if len(table) == 1 else 'ies'} to {args.out}\n")
    print("Distribute these tokens to each user (Authorization: Bearer <token>):\n")
    width = max((len(s) for s, _, _ in created), default=4)
    for sub, token, ident in created:
        grp = ",".join(ident["groups"]) or "(none)"
        print(f"  {sub.ljust(width)}  {token}   tenant={ident['tenant']} groups={grp}")
    print("\nThis file is a SECRET - it is gitignored; do not commit or share it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
