# Docker deployment (pilot mode, single-server)

Containerized **pilot-mode** MemPalace for Teams: one shared team palace, no
isolation, no OIDC. Implements the container described in
[`deploy/README.md`](README.md) ("Deferred work" item 1).

> ⚠️ **No authentication.** Pilot mode runs `enforce: false` + `auth_mode: open`:
> identity is read from unverified `X-MP-*` headers (attribution only). The
> compose file therefore publishes the port to **`127.0.0.1` only**. Do **not**
> bind it to a public interface or put it on the internet — anyone who can reach
> the port can read and write the whole palace.

## What you get

- Python 3.11-slim image, the package installed, core engine **pinned to
  `mempalace==3.3.5`** (the pin lives only in the image — upstream's `>=3.3`
  floor is untouched).
- Embedded ChromaDB persistent store on a named volume (`palace-data`) → memory
  survives container restarts and redeploys.
- `restart: unless-stopped`, healthcheck on `GET /health`.

## Build & run

```bash
docker compose up -d --build
docker compose ps            # STATUS should become healthy
```

First write triggers a one-time download of ChromaDB's bundled ONNX embedding
model (needs outbound internet once); it is then cached in the container layer.

### Verify

```bash
curl http://127.0.0.1:5555/health        # {"status":"ok",...}
curl http://127.0.0.1:5555/dashboard     # HTML activity dashboard
```

## Point an MCP client at it

The MCP endpoint is **`POST http://127.0.0.1:5555/mcp`**. Pilot identity is sent
as headers (unverified, attribution only):

```
X-MP-User:   alice
X-MP-Tenant: acme
X-MP-Groups: team:payments
```

Example `tools/call` (file a drawer):

```bash
curl -s http://127.0.0.1:5555/mcp \
  -H 'content-type: application/json' \
  -H 'X-MP-User: alice' -H 'X-MP-Tenant: acme' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call",
       "params":{"name":"mempalace_add_drawer",
                 "arguments":{"wing":"proj","room":"notes","content":"hello","scope":"team"}}}'
```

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

Pilot/open is the **default**, but every mode the server implements is selectable
at runtime via env — no rebuild. The image installs the `oidc` extra, so OIDC
works out of the box.

| `AUTH_MODE` | What it does | `ENFORCE` | Extra setup |
|-------------|--------------|-----------|-------------|
| `open` (default) | Identity from unverified `X-MP-*` headers. Attribution only — **not** authentication. | `false` | none; **localhost-only** |
| `static` | Authenticated bearer tokens from a mounted secret table. No IdP. | `false` or `true` | mount the token file, set `STATIC_TOKENS_FILE` |
| `oidc` | Validate signed JWTs against an issuer's JWKS. | `true` | set `OIDC_ISSUER` + `OIDC_JWKS_URL` (+ audience) |

`ENFORCE=true` turns on per-drawer ACL enforcement (tenant isolation + scope
gating). It is independent of `AUTH_MODE`, but only meaningful with a verified
identity (`static`/`oidc`).

**Static-token auth.** Create a secret table (never commit it):

```json
{
  "tok-alice": { "sub": "alice", "tenant": "acme", "groups": ["team:payments"] },
  "tok-bob":   { "sub": "bob",   "tenant": "acme", "groups": ["team:payments"] }
}
```

In `docker-compose.yml`, uncomment the bind-mount and set:

```yaml
    environment:
      MEMPALACE_TEAMS_AUTH_MODE: "static"
      MEMPALACE_TEAMS_STATIC_TOKENS_FILE: "/secrets/static_tokens.json"
      # MEMPALACE_TEAMS_ENFORCE: "true"   # optional: turn on ACL enforcement
    volumes:
      - ./secrets/static_tokens.json:/secrets/static_tokens.json:ro
```

Clients then send `Authorization: Bearer tok-alice` instead of `X-MP-*` headers.

**OIDC auth.** Set `AUTH_MODE=oidc`, `ENFORCE=true`, and the `OIDC_*` vars
(see the commented block in compose). Provider-agnostic (Okta, Auth0, Cognito,
Entra ID, …).

> Pilot/open mode **must** stay localhost-only (no auth). With `static`/`oidc`
> you may widen the published port, but never expose it to the public internet.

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
