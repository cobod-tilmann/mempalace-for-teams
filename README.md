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

> Status: **alpha.** Runs in **pilot mode by default** — value-first: a shared
> team memory with hybrid search and an activity dashboard, *no enforcement*. The
> full auth + per-drawer ACL model is built and tested; flip `enforce=true` to turn
> it on. A single-server **Docker** deployment for pilot mode is available —
> see [`deploy/DOCKER.md`](deploy/DOCKER.md). The Kubernetes/EKS path is still
> deferred — see [`deploy/README.md`](deploy/README.md).

## Running modes

One switch, `enforce`:

- **Pilot (default, `enforce=false`)** — value-first. No enforcement: the shared
  palace is one team brain. Reads run over the whole pool with hybrid BM25+vector
  search; writes are *tagged* with who wrote them and at what scope (a label, not
  a wall). Identity comes from unverified `X-MP-User` / `X-MP-Tenant` /
  `X-MP-Groups` headers. A read-only **dashboard** at `/dashboard` shows the
  activity — what's been filed and by whom. ⚠️ No isolation; don't put sensitive
  data in a pilot instance.
- **Enforced (`enforce=true`)** — verified identity (`auth_mode=oidc`) + the
  per-drawer ACL described below, on every read and write. Nothing to rebuild;
  pilot data already carries the fields the ACL needs.

The next section describes **enforced** mode.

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

Pluggable, provider-agnostic. Three modes:

- **`open`** (pilot default) — no verification; identity from `X-MP-*` headers,
  used only for attribution. Pair with `enforce=false`.
- **`static`** — a `token -> {sub, tenant, groups}` table from a secret file. No
  IdP; for a pilot that wants real tokens, or for tests.
- **`oidc`** — validates a signed JWT against an issuer's JWKS (Okta, Auth0,
  Cognito, Entra ID, …). `sub` becomes `owner`; a groups claim drives scope
  resolution and the write policy. Pair with `enforce=true` for the full model.

All three produce the same `Principal`, so switching changes nothing downstream.

## Quick start (pilot mode — zero config)

```bash
pip install -e .          # installs mempalace + starlette + uvicorn
mempalace-teams           # pilot mode: auth_mode=open, enforce=false
# or: python -m mempalace_teams
```

Or run it in Docker (single-server pilot, localhost-only, data on a volume):

```bash
docker compose up -d --build      # see deploy/DOCKER.md
```

- **MCP endpoint:** `http://HOST:PORT/mcp` — optionally send `X-MP-User` /
  `X-MP-Tenant` headers to attribute writes (defaults are used otherwise).
- **Dashboard:** open `http://HOST:PORT/dashboard` in a browser to see what's
  been filed and by whom.

To turn on enforcement later, set `auth_mode=oidc` + `enforce=true` (see
`config.example.yaml`) and point clients at it with an `Authorization: Bearer
<jwt>` header.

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
deploy/        DOCKER.md (pilot container, built) + README.md (EKS notes, deferred)
```

## License

MIT — same as the upstream MemPalace engine it builds on.
