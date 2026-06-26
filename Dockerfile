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
# 127.0.0.1 on the host.
#
# DEFAULT AUTH = static: real per-user identities from a bearer-token table, so
# every write is attributed to a verified user (this future-proofs the data for
# the day enforcement is switched on). The token table is a SECRET and is NOT
# baked into the image — mount it at STATIC_TOKENS_FILE. With no table the server
# fails closed (refuses to start): generate one with deploy/gen_static_tokens.py.
#
# ENFORCE stays false (value-first pilot: shared reads, dashboard on). Override
# any of these via compose / `docker run -e` to select open/oidc auth or turn
# enforcement on — see deploy/DOCKER.md "Modes & auth".
ENV MEMPALACE_TEAMS_HOST=0.0.0.0 \
    MEMPALACE_TEAMS_PORT=8770 \
    MEMPALACE_TEAMS_PALACE_PATH=/data/palace \
    MEMPALACE_TEAMS_ENFORCE=false \
    MEMPALACE_TEAMS_AUTH_MODE=static \
    MEMPALACE_TEAMS_STATIC_TOKENS_FILE=/secrets/static_tokens.json

EXPOSE 8770

CMD ["python", "-m", "mempalace_teams", "--config", "/app/config.pilot.yaml"]
