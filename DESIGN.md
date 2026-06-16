# Design — MemPalace for Teams

This document records the decisions that shape the team edition and the reasoning
behind them. It is the durable counterpart to the code: read it before changing
the tenancy model or the auth layer.

## Problem

The single-user [MemPalace](https://github.com/MemPalace/mempalace) is, by design,
a trivial local tool: one palace, no identity, wide-open on localhost. It already
speaks MCP over a **stateless streamable-HTTP transport** (a single JSON-RPC
`POST /mcp` endpoint plus a `GET /health` probe). That transport is the only part
of "make it a team server" that was genuinely fiddly, and it already exists.

What does *not* exist, and is the entire job of this repo:

1. **Identity** — who is calling. Today: nobody knows.
2. **Server-enforced isolation** — user A must not read user B's drawers, even by
   forging a filter. Trust-the-client is unacceptable for a shared deployment.
3. **A visibility model** — private per-user memory *and* shared team knowledge.
4. **Multi-user-scale storage and embeddings.**
5. **An always-on host** instead of a personal machine.

## Non-goals (for this repo)

- Changing the personal MemPalace tool. It stays single-user and simple. This is
  why the team edition is a *separate* repo with a *separate* product surface.
- Re-implementing the memory engine. The core (vector store, search, knowledge
  graph) is consumed as a dependency.

---

## Decision 1 — Authentication: OIDC / JWT bearer, provider-agnostic

**Decision.** Authenticate every request with a bearer token. The production
verifier validates a signed **JWT against an OIDC issuer's JWKS**; the principal's
subject (`sub`) becomes the drawer `owner`, and a groups claim drives the
team-write policy. The verifier is **pluggable and provider-agnostic** — Okta,
Auth0, Cognito, Entra ID, or any OIDC-compliant issuer.

A second verifier, **`static`**, maps opaque tokens to identities from a secret
table. It needs no identity provider and is the path for an initial small-team
pilot and for the test suite. Both verifiers yield the same `Principal`, so
swapping them changes nothing downstream.

**Why JWT over "something simpler".** A bearer-JWT is the only option that is both
*stateless* and *enforceable*:

- Stateless: the server verifies the signature against cached JWKS keys and reads
  the claims. No session store, no sticky sessions → the server scales
  horizontally behind a load balancer (which matters for the Kubernetes target).
- Enforceable: identity is cryptographically bound to the token, not asserted by
  the client in a body field.

A shared API key or "trust an `X-User` header" fails the isolation requirement
the moment two users share a deployment.

**Phasing.** Pilot runs `static` auth (a handful of tokens, no IdP). Production
flips `auth_mode` to `oidc`. No other code changes.

---

## Decision 2 — Data model: one palace, per-drawer ACL

> **Note:** the flat `visibility: private | team` described here is **generalised by
> Decision 5** (the scope ladder). This section is kept for the reasoning; in the
> code `visibility` is now a resolved `scope` (private → team → division →
> enterprise). The "one palace, per-drawer ACL" decision itself stands.

**Decision.** Keep **one** MemPalace collection. Enforce isolation with three
**server-controlled** metadata fields on every drawer, plus a scope clause the
server always ANDs into reads:

```
owner       = principal.sub          # who wrote it
tenant      = principal.tenant       # the hard isolation boundary
visibility  = "private" | "team"     # private = owner-only; team = whole tenant
```

Read scope (server-built, client cannot remove it):

```
tenant == me  AND  ( (visibility == private AND owner == me)  OR  visibility == team )
                AND  <optional client wing/room filters, narrow-only>
```

Write rules: the server **strips** any client-supplied `owner`/`tenant`/
`visibility` and **re-derives** them from the verified token. `visibility`
defaults to `private`; publishing `team` is gated by a write policy (a group
check). The client cannot self-assign ownership, tenant, or shared visibility.

**Why one-palace-with-ACL over a palace-per-user.**

- The engine is *already* a single collection keyed by metadata, and its search
  path *already* filters with a metadata `where` clause. Per-drawer ACL reuses
  that exact mechanism — minimal new code, one embedding index.
- Shared team knowledge — the entire reason a team wants this — is cheap: a `team`
  drawer is one row everyone in the tenant can search. With separate palaces,
  shared search becomes a cross-palace fan-out/merge, and you still have to ACL
  the shared palace as a special case.
- Isolation does **not** depend on munging wing names. Because `owner`/`tenant`
  are separate metadata, two users can safely reuse the same logical wing name
  (`notes`, `decisions`, …) with zero collision.

**Forge-resistance** is the crux, and it is structural: client `wing`/`room`
filters are *appended to the same `AND`* as the ownership clause, so they can only
shrink the result set. There is no argument a client can pass that removes the
`owner == me OR visibility == team` term. The acceptance test proves this
(`tests/test_isolation_acceptance.py`).

**Scaling lever (documented, not built).** At large scale, escalate from one
collection to **one collection per *tenant*** (not per user). That bounds index
size per team and lets a noisy tenant be isolated/migrated independently, while
keeping the same per-drawer ACL within a tenant. This is a config/engine change,
not a model change.

---

## Decision 3 — Vendor the core, do not fork

**Decision.** Depend on the published `mempalace` package for the engine
primitives (the ChromaDB backend, input sanitisers, the knowledge graph).
Re-implement only the thin transport + dispatch, with tenancy woven through.

**Why.** The core MCP dispatch is small, but its handlers use process-global
singletons and carry no identity — they cannot be called per-tenant as-is. The
clean port is: reuse the *library*, re-implement the ~150 lines of *transport and
dispatch* so that every tool runs inside a per-request context carrying the
verified principal. Forking would mean maintaining a divergent copy of the whole
engine forever; vendoring keeps the personal tool lean (the explicit reason for a
separate repo) and lets the team edition pick up upstream fixes.

`engine.py` is the **only** module that imports `mempalace`, and it is
deliberately **ACL-agnostic**: it takes an already-scoped `where` clause and
already-stamped metadata and just executes them. All security logic stays in the
pure, testable `tenancy/` package.

---

## Decision 4 — Hosting: AWS EKS (design-compatible, not built here)

**Decision.** The eventual host is **AWS EKS** (managed Kubernetes). This repo
keeps the design EKS-compatible but does **not** build the deployment yet (see
`deploy/README.md` for the deferred plan).

EKS-compatibility constraints honoured by the code today:

- **Containerisable** — no host-specific paths; everything via env/config.
- **Stateless HTTP** — identity rides in on each token; no shared session store,
  so replicas scale horizontally behind a Service/ALB.
- **Externalised config and secrets** — issuer/JWKS URL, the static-token table,
  the palace path, and the team-write policy are all env-vars / mounted files,
  never baked into the image.

Open storage question deferred to deployment: a single shared collection across
replicas wants shared read-write persistence (e.g. EFS) or the per-tenant-
collection escalation above; an embedded ChromaDB file is single-writer and will
need revisiting at that point.

---

## Decision 5 — Many teams, divisions, enterprise: the scope ladder

The team edition must scale past one team to a whole enterprise — many teams,
teams-of-teams (divisions), and enterprise-wide knowledge — without per-team
servers or a federation. The key move: **separate the two jobs `tenant` was
doing.**

- `tenant` = the **enterprise** (the company). One enterprise = one deployment =
  one hard isolation wall. (If productised for multiple customers, tenant =
  customer; until then there is exactly one.)
- Visibility *within* the enterprise is a **scope ladder**, not a flat
  private/team flag.

**The scope ladder.** Every drawer has an `owner` plus a `scope`:

```
private  ->  team:<id>  ->  div:<id>  ->  org:<id>
```

- `private` = owner only (`owner == me`).
- the rest are **group ids straight from the OIDC `groups` claim**. The IdP is
  the org chart; the server stores no separate tree.

Read rule — one mechanism for every level:

```
visible if  owner == me  OR  scope ∈ my_groups
```

**Rollup is automatic, because tokens carry the full group set.** A payments
engineer's token lists `[team:payments, div:retail, org:acme]`. So a drawer
scoped to `div:retail` is visible to everyone whose token contains that division
group — i.e. all teams under it — with no server-side tree walk. "Publish to the
division" fans down to the division for free. (This assumes the IdP emits
ancestor groups, the standard config; if it does not, server-side hierarchy
expansion becomes necessary — deferred, below.)

