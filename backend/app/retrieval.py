"""Search: vector (pgvector), keyword (Postgres full-text), hybrid (Reciprocal Rank Fusion), then reranking."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from .config import get_settings
from .db import connect
from .providers import Usage, embed


@dataclass
class Hit:
    chunk_id: int
    document_id: int
    title: str
    page: int
    content: str
    source_url: str | None = None
    score: float = 0.0  # fusion or rerank score

    def as_dict(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "title": self.title,
            "page": self.page,
            "content": self.content,
            "source_url": self.source_url,
            "score": round(float(self.score), 4),
        }


_SELECT = "SELECT c.id, c.document_id, d.title, c.page, c.content, d.source_url"


def _to_hits(rows) -> list[Hit]:
    return [
        Hit(r["id"], r["document_id"], r["title"], r["page"], r["content"], r["source_url"], float(r["score"]))
        for r in rows
    ]


def vector_search(query: str, k: int) -> tuple[list[Hit], Usage]:
    [vec], usage = embed([query])
    with connect() as conn:
        rows = conn.execute(
            f"""{_SELECT}, 1 - (c.embedding <=> %s) AS score
                FROM chunks c JOIN documents d ON d.id = c.document_id
                ORDER BY c.embedding <=> %s LIMIT %s""",
            (np.array(vec), np.array(vec), k),
        ).fetchall()
    return _to_hits(rows), usage


def keyword_search(query: str, k: int) -> list[Hit]:
    # plainto_tsquery joins words with AND; we switch to OR so long questions still match, ranking does the rest.
    with connect() as conn:
        rows = conn.execute(
            f"""WITH q AS (
                    SELECT NULLIF(replace(plainto_tsquery('english', %s)::text, '&', '|'), '') AS t
                )
                {_SELECT}, ts_rank_cd(c.tsv, to_tsquery('english', q.t)) AS score
                FROM chunks c JOIN documents d ON d.id = c.document_id, q
                WHERE q.t IS NOT NULL AND c.tsv @@ to_tsquery('english', q.t)
                ORDER BY score DESC LIMIT %s""",
            (query, k),
        ).fetchall()
    return _to_hits(rows)


def rrf_fuse(result_lists: list[list[Hit]], k: int, rrf_k: int = 60) -> list[Hit]:
    """Reciprocal Rank Fusion: score = sum(1 / (rrf_k + rank)). Robust and needs no score tuning."""
    scores: dict[int, float] = {}
    by_id: dict[int, Hit] = {}
    for hits in result_lists:
        for rank, hit in enumerate(hits, start=1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (rrf_k + rank)
            by_id.setdefault(hit.chunk_id, hit)
    fused = sorted(by_id.values(), key=lambda h: scores[h.chunk_id], reverse=True)[:k]
    for h in fused:
        h.score = scores[h.chunk_id]
    return fused


def search(query: str, mode: str, k: int) -> tuple[list[Hit], Usage]:
    usage = Usage()
    if mode == "keyword":
        return keyword_search(query, k), usage
    if mode == "vector":
        return vector_search(query, k)
    vec_hits, usage = vector_search(query, k)
    kw_hits = keyword_search(query, k)
    return rrf_fuse([vec_hits, kw_hits], k), usage


@lru_cache
def _ranker():
    from flashrank import Ranker

    s = get_settings()
    return Ranker(model_name=s.flashrank_model, cache_dir=s.flashrank_cache)


def rerank(query: str, hits: list[Hit], top_k: int) -> list[Hit]:
    """Cross-encoder reranking with FlashRank (small CPU model, runs inside the container, no API cost)."""
    if not hits:
        return []
    from flashrank import RerankRequest

    passages = [{"id": h.chunk_id, "text": h.content} for h in hits]
    ranked = _ranker().rerank(RerankRequest(query=query, passages=passages))
    by_id = {h.chunk_id: h for h in hits}
    out = []
    for r in ranked[:top_k]:
        h = by_id[r["id"]]
        h.score = float(r["score"])
        out.append(h)
    return out


def warm_up() -> None:
    if get_settings().reranker == "flashrank":
        try:
            _ranker()
        except Exception:  # model download problems should not stop the API from starting
            pass
