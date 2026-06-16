# Deployment (not built yet)

The target host is **AWS EKS** (managed Kubernetes). Deployment artifacts are
**deliberately not in this repo yet** — the current pass is the design + the
application skeleton. This file records the plan so the design stays
deployment-compatible and the later pass has a clear starting point.

The application is already built to be deploy-ready:

- **Stateless HTTP** — identity rides in on every bearer token; no session store,
  so replicas scale horizontally behind a Service / load balancer.
- **No host-specific assumptions** — paths, ports, issuer/JWKS URL, the
  static-token table, and the team-write policy are all env-vars / mounted files.
- **Secrets externalised** — nothing sensitive is baked into the image.

## Deferred work (a later pass)

1. **Container image** — a Dockerfile installing the package + `mempalace`,
   running `python -m mempalace_teams`. Publish to a registry (ECR).
2. **Kubernetes manifests / Helm chart** — Deployment (N replicas), Service,
   Ingress (ALB) with TLS terminating the HTTPS MCP endpoint, readiness/liveness
   probes on `GET /health`.
3. **Secrets** — the OIDC config and (if used) the static-token table as
   Kubernetes Secrets sourced from a secret manager. Pod identity via IRSA for
   any AWS API access.
4. **Persistent palace storage across replicas** — resolve the storage question
   from `DESIGN.md`: a single shared collection needs shared read-write
   persistence (e.g. EFS), or adopt the per-tenant-collection escalation. An
   embedded single-writer store does not survive multiple replicas as-is.
5. **Embeddings at scale** — in-cluster embedding model vs a managed embeddings
   API. (Inherited open question from the engine.)

## Local / pilot run (works today)

No cluster required:

```bash
pip install -e .
mempalace-teams --config config.yaml      # static-token auth
```