**Symbolic levels, resolved server-side.** A caller says
`scope = "private" | "team" | "division" | "enterprise"` — symbolic, not a raw
group id. The server resolves the symbol to *that caller's* group of the matching
type, using a naming convention on group ids (`team:` / `div:` / `org:`). So an
agent says "publish this to the division" and never needs to know the concrete
id. (Edge: a caller in two divisions makes "division" ambiguous → require an
explicit group id in that case.)

**Write policy tightens as scope widens.** Reading at any level you belong to is
open; *publishing* is gated harder the wider you go. `TeamPolicy` generalises to
per-level writer groups: anyone may publish to their own team; only e.g.
`div-publishers` to a division; only `knowledge-stewards` to the enterprise. A
wider blast radius needs a higher bar.

**Topology: one enterprise server, not per-team.** Per-team servers re-create the
problem — enterprise knowledge has nowhere to live and cross-team search/linking
becomes an N-server federation. One deployment + group-scoped ACL gives the whole
hierarchy in one index: a single query spans every level you are entitled to, and
an enterprise drawer can be tunnel-linked to a team drawer because they share a
palace.

**Start simple:**
- One scope per drawer (one audience). Re-file/duplicate if something genuinely
  needs two unrelated audiences; no multi-scope lists yet.
- Flat IdP groups (emit ancestors); no server-side org tree.
- Deferred: server-side hierarchy expansion (parents see children when the IdP
  does *not* emit ancestors); multi-scope drawers. Add only on real need.

