"""Hybrid retrieval (Vector + Keyword + RRF + Reranking + Related Context Expansion)."""

import asyncio
from dataclasses import dataclass
from typing import Any, Literal

from app.core.config import Settings
from app.core.exceptions import ExternalServiceError
from app.core.logging import get_logger
from app.embeddings.provider import EmbeddingProvider
from app.repositories.chunk_repository import ChunkRepository, stem_token, tokenize_code_query
from app.schemas.chat import RetrievalFilters, RetrievedChunk

logger = get_logger(__name__)

_RRF_K = 60.0


@dataclass
class _MergedCandidate:
    doc: dict[str, Any]
    rrf_score: float
    from_vector: bool = False
    from_keyword: bool = False


class HybridRetriever:
    """Combines vector search, keyword search, metadata filtering, reranking, and expansion."""

    def __init__(
        self,
        *,
        chunk_repo: ChunkRepository,
        embedding_provider: EmbeddingProvider,
        settings: Settings,
    ) -> None:
        self._chunk_repo = chunk_repo
        self._embedder = embedding_provider
        self._settings = settings

    async def retrieve(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        query: str,
        filters: RetrievalFilters | None = None,
        top_k: int | None = None,
    ) -> list[RetrievedChunk]:
        """Retrieve ranked, context-expanded repository code chunks for a query."""
        active_filters = filters or RetrievalFilters()
        k = top_k or self._settings.retrieval_top_k
        candidate_limit = max(k * 2, 12)

        # Both searches are independent, so the embedding API call does not delay keyword search
        vector_hits, keyword_hits = await asyncio.gather(
            self._vector_hits(
                repo_id=repo_id,
                commit_sha=commit_sha,
                query=query,
                filters=active_filters,
                limit=candidate_limit,
            ),
            self._chunk_repo.keyword_search_chunks(
                repo_id=repo_id,
                commit_sha=commit_sha,
                query_text=query,
                filters=active_filters,
                limit=candidate_limit,
                index_name=self._settings.mongodb_text_index_name,
            ),
        )

        merged: dict[str, _MergedCandidate] = {}

        for rank, (doc, _vec_score) in enumerate(vector_hits, start=1):
            chunk_id = str(doc["chunkId"])
            entry = merged.get(chunk_id)
            rrf = 1.0 / (_RRF_K + rank)
            if entry is None:
                merged[chunk_id] = _MergedCandidate(doc=doc, rrf_score=rrf, from_vector=True)
            else:
                entry.rrf_score += rrf
                entry.from_vector = True

        for rank, (doc, _kw_score) in enumerate(keyword_hits, start=1):
            chunk_id = str(doc["chunkId"])
            entry = merged.get(chunk_id)
            rrf = 1.0 / (_RRF_K + rank)
            if entry is None:
                merged[chunk_id] = _MergedCandidate(doc=doc, rrf_score=rrf, from_keyword=True)
            else:
                entry.rrf_score += rrf
                entry.from_keyword = True

        candidates = list(merged.values())
        if not candidates:
            fallback_docs = await self._chunk_repo.list_fallback_chunks(
                repo_id=repo_id,
                commit_sha=commit_sha,
                filters=active_filters,
                limit=k,
            )
            return [
                _to_retrieved_chunk(doc, score=0.0, source="keyword")
                for doc in fallback_docs
            ]
        if self._settings.reranker_enabled and candidates:
            candidates = _rerank_candidates(query, candidates)
        else:
            candidates.sort(key=lambda item: item.rrf_score, reverse=True)

        primary_chunks: list[RetrievedChunk] = []
        seen_ids: set[str] = set()
        symbol_names: list[str] = []
        parent_symbols: list[str] = []

        for item in candidates:
            if len(primary_chunks) >= k:
                break
            chunk_id = str(item.doc["chunkId"])
            seen_ids.add(chunk_id)
            if _is_already_covered(item.doc, primary_chunks):
                continue
            source: Literal["vector", "keyword", "hybrid"] = (
                "hybrid"
                if (item.from_vector and item.from_keyword)
                else "vector"
                if item.from_vector
                else "keyword"
            )
            sym = str(item.doc.get("symbolName", ""))
            parent = item.doc.get("parentSymbol")
            if sym and item.doc.get("symbolType") != "module":
                symbol_names.append(sym.split("#part", 1)[0])
            if isinstance(parent, str) and parent:
                parent_symbols.append(parent)
            primary_chunks.append(
                _to_retrieved_chunk(
                    item.doc,
                    score=round(item.rrf_score, 6),
                    source=source,
                )
            )

        # Expand with parent classes, callers, and associated tests when budget allows
        if primary_chunks:
            related_pairs = await self._chunk_repo.find_related_chunks(
                repo_id=repo_id,
                commit_sha=commit_sha,
                symbol_names=symbol_names[:5],
                parent_symbols=parent_symbols[:3],
                exclude_chunk_ids=seen_ids,
                limit=min(3, max(1, k // 2)),
            )
            for rel_doc, relation in related_pairs:
                primary_chunks.append(
                    _to_retrieved_chunk(
                        rel_doc,
                        score=0.0,
                        source="expanded",
                        relation=relation,
                    )
                )

        return primary_chunks

    async def _vector_hits(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        query: str,
        filters: RetrievalFilters,
        limit: int,
    ) -> list[tuple[dict[str, Any], float]]:
        """Run vector search, or return nothing when embeddings are unavailable."""
        if not self._embedder.is_configured:
            logger.info("Embedding provider unconfigured; running keyword-only retrieval")
            return []
        try:
            query_vector = await self._embedder.embed_query(query)
        except ExternalServiceError as exc:
            logger.warning(
                "Embedding query unavailable (%s); falling back to keyword search",
                exc.message,
            )
            return []
        return await self._chunk_repo.vector_search_chunks(
            repo_id=repo_id,
            commit_sha=commit_sha,
            query_vector=query_vector,
            filters=filters,
            limit=limit,
            index_name=self._settings.mongodb_vector_index_name,
        )


def _is_already_covered(doc: dict[str, Any], chosen: list[RetrievedChunk]) -> bool:
    """Return True if a higher-ranked chunk of the same file already includes these lines."""
    start, end = int(doc["startLine"]), int(doc["endLine"])
    return any(
        chunk.file_path == doc["filePath"] and chunk.start_line <= start and end <= chunk.end_line
        for chunk in chosen
    )


def _rerank_candidates(query: str, candidates: list[_MergedCandidate]) -> list[_MergedCandidate]:
    """Rerank merged RRF candidates using identifier overlap and structural signals."""
    raw_tokens = tokenize_code_query(query)
    tokens = list(dict.fromkeys(stem_token(tok) for tok in raw_tokens))
    if not tokens:
        candidates.sort(key=lambda item: item.rrf_score, reverse=True)
        return candidates

    def final_score(item: _MergedCandidate) -> float:
        doc = item.doc
        sym = str(doc.get("symbolName", "")).lower()
        path = str(doc.get("filePath", "")).lower()
        content = str(doc.get("content", "")).lower()
        is_test = bool(doc.get("isTest", False))

        overlap = sum(
            1.0
            for tok in tokens
            if tok in sym or tok in path or tok in content
        ) / len(tokens)
        # `res.send` is indexed under its full name, so compare the last part as well
        exact_symbol_bonus = 0.02 if {sym, sym.rsplit(".", 1)[-1]} & set(raw_tokens) else 0.0
        hybrid_bonus = 0.01 if (item.from_vector and item.from_keyword) else 0.0
        # Mildly prioritize implementation over tests unless query explicitly asks about tests
        test_penalty = -0.005 if (is_test and "test" not in tokens) else 0.0

        return item.rrf_score + (overlap * 0.03) + exact_symbol_bonus + hybrid_bonus + test_penalty

    candidates.sort(key=final_score, reverse=True)
    return candidates


def _to_retrieved_chunk(
    doc: dict[str, Any],
    *,
    score: float,
    source: Literal["vector", "keyword", "hybrid", "expanded"],
    relation: str | None = None,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=str(doc["chunkId"]),
        file_path=str(doc["filePath"]),
        language=str(doc["language"]),
        symbol_name=str(doc["symbolName"]),
        symbol_type=str(doc["symbolType"]),
        parent_symbol=doc.get("parentSymbol"),
        start_line=int(doc["startLine"]),
        end_line=int(doc["endLine"]),
        content=str(doc["content"]),
        imports=list(doc.get("imports", [])),
        is_test=bool(doc.get("isTest", False)),
        score=score,
        source=source,
        relation=relation,
    )
