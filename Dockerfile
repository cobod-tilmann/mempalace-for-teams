# MemPalace for Teams — pilot-mode container image.
#
# Installs the package plus the core engine, PINNED to a known-good release
# (mempalace==3.3.5). The pin lives only here / in the image layer; upstream's
# pyproject.toml floor of ">=3.3" is left untouched.
#
# Runs the documented entrypoint: `python -m mempalace_teams`.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# libgomp1 is required by onnxruntime, which chromadb uses for its default
# (bundled) embedding model. Nothing else is needed — core deps ship wheels.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Project metadata + source first, so the install layer caches on code changes.
COPY pyproject.toml README.md ./
COPY src ./src
COPY deploy/config.pilot.yaml ./config.pilot.yaml

# Install the package WITH the oidc extra (PyJWT[crypto]) so all auth modes —
# open (pilot), static, and oidc — are selectable at runtime via config/env.
# Then PIN the core engine explicitly. Doing the pin last guarantees
# mempalace==3.3.5 regardless of what the floating ">=3.3" resolves to at build.
RUN pip install ".[oidc]" \
    && pip install "mempalace==3.3.5"

# Run as a non-root user; the palace lives on a mounted volume at /data/palace.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data/palace \
    && chown -R appuser:appuser /data /app
USER appuser

# Bind to all interfaces INSIDE the container; compose publishes only to
# 127.0.0.1 on the host (pilot mode has no auth — never internet-reachable).
#
# ENFORCE / AUTH_MODE here are SAFE DEFAULTS (value-first pilot), not a lock-in.
# Override them via compose `environment:` or `docker run -e` to select enforced
# mode and static-token / OIDC auth — see deploy/DOCKER.md "Modes & auth".
ENV MEMPALACE_TEAMS_HOST=0.0.0.0 \
    MEMPALACE_TEAMS_PORT=8770 \
    MEMPALACE_TEAMS_PALACE_PATH=/data/palace \
    MEMPALACE_TEAMS_ENFORCE=false \
    MEMPALACE_TEAMS_AUTH_MODE=open

EXPOSE 8770

CMD ["python", "-m", "mempalace_teams", "--config", "/app/config.pilot.yaml"]