The current skeleton's flat `private | team` is the special case of this ladder
where the only group level is the team. Generalising = swap the `visibility` enum
for a resolved `scope`, and change the read clause from `visibility == team` to
`scope ∈ my_groups`. Engine and transport are unchanged.

## Decision 6 — Pilot mode first (enforcement is a switch, not a prerequisite)

The enterprise scope model (Decisions 1–5) is real and tested, but *enforcing* it
is not what proves the product is worth having. So the default mode is a
**value-first pilot**, and enforcement is a single switch (`enforce`) flipped once
the value is shown.

- **Pilot (`enforce=false`, default):** identity from unverified headers
  (`auth_mode=open`); the shared palace is one team brain; reads run over the whole
  pool with the core's hybrid BM25+vector search; writes are *tagged* with
  owner/scope (attribution + a label) but not gated. A read-only `/dashboard`
  surfaces "what's been written, by whom" — the value story made visible.
- **Enforced (`enforce=true`):** verified identity (`auth_mode=oidc`) + the
  per-drawer ACL. The pilot already stamps owner/tenant/scope on every write, so
  flipping the switch needs no data migration — the labels become walls.

This is a deliberate "security as an afterthought" for an internal, non-sensitive,
trust-the-room audience; the honest tradeoff is written down (README + CHANGELOG:
no isolation in pilot, don't store sensitive data). The enforcement code is not
deleted or stubbed — it's exercised by the full acceptance suite and sits behind
the flag, so "turn on security" is a config change, not a project.

It also resolves the hybrid-search gap cheaply: with enforcement off the team
edition calls the core hybrid `search_memories()` directly (BM25 included) and
doesn't need the ACL-`where` passthrough at all. The passthrough only matters the
day enforcement is on and scope must *gate* search, not just label it.

## Architecture

```
            ┌──────────────────────── MemPalace for Teams ────────────────────────┐
 client ──► │  BearerAuthMiddleware ─► /mcp route ─► dispatch ─► tenant-aware tool │
  (MCP,     │        │  verify token        │ build       │ JSON-RPC    │  build    │
  bearer    │        ▼                      ▼ ToolContext ▼             ▼  where /  │
  JWT)      │   TokenVerifier          Principal      TOOLS registry   stamp meta  │
            │   (static | oidc)                                          │         │
            │                                                            ▼         │
            │                                              engine.py (ACL-agnostic)│
            └────────────────────────────────────────────────────────────│────────┘
                                                                           ▼
                                                          vendored MemPalace core
                                                          (ChromaDB collection)
```

- **`auth/`** turns a token into a verified `Principal`. Nothing downstream
  trusts anything about identity except the `Principal`.
- **`tenancy/`** is pure logic: `build_read_where` (the scope clause) and
  `build_write_metadata` (server-stamped fields) + the team-write `policy`.
- **`server/`** is the transport: middleware, dispatch, and the tool handlers
  that glue `tenancy` to `engine`.
- **`engine.py`** executes scoped queries against the vendored core.

## Implemented beyond the initial skeleton

- **Diary tools** (`diary_write` / `diary_read`) — a per-principal journal stored
  as private scoped drawers; never visible to another user.
- **Knowledge-graph tools** (`kg_add` / `kg_query` / `kg_invalidate`). Decision:
  triples are stored **in the same collection as scoped drawers**
  (`type: kg_triple`), *not* in the core's single-tenant SQLite graph. This gives
  facts the whole ACL model for free — they are tenant-isolated and can themselves
  be private / team / division / enterprise scoped, with the same rollup as
  drawers. (The core SQLite KG has no tenant dimension, so reusing it would have
  meant bolting one on; storing triples as drawers is simpler and consistent.)
- **Principal-tagged audit log** (`audit.py`) — every write records *who* did it,
  for a team audit trail (distinct from the core's identity-blind write-ahead log).
- **Pilot mode + activity dashboard** — see Decision 6. `/dashboard` renders recent
  activity (who wrote what, when, at what scope) from the same `owner` field the
  write path stamps, so it works unchanged once enforcement is on.

## Deferred (tracked as follow-on work)

- **Tunnel / traverse tools.** Cross-wing links. Lower priority; when added they
  must be scoped so a tunnel can never bridge two tenants (and ideally carry their
  own scope like any drawer).
- **Hybrid search wiring.** The ACL-`where` passthrough now exists in the core
  searcher, but the team edition installs the *published* package and so still
  issues a scoped vector-only query. Once a mempalace release carries the
  passthrough, switch `engine.search` to the core hybrid `search_memories(where=…)`
  and drop the reimplemented path. (No BM25 re-ranking until then.)
- **KG temporal re-assertion.** `kg_invalidate` sets an end date, but re-adding an
  invalidated triple hits the deterministic-id no-op; multiple validity intervals
  per fact are not modelled yet.
- **Deployment.** Containerisation and Kubernetes manifests (see `deploy/`).
- **Storage at scale.** Per-tenant collections + shared-RW persistence.
