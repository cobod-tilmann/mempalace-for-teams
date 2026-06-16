# MemPalace for Teams

A multi-tenant, auth-enforcing edition of [MemPalace](https://github.com/MemPalace/mempalace) —
the semantic-memory MCP server that gives AI agents a searchable long-term memory.

The single-user MemPalace is a trivial local tool: one palace, wide-open on
localhost, no notion of identity. **MemPalace for Teams** adds the pieces a shared
deployment needs, without bloating the personal tool:

- **Identity** — every request carries a bearer token; the server knows who is calling.
- **Server-enforced isolation** — one user cannot read another's private memory,
  even by forging a filter argument. The server, not the client, decides scope.
- **A scope ladder** — keep your own private notes, *and* publish shared
  knowledge to your team, your division, or the whole enterprise.

It is a **separate product in a separate repo**. The core MemPalace engine is a
*dependency*, not a fork, so the personal tool stays lean and the team edition can
track upstream fixes. See [`DESIGN.md`](DESIGN.md) for the architecture and the
reasoning behind each decision.

> Status: **alpha skeleton.** The auth + tenancy layers and the server are
> implemented and tested; the security-critical isolation logic has an end-to-end
> acceptance test. Deployment (containerisation, Kubernetes) is intentionally not
> included yet — see [`deploy/README.md`](deploy/README.md).

## How isolation works

Everything lives in one MemPalace collection. Each drawer carries three
**server-controlled** metadata fields that the client can never set:

| field    | meaning                                                              |
|----------|---------------------------------------------------------------------|
| `owner`  | the caller's subject id — who wrote the drawer                       |
| `tenant` | the caller's **enterprise** — the hard isolation boundary           |
| `scope`  | where it's published: `private`, or a group id (`team:`/`div:`/`org:`) |

On every **read**, the server ANDs a scope clause into the query:

```
tenant == you  AND  ( (scope == private AND owner == you)  OR  scope ∈ your-groups )
```

Client-supplied `wing`/`room` filters are appended to the same `AND`, so they can
only *narrow* results — never widen them. Forging `wing="someone-elses-wing"` is
still ANDed with the scope clause and returns nothing.

On every **write**, the server strips any client-supplied `owner`/`tenant`/
`scope` and re-derives them from the verified token. The target scope must be one
you belong to; publishing at wider scopes can be gated by a per-level write policy.

### The scope ladder

`scope` is a ladder, not a flag:

```
private  ->  team  ->  division  ->  enterprise
```

Beyond `private` (owner-only), every level is just an **OIDC group** — and you
name the level *symbolically* (`"team"`, `"division"`, `"enterprise"`); the server
resolves it to *your* group of that type via a `team:` / `div:` / `org:` naming
convention. Because a token carries your whole membership
(`[team:payments, div:retail, org:acme]`), publishing to `division` automatically
fans down to every team in that division — no server-side org chart. One
enterprise = one deployment = one hard wall (`tenant`); the ladder is the soft
visibility *inside* it. See [`DESIGN.md`](DESIGN.md) "Decision 5" for the full model.

## Authentication

Pluggable, provider-agnostic. Two verifiers ship:

- **`static`** — a `token -> {sub, tenant, groups}` table loaded from a secret
  file. No identity provider required; ideal for a small pilot and for tests.
- **`oidc`** — validates a signed JWT against an issuer's JWKS. Works with any
  OIDC provider (Okta, Auth0, Cognito, Entra ID, …). `sub` becomes `owner`; a
  groups claim drives the team-write policy.

Both produce the same `Principal`, so switching providers changes nothing else.

## Quick start (pilot / static auth)

```bash
pip install -e .                      # installs mempalace + starlette + uvicorn
cp .env.example .env                  # edit to taste
cp config.example.yaml config.yaml    # set a static-token table (a secret!)

mempalace-teams --config config.yaml
# or: python -m mempalace_teams --config config.yaml
```

Then point an MCP client at `http://HOST:PORT/mcp` with an
`Authorization: Bearer <token>` header.

## Development

```bash
pip install -e '.[dev]'
pytest                # 17 tests incl. the isolation acceptance suite
ruff check src tests
```

The isolation acceptance test (`tests/test_isolation_acceptance.py`) runs the real
tool handlers and the real scoping logic against an in-memory store, so a
regression in the where-clause construction fails the build. It also runs
standalone without pytest:

```bash
PYTHONPATH=src python -m tests.test_isolation_acceptance
```

## Layout

```
src/mempalace_teams/
  auth/        principal, token verifiers (static + OIDC), bearer middleware
  tenancy/     scope ladder (the isolation core) + per-level write policy
  server/      Starlette app, JSON-RPC dispatch, tenant-aware tools
               (drawers, search, diary, knowledge-graph)
  engine.py    ACL-agnostic adapter over the vendored MemPalace core
  audit.py     principal-tagged write audit log
  config.py    env + YAML config (secrets externalised)
tests/         scoping, verifier, diary/KG/audit, and isolation acceptance tests
deploy/        deployment notes (Kubernetes target — not built yet)
```

## License

MIT — same as the upstream MemPalace engine it builds on.
