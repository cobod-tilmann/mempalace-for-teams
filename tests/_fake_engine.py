"""An in-memory stand-in for PalaceEngine for tests.

It faithfully evaluates the subset of ChromaDB ``where`` operators the tenancy
layer emits ($and / $or / equality) so the isolation tests exercise the *real*
scoping logic against a store — without needing ChromaDB or an embedding model.

If this evaluator and ChromaDB ever disagree on these operators, the acceptance
test is only as good as this fidelity, so it is kept deliberately small and
mirrors Chroma's documented metadata-filter semantics.
"""

from __future__ import annotations

import hashlib


def where_matches(where: dict | None, meta: dict) -> bool:
    """Evaluate a Chroma-style ``where`` clause against one metadata dict."""
    if not where:
        return True
    for key, value in where.items():
        if key == "$and":
            if not all(where_matches(sub, meta) for sub in value):
                return False
        elif key == "$or":
            if not any(where_matches(sub, meta) for sub in value):
                return False
        elif isinstance(value, dict) and set(value).issubset({"$eq", "$ne", "$in"}):
            # operator form, e.g. {"owner": {"$eq": "alice"}}
            if "$eq" in value and meta.get(key) != value["$eq"]:
                return False
            if "$ne" in value and meta.get(key) == value["$ne"]:
                return False
            if "$in" in value and meta.get(key) not in value["$in"]:
                return False
        else:
            # plain equality, e.g. {"tenant": "acme"}
            if meta.get(key) != value:
                return False
    return True


class FakeEngine:
    """Implements the PalaceEngine surface that the tool handlers call."""

    def __init__(self):
        self._docs: dict[str, tuple[str, dict]] = {}  # id -> (content, metadata)

    def add_drawer(self, *, content: str, metadata: dict) -> dict:
        key = "|".join(
            [
                metadata.get("tenant", ""),
                metadata.get("owner", ""),
                metadata.get("wing", ""),
                metadata.get("room", ""),
                content,
            ]
        )
        drawer_id = "drawer_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
        if drawer_id in self._docs:
            return {"success": True, "reason": "already_exists", "drawer_id": drawer_id}
        self._docs[drawer_id] = (content, dict(metadata))
        return {"success": True, "drawer_id": drawer_id}

    def delete_drawer(self, *, drawer_id: str, where: dict) -> dict:
        entry = self._docs.get(drawer_id)
        if not entry or not where_matches(where, entry[1]):
            return {"success": False, "error": "drawer not found or not permitted"}
        del self._docs[drawer_id]
        return {"success": True, "drawer_id": drawer_id}

    def search(self, *, query_text: str, where: dict, n_results: int = 5) -> list[dict]:
        out = []
        for did, (content, meta) in self._docs.items():
            if where_matches(where, meta):
                out.append(
                    {
                        "drawer_id": did,
                        "content": content,
                        "wing": meta.get("wing", ""),
                        "room": meta.get("room", ""),
                        "scope": meta.get("scope", ""),
                        "owner": meta.get("owner", ""),
                        "distance": 0.0,
                        "similarity": 1.0,
                    }
                )
        return out[:n_results]

    def hybrid_search(
        self, *, query_text: str, wing: str = None, room: str = None, n_results: int = 5
    ) -> list[dict]:
        # Pilot mode: whole shared pool, no ACL. (Relevance ranking is the real
        # core's job; the fake just proves nothing is filtered out.)
        out = []
        for did, (content, meta) in self._docs.items():
            if wing and meta.get("wing") != wing:
                continue
            if room and meta.get("room") != room:
                continue
            out.append(
                {
                    "drawer_id": did,
                    "content": content,
                    "wing": meta.get("wing", ""),
                    "room": meta.get("room", ""),
                    "scope": meta.get("scope", ""),
                    "owner": meta.get("owner", ""),
                    "similarity": 1.0,
                    "distance": 0.0,
                    "matched_via": "fake",
                }
            )
        return out[:n_results]

    def get_drawer(self, *, drawer_id: str, where: dict) -> dict | None:
        entry = self._docs.get(drawer_id)
        if not entry or not where_matches(where, entry[1]):
            return None
        content, meta = entry
        return {
            "drawer_id": drawer_id,
            "content": content,
            "wing": meta.get("wing", ""),
            "room": meta.get("room", ""),
            "scope": meta.get("scope", ""),
            "owner": meta.get("owner", ""),
            "metadata": meta,
        }

    def iter_metadata(self, *, where: dict, page: int = 1000) -> list[dict]:
        return [meta for (_c, meta) in self._docs.values() if where_matches(where, meta)]

    def get_where(self, *, where: dict, limit: int = 100) -> list[dict]:
        out = []
        for did, (content, meta) in self._docs.items():
            if where_matches(where, meta):
                out.append({"drawer_id": did, "content": content, "metadata": dict(meta)})
        return out[:limit]

    def update_metadata(self, *, drawer_id: str, where: dict, patch: dict) -> bool:
        entry = self._docs.get(drawer_id)
        if not entry or not where_matches(where, entry[1]):
            return False
        entry[1].update(patch)
        return True

    def taxonomy(self, *, where: dict) -> dict:
        wings, rooms, total = {}, {}, 0
        for meta in self.iter_metadata(where=where):
            total += 1
            w, r = meta.get("wing", "unknown"), meta.get("room", "unknown")
            wings[w] = wings.get(w, 0) + 1
            rooms[r] = rooms.get(r, 0) + 1
        return {"total_drawers": total, "wings": wings, "rooms": rooms}
