"""Principal-tagged write audit log.

Every write (file/delete a drawer, write a diary entry, add/invalidate a fact) is
recorded with *who* did it — the verified principal — so a shared deployment has
a team audit trail. This is distinct from the upstream MemPalace write-ahead log,
which is identity-blind: here the point is attribution.

The log is append-only JSONL. If no path is configured it keeps an in-memory
mirror only (handy for tests and dev); in a real deployment point it at a file
(or a mounted volume) via ``audit_log_path``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone


class AuditLog:
    """Append-only, principal-tagged record of write operations."""

    def __init__(self, path: str | None = None):
        self.path = path
        self.records: list[dict] = []  # in-memory mirror

    def record(self, principal, operation: str, target: dict | None = None) -> dict:
        """Record one write. ``target`` describes what was written (ids/scope/…)."""
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "sub": principal.sub,
            "tenant": principal.tenant,
            "operation": operation,
            "target": target or {},
        }
        self.records.append(entry)
        if self.path:
            try:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, default=str) + "\n")
            except OSError:
                pass  # auditing must never break the write path
        return entry
