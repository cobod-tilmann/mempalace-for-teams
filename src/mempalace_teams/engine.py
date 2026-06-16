"""Engine adapter over the vendored MemPalace core.

The team edition does *not* fork MemPalace. It depends on the published package
and uses its library primitives — the ChromaDB backend and the shared input
sanitizers. This adapter is the only module that imports ``mempalace``; the rest
of the package talks to :class:`PalaceEngine`.

Crucial separation of concerns: **the engine knows nothing about ACLs.** Every
method takes an already-scoped ``where`` clause and already-stamped ``metadata``
(built by :mod:`mempalace_teams.tenancy.scoping`) and simply executes it against
the store. Isolation lives in the tenancy layer; the engine just runs queries.
That keeps the security-critical logic in one pure, testable place.

The heavy imports are deferred to first use so that the auth and tenancy modules
(and their tests) load with no vector stack present.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any


class EngineUnavailable(RuntimeError):
    """Raised when the MemPalace core / ChromaDB stack is not installed."""


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PalaceEngine:
    """Thin, ACL-agnostic wrapper around a MemPalace ChromaDB collection."""

    def __init__(self, palace_path: str, collection_name: str = "mempalace_drawers"):
        self.palace_path = palace_path
        self.collection_name = collection_name
        self._collection = None  # lazily created

    # ── lifecycle ───────────────────────────────────────────────────────────
    def _get_collection(self):
        if self._collection is not None:
            return self._collection
        try:
            from mempalace.backends.chroma import ChromaBackend, ChromaCollection
        except ImportError as exc:  # pragma: no cover - depends on env
            raise EngineUnavailable(
                "mempalace (with chromadb) must be installed to use PalaceEngine. "
                "Install it with: pip install mempalace"
            ) from exc
        client = ChromaBackend.make_client(self.palace_path)
        self._collection = ChromaCollection(
            client.get_or_create_collection(
                self.collection_name, metadata={"hnsw:space": "cosine"}
            )
        )
        return self._collection

    # ── writes ──────────────────────────────────────────────────────────────
    def add_drawer(self, *, content: str, metadata: dict) -> dict:
        """Upsert a drawer. ``metadata`` must already carry owner/tenant/etc.

        The drawer id is derived from tenant + owner + wing + room + content so
        that (a) two tenants/users with identical content never collide and
        (b) re-filing the same content is idempotent.
        """
        col = self._get_collection()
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

        existing = col.get(ids=[drawer_id])
        if existing and existing.get("ids"):
            return {"success": True, "reason": "already_exists", "drawer_id": drawer_id}

        meta = dict(metadata)
        meta.setdefault("filed_at", _utcnow_iso())
        col.upsert(ids=[drawer_id], documents=[content], metadatas=[meta])
        return {"success": True, "drawer_id": drawer_id}

    def delete_drawer(self, *, drawer_id: str, where: dict) -> dict:
        """Delete a drawer only if it also matches ``where`` (the ACL guard)."""
        col = self._get_collection()
        # Confirm the drawer exists *and* is visible to the caller before delete.
        guard = col.get(ids=[drawer_id], where=where)
        if not guard.get("ids"):
            return {"success": False, "error": "drawer not found or not permitted"}
        col.delete(ids=[drawer_id], where=where)
        return {"success": True, "drawer_id": drawer_id}

    # ── reads ─────────────────────────────────────────────────────────────--
    def search(self, *, query_text: str, where: dict, n_results: int = 5) -> list[dict]:
        """Vector search restricted to ``where`` (the caller's ACL scope)."""
        col = self._get_collection()
        res = col.query(
            query_texts=[query_text],
            n_results=n_results,
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        out: list[dict] = []
        ids = (res.get("ids") or [[]])[0]
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        for i, did in enumerate(ids):
            meta = metas[i] or {}
            dist = dists[i] if i < len(dists) else None
            out.append(
                {
                    "drawer_id": did,
                    "content": docs[i] if i < len(docs) else "",
                    "wing": meta.get("wing", ""),
                    "room": meta.get("room", ""),
                    "scope": meta.get("scope", ""),
                    "owner": meta.get("owner", ""),
                    "distance": dist,
                    "similarity": round(1 - dist, 4) if isinstance(dist, (int, float)) else None,
                }
            )
        return out

    def hybrid_search(
        self, *, query_text: str, wing: str = None, room: str = None, n_results: int = 5
    ) -> list[dict]:
        """Hybrid (BM25 + vector) search via the core searcher — no ACL filter.

        Used in pilot mode, where there is no enforcement: the shared pool is
        searched with the core's full ranking. (When enforcement is on, reads go
        through :meth:`search` with an ACL ``where`` instead.)
        """
        try:
            from mempalace.searcher import search_memories
        except ImportError as exc:  # pragma: no cover - depends on env
            raise EngineUnavailable(
                "mempalace must be installed for hybrid search. pip install mempalace"
            ) from exc
        res = search_memories(
            query_text, self.palace_path, wing=wing, room=room, n_results=n_results
        )
        out = []
        for r in res.get("results", []):
            out.append(
                {
                    "content": r.get("text", ""),
                    "wing": r.get("wing", ""),
                    "room": r.get("room", ""),
                    "scope": r.get("scope", ""),
                    "similarity": r.get("similarity"),
                    "distance": r.get("distance"),
                    "matched_via": r.get("matched_via", ""),
                }
            )
        return out

    def get_drawer(self, *, drawer_id: str, where: dict) -> dict | None:
        """Fetch one drawer by id, but only if it matches the ACL ``where``."""
        col = self._get_collection()
        res = col.get(
            ids=[drawer_id], where=where, include=["documents", "metadatas"]
        )
        if not res.get("ids"):
            return None
        meta = (res.get("metadatas") or [{}])[0] or {}
        doc = (res.get("documents") or [""])[0]
        return {
            "drawer_id": drawer_id,
            "content": doc,
            "wing": meta.get("wing", ""),
            "room": meta.get("room", ""),
            "scope": meta.get("scope", ""),
            "owner": meta.get("owner", ""),
            "metadata": meta,
        }

    def iter_metadata(self, *, where: dict, page: int = 1000) -> list[dict]:
        """Return all metadata visible under ``where`` (paginated internally)."""
        col = self._get_collection()
        out: list[dict] = []
        offset = 0
        while True:
            batch = col.get(
                where=where, include=["metadatas"], limit=page, offset=offset
            )
            metas = batch.get("metadatas") or []
            if not metas:
                break
            out.extend(m or {} for m in metas)
            offset += len(metas)
            if len(metas) < page:
                break
        return out

    def get_where(self, *, where: dict, limit: int = 100) -> list[dict]:
        """Return drawers (id + content + metadata) matching ``where``.

        Used by metadata-shaped reads (knowledge-graph triples, diary entries)
        that filter on fields rather than doing a vector query.
        """
        col = self._get_collection()
        res = col.get(where=where, include=["documents", "metadatas"], limit=limit)
        ids = res.get("ids") or []
        docs = res.get("documents") or []
        metas = res.get("metadatas") or []
        out = []
        for i, did in enumerate(ids):
            out.append(
                {
                    "drawer_id": did,
                    "content": docs[i] if i < len(docs) else "",
                    "metadata": (metas[i] or {}) if i < len(metas) else {},
                }
            )
        return out

    def update_metadata(self, *, drawer_id: str, where: dict, patch: dict) -> bool:
        """Merge ``patch`` into a drawer's metadata, only if it matches ``where``.

        The ``where`` guard is the ACL gate (e.g. owner-only), so a caller can
        only update metadata on drawers they are permitted to.
        """
        col = self._get_collection()
        if not col.get(ids=[drawer_id], where=where).get("ids"):
            return False
        cur = col.get(ids=[drawer_id], include=["metadatas"])
        meta = (cur.get("metadatas") or [{}])[0] or {}
        meta.update(patch)
        col.update(ids=[drawer_id], metadatas=[meta])
        return True

    def taxonomy(self, *, where: dict) -> dict[str, Any]:
        """Aggregate wing/room counts over everything visible under ``where``."""
        wings: dict[str, int] = {}
        rooms: dict[str, int] = {}
        total = 0
        for meta in self.iter_metadata(where=where):
            total += 1
            w = meta.get("wing", "unknown")
            r = meta.get("room", "unknown")
            wings[w] = wings.get(w, 0) + 1
            rooms[r] = rooms.get(r, 0) + 1
        return {"total_drawers": total, "wings": wings, "rooms": rooms}
