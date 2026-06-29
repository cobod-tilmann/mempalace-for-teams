# Docker deployment (single-server, static-auth)

Containerized MemPalace for Teams for a single-server team pilot: one shared
palace, **static bearer-token auth** (real per-user identities), `enforce=false`
(value-first — shared reads, dashboard on). Implements the container described in
[`deploy/README.md`](README.md) ("Deferred work" item 1).

> 🔑 **Default auth is static.** Each user gets a bearer token mapped to a
> verified `{sub, tenant, groups}`, so every write is correctly attributed —
> which future-proofs the data for the day you switch enforcement on. The token
> table is a **secret**: it is not baked into the image, and the server **fails
> closed** (refuses to start) if it is missing. Generate it before first run
> (below). The port is still published to **`127.0.0.1` only** — never put it on
> the public internet.

## What you get

- Python 3.11-slim image, the package installed, core engine **pinned to
  `mempalace==3.3.5`** (the pin lives only in the image — upstream's `>=3.3`
  floor is untouched). The `oidc` extra is installed, so all auth modes work.
- Static bearer-token auth by default; `open` and `oidc` selectable via env.
- Embedded ChromaDB persistent store on a named volume (`palace-data`) → memory
  survives container restarts and redeploys.
- `restart: unless-stopped`, healthcheck on `GET /health`.

## Generating static-auth tokens (do this first)

The deployment reads a secret token table from
`deploy/secrets/static_tokens.json` (gitignored; mounted into the container at
`/secrets/static_tokens.json`). Generate it with the bundled helper — there are
two equivalent versions, pick whichever fits the host:

**PowerShell** (Windows, no Python needed):

```powershell
# From the repo root: two users in tenant "acme", both on the team:eng group
./deploy/gen_static_tokens.ps1 -Tenant acme -Groups team:eng alice bob
```

**Python** (any OS with Python 3):

```bash
python deploy/gen_static_tokens.py --tenant acme --groups team:eng alice bob
```

Either prints each user's token and writes the same JSON file:

```
  alice  tok-XQ8…   tenant=acme groups=team:eng
  bob    tok-7mPz…  tenant=acme groups=team:eng
```

- Per-user groups override the shared list — PS: `"carol=team:eng,div:retail"`,
  Python: same `"carol=team:eng,div:retail"` positional.
