# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and the project aims to follow
semantic versioning.

## [0.3.0] — 2026-06-16

Added the diary, knowledge-graph, and audit surface — all tenant- and
scope-aware — bringing the tool count to 13.

### Added
- **Diary tools** `mempalace_diary_write` / `mempalace_diary_read`: a per-principal
  journal stored as private scoped drawers (never visible to another user).
- **Knowledge-graph tools** `mempalace_kg_add` / `mempalace_kg_query` /
  `mempalace_kg_invalidate`: facts stored as scoped drawers (`type: kg_triple`) in
  the same collection, so they get the full ACL model — tenant-isolated and
  publishable at private/team/division/enterprise scope. `kg_invalidate` is
  owner-only and sets an end date; `kg_query` returns active facts in scope.
- **Principal-tagged audit log** (`audit.py`, `AuditLog`): every write records who
  did it; wired into add/delete/diary/kg. Configurable via `audit_log_path`
  (in-memory only when unset).
- Engine: `get_where` (metadata reads) and `update_metadata` (guarded metadata
  patch) on `PalaceEngine` and the test fake.
- Tests: diary isolation, KG scope + direction + owner-only invalidation, and
  audit attribution. Suite now 36 tests.

### Design
- KG triples live in the collection as scoped drawers rather than the core's
  single-tenant SQLite graph — see `DESIGN.md` "Implemented beyond the initial
  skeleton". Tunnel/traverse tools remain deferred.

## [0.2.0] — 2026-06-16

Generalised the flat private/team visibility into the **enterprise scope ladder**
(`private → team → division → enterprise`). See `DESIGN.md` "Decision 5".

### Changed
- **`tenant` now means the enterprise** (the hard isolation wall), not a team.
- **`visibility` enum replaced by a resolved `scope`** on every drawer. Beyond
  `private`, a scope is an OIDC group id (`team:`/`div:`/`org:`). The read clause
  is now `tenant == me AND ((scope == private AND owner == me) OR scope ∈ my_groups)`.
- **`add_drawer` takes `scope`** (was `visibility`). Callers pass a symbolic level
  (`"team"`/`"division"`/`"enterprise"`) which the server resolves to *their* group
  of that type; an explicit group id is also accepted (membership required).
- **`TeamPolicy` → `ScopePolicy`** with a per-level publisher gate
  (`{level -> [writer groups]}`); the bar tightens as scope widens.
- Config: `team_writer_groups` (flat list) → `scope_writer_groups` (per-level map).

### Added
- `resolve_scope` (symbolic/explicit → concrete, with membership + ambiguity
  checks) and `scope_level` helpers in `tenancy/scoping.py`.
- Acceptance tests for division rollup (a drawer scoped to a division is visible
  to every team under it) and the cross-enterprise wall. Suite now 30 tests.

### Migration
- Replace `visibility="team"` with `scope="team"` (or `"division"`/`"enterprise"`).
- Drawers written by 0.1.0 carry `visibility`, not `scope`; a one-off backfill
  (map `visibility=private→private`, `visibility=team→<team group>`) is needed
  before mixing 0.1.0 and 0.2.0 data. (No production data exists yet — skeleton.)

## [0.1.0] — 2026-06-16

Initial skeleton: design pinned, multi-user layer implemented and tested.

### Added
- **Auth layer** (`auth/`): `Principal`, a pluggable `TokenVerifier` with a
  `StaticTokenVerifier` (no-IdP pilot/tests) and a provider-agnostic
  `OIDCVerifier` (JWT-against-JWKS, optional PyJWT dependency), and a Starlette
  `BearerAuthMiddleware` that authenticates every request (`/health` exempt).
- **Tenancy layer** (`tenancy/`): `build_read_where` (the server-enforced read
  scope), `build_write_metadata` (server-stamped `owner`/`tenant`/`visibility`,
  client-reserved-key stripping), and a `TeamPolicy` gating team-visible writes.
- **Server** (`server/`): Starlette app factory, JSON-RPC dispatch threaded with
  a per-request `ToolContext`, and eight tenant-aware tools (`mempalace_status`,
  `_get_taxonomy`, `_list_wings`, `_list_rooms`, `_search`, `_get_drawer`,
  `_add_drawer`, `_delete_drawer`).
- **Engine adapter** (`engine.py`): an ACL-agnostic wrapper over the vendored
  `mempalace` core (lazily imported).
- **Config** (`config.py`): env + YAML config with externalised secrets.
- **Tests**: scoping unit tests, verifier tests, and an end-to-end
  server-enforced-isolation acceptance suite (runs without ChromaDB via a
  faithful in-memory `where`-evaluator).
- **Docs**: `README.md`, `DESIGN.md` (the four pinned decisions), `deploy/README.md`
  (deferred Kubernetes plan), example `.env` and `config.yaml`.

### Design decisions (see `DESIGN.md`)
- Auth: OIDC/JWT bearer, provider-agnostic, pluggable verifier (static for pilot).
- Data model: one palace, per-drawer ACL via server-injected metadata + a read
  scope clause the client cannot widen. (Chosen over palace-per-user.)
- Lineage: vendor the `mempalace` core as a dependency; do not fork.
- Hosting: AWS EKS — design kept compatible; deployment deferred to a later pass.

### Not included (deferred — see `DESIGN.md` "Deferred")
- Knowledge-graph / diary / tunnel tools (need tenancy treatment first).
- Hybrid (BM25) search reuse (needs an ACL-`where` passthrough upstream).
- Containerisation and Kubernetes manifests.
- Principal-tagged write audit log; per-tenant collections at scale.
