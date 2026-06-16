"""Entry point: ``python -m mempalace_teams`` runs the team MCP server.

Config comes from env vars / a YAML file (see ``mempalace_teams.config``).
Command-line flags override the host/port/config-path for convenience.
"""

from __future__ import annotations

import argparse
import logging
import sys

logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
logger = logging.getLogger("mempalace_teams")


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description="MemPalace for Teams — MCP server")
    parser.add_argument("--config", help="Path to a YAML config file")
    parser.add_argument("--host", help="Bind host (overrides config)")
    parser.add_argument("--port", type=int, help="Bind port (overrides config)")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = _parse_args(argv)

    from .config import TeamsConfig
    from .server.app import create_app

    config = TeamsConfig.load(args.config)
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port

    try:
        config.validate()
    except ValueError as exc:
        logger.error("Configuration error: %s", exc)
        return 2

    import uvicorn

    logger.info(
        "MemPalace for Teams starting on http://%s:%s%s (auth=%s)",
        config.host,
        config.port,
        config.mcp_path,
        config.auth_mode,
    )
    uvicorn.run(create_app(config), host=config.host, port=config.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