- Add one user later (keeps others' tokens): PS `-Merge dave`, Python `--merge dave`.
- The file is a secret — gitignored, never commit it. Distribute each token to
  its user out-of-band.

> Group ids use the scope ladder convention (`team:`/`div:`/`org:`). To make
> shared data future-proof for enforcement, write drawers with an **explicit**
> `scope` equal to a group id you generated (e.g. `"team:eng"`) — not the
> symbolic `"team"`, which only resolves once `enforce=true`.

## Build & run

```bash
docker compose up -d --build
docker compose ps            # STATUS should become healthy
```

First write triggers a one-time download of ChromaDB's bundled ONNX embedding
model (needs outbound internet once); it is then cached in the container layer.

### Verify

```bash
curl http://127.0.0.1:5555/health        # {"status":"ok",...}   (no auth)
curl http://127.0.0.1:5555/dashboard     # HTML activity dashboard (no auth)
```

## Point an MCP client at it

The MCP endpoint is **`POST http://127.0.0.1:5555/mcp`**. With static auth, send
the user's token as a bearer header:

```
Authorization: Bearer tok-XQ8…
```

Example `tools/call` (file a drawer, shared to the team scope):

```bash
curl -s http://127.0.0.1:5555/mcp \
  -H 'content-type: application/json' \
  -H 'Authorization: Bearer tok-XQ8…' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call",
       "params":{"name":"mempalace_add_drawer",
                 "arguments":{"wing":"proj","room":"notes","content":"hello","scope":"team:eng"}}}'
```

`owner` and `tenant` are taken from the token (not the request), so they cannot
be spoofed. A missing or unknown token gets `401`.

## Activity dashboard

A read-only activity page (no auth, exempt like `/health`) is served on the same
port:

**http://127.0.0.1:5555/dashboard**

It auto-refreshes every 15s and shows what's been filed and by whom. In pilot
mode it covers the shared pool; under `enforce=true` it renders an empty
enforced-mode page.

## Data & persistence

The palace lives in the `palace-data` named volume mounted at `/data/palace`.
It outlives `docker compose down`. To wipe it: `docker compose down -v`.

## Configuration

Config precedence is **env > YAML > default** (prefix `MEMPALACE_TEAMS_`). The
image bakes [`config.pilot.yaml`](config.pilot.yaml); the compose `environment:`
block sets the same values so they never drift. Override any of them there.

## Modes & auth (configurable)

**`static` is the default.** Every mode is selectable at runtime via env — no
rebuild. The image installs the `oidc` extra, so OIDC works out of the box.

| `AUTH_MODE` | What it does | `ENFORCE` | Extra setup |
|-------------|--------------|-----------|-------------|
| `static` (default) | Verified bearer tokens from a mounted secret table. No IdP. | `false` (default) or `true` | generate + mount the token file (above) |
| `open` | Identity from unverified `X-MP-*` headers. Attribution only — **not** authentication. | `false` | none; **localhost-only**; remove the token mount |
| `oidc` | Validate signed JWTs against an issuer's JWKS. | `true` | set `OIDC_ISSUER` + `OIDC_JWKS_URL` (+ audience) |

`ENFORCE` is independent of `AUTH_MODE`. The default `enforce=false` means writes
are *attributed* (real `owner`/`tenant`/`scope`) but reads are not ACL-gated —
the shared "team brain". Setting `ENFORCE=true` turns on per-drawer isolation +
scope gating; only meaningful with verified identity (`static`/`oidc`). The data
written under `enforce=false` is already enforce-ready, so flipping it later
needs no migration.

**Switch to `open` (no-auth demo).** Set `AUTH_MODE=open` and remove the
token-table bind-mount in `docker-compose.yml`. Identity then comes from
unverified `X-MP-User` / `X-MP-Tenant` / `X-MP-Groups` headers — localhost-only.

**Switch to `oidc`.** Set `AUTH_MODE=oidc`, `ENFORCE=true`, and the `OIDC_*` vars
(see the commented block in compose). Provider-agnostic (Okta, Auth0, Cognito,
Entra ID, …).

> `open` mode **must** stay localhost-only (no auth). With `static`/`oidc` you
> may widen the published port, but never expose it to the public internet.

## Known limitation: concurrency

The embedded ChromaDB store is **SQLite-backed and single-writer**. This was
tested directly, not assumed:

**Single container (this compose file), 10 concurrent writers × 5 writes = 50
genuinely simultaneous writes, plus 5 reader threads searching throughout:**

- ✅ All 50 writes succeeded, 50 distinct drawers persisted, final count exact.
- ✅ 150 concurrent reads all succeeded; observed counts rose monotonically
  (2 → 50) with no stale, partial, or corrupt results.
- ✅ No `database is locked` errors, no tracebacks in the container log.
- Writes serialize at roughly 0.4–0.5 s each (embedding + the single in-process
  client). Fine for a small team's interactive rate; a bottleneck under heavy
  automated write load.

Why it's safe here: a single container = a single app process = **one** shared
in-process Chroma client. ChromaDB serializes writes through that one client, so
SQLite never sees competing writers.

**Two containers sharing the same volume (the multi-replica scenario), 12
writers × 5 = 60 simultaneous writes split across both processes:**

- ⚠️ All 60 writes returned `"success": true` with **no errors** — but the two
  processes then reported **divergent totals** (81 vs 30 of the same store).
  Writes made through one process were **invisible** to the other.
- This is **silent split-brain**: two ChromaDB `PersistentClient`s on one SQLite
  file each keep their own in-memory segment/index state. There is no loud
  `database is locked`; the store simply diverges and reads disagree.

### Verdict

- **Single-container pilot (as shipped): safe for a small team.** Concurrent
  multi-user writes serialize cleanly with no loss or corruption.
- **Do NOT run multiple replicas against this embedded store.** It fails
  *silently* (split-brain), not loudly. The moment you scale horizontally — the
  `deploy/README.md` EKS path — you need a coordinated store.

The fix is **ChromaDB in server mode** (a separate `chromadb/chroma` service all
app instances talk to over HTTP), which is a separate, backward-compatible
change. Embedded mode remains the simple single-node default.
