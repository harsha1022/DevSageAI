"""MongoDB data access for `file_metadata` and `code_chunks` including hybrid search."""

import math
import re
from typing import Any

from pymongo import ASCENDING
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import OperationFailure

from app.schemas.chat import RetrievalFilters

_TOKEN_SPLIT_RE = re.compile(r"[A-Za-z0-9_]+")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")

_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "that",
        "this",
        "with",
        "from",
        "where",
        "what",
        "when",
        "which",
        "how",
        "does",
        "are",
        "is",
        "in",
        "of",
        "to",
        "on",
        "it",
        "be",
        "as",
        "by",
        "an",
        "or",
        "all",
        "explain",
        "find",
        "show",
    }
)


def tokenize_code_query(text: str) -> list[str]:
    """Extract normalized identifier tokens (splitting snake_case and camelCase)."""
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in _TOKEN_SPLIT_RE.findall(text):
        parts = [raw, *raw.split("_"), *_CAMEL_RE.split(raw)]
        for part in parts:
            lowered = part.lower()
            if len(lowered) >= 2 and lowered not in _STOPWORDS and lowered not in seen:
                seen.add(lowered)
                tokens.append(lowered)
    return tokens


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _matches_filters(doc: dict[str, Any], filters: RetrievalFilters) -> bool:
    if filters.language and doc.get("language") != filters.language:
        return False
    if filters.symbol_type and doc.get("symbolType") != filters.symbol_type:
        return False
    if filters.file_path_prefix and not str(doc.get("filePath", "")).startswith(
        filters.file_path_prefix
    ):
        return False
    return not (not filters.include_tests and bool(doc.get("isTest", False)))


def _build_base_query(
    repo_id: str,
    commit_sha: str,
    filters: RetrievalFilters,
) -> dict[str, Any]:
    query: dict[str, Any] = {"repoId": repo_id, "commitSha": commit_sha}
    if filters.language:
        query["language"] = filters.language
    if filters.symbol_type:
        query["symbolType"] = filters.symbol_type
    if not filters.include_tests:
        query["isTest"] = False
    return query


class ChunkRepository:
    """Commit-scoped storage and retrieval for parsed files and AST code chunks."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._files = db["file_metadata"]
        self._chunks = db["code_chunks"]

    async def replace_commit_index(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        file_docs: list[dict[str, Any]],
        chunk_docs: list[dict[str, Any]],
    ) -> None:
        """Replace file metadata and code chunks for a specific `(repoId, commitSha)`."""
        await self._files.delete_many({"repoId": repo_id, "commitSha": commit_sha})
        await self._chunks.delete_many({"repoId": repo_id, "commitSha": commit_sha})

        if file_docs:
            await self._files.insert_many(file_docs)
        if chunk_docs:
            await self._chunks.insert_many(chunk_docs)

    async def get_file_metadata_map(
        self,
        repo_id: str,
        commit_sha: str,
    ) -> dict[str, dict[str, Any]]:
        """Return `{filePath: doc}` for an existing indexed commit."""
        cursor = self._files.find({"repoId": repo_id, "commitSha": commit_sha})
        result: dict[str, dict[str, Any]] = {}
        async for doc in cursor:
            result[str(doc["filePath"])] = doc
        return result

    async def get_chunks_by_commit(
        self,
        repo_id: str,
        commit_sha: str,
    ) -> list[dict[str, Any]]:
        """Return all chunks for a `(repoId, commitSha)`."""
        cursor = self._chunks.find({"repoId": repo_id, "commitSha": commit_sha})
        return [doc async for doc in cursor]

    async def list_files(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        language: str | None = None,
    ) -> list[dict[str, Any]]:
        """List indexed files for Explorer rendering (omitting heavy full content)."""
        query: dict[str, Any] = {"repoId": repo_id, "commitSha": commit_sha}
        if language:
            query["language"] = language
        cursor = self._files.find(query, {"content": 0}).sort("filePath", ASCENDING)
        return [doc async for doc in cursor]

    async def get_file(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        file_path: str,
    ) -> dict[str, Any] | None:
        """Fetch a single indexed file metadata document including stored source content."""
        return await self._files.find_one(
            {"repoId": repo_id, "commitSha": commit_sha, "filePath": file_path}
        )

    async def get_chunks_for_file(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        file_path: str,
    ) -> list[dict[str, Any]]:
        """Fetch ordered code chunks for a specific file and commit."""
        cursor = self._chunks.find(
            {"repoId": repo_id, "commitSha": commit_sha, "filePath": file_path}
        ).sort("startLine", ASCENDING)
        return [doc async for doc in cursor]

    async def vector_search_chunks(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        query_vector: list[float],
        filters: RetrievalFilters,
        limit: int = 12,
        index_name: str = "code_chunks_vector_index",
    ) -> list[tuple[dict[str, Any], float]]:
        """Run MongoDB Atlas `$vectorSearch` with local cosine fallback when Atlas is absent."""
        if not query_vector:
            return []

        atlas_filter = _build_base_query(repo_id, commit_sha, filters)
        pipeline: list[dict[str, Any]] = [
            {
                "$vectorSearch": {
                    "index": index_name,
                    "path": "embedding",
                    "queryVector": query_vector,
                    "numCandidates": max(limit * 8, 50),
                    "limit": limit * 2 if filters.file_path_prefix else limit,
                    "filter": atlas_filter,
                }
            },
            {
                "$project": {
                    "_id": 0,
                    "embedding": 0,
                    "score": {"$meta": "vectorSearchScore"},
                }
            },
        ]

        if hasattr(self._chunks, "aggregate"):
            try:
                cursor = await self._chunks.aggregate(pipeline)
                atlas_results: list[tuple[dict[str, Any], float]] = []
                async for doc in cursor:
                    if _matches_filters(doc, filters):
                        atlas_results.append((doc, float(doc.get("score", 0.0))))
                return atlas_results[:limit]
            except OperationFailure:
                # Local standalone mongod does not support Atlas $vectorSearch
                pass

        # Compatibility fallback for local MongoDB / tests with stored embeddings
        fallback_cursor = self._chunks.find(_build_base_query(repo_id, commit_sha, filters))
        scored: list[tuple[dict[str, Any], float]] = []
        async for doc in fallback_cursor:
            if not _matches_filters(doc, filters):
                continue
            emb = doc.get("embedding")
            if isinstance(emb, list) and emb:
                sim = cosine_similarity(query_vector, [float(v) for v in emb])
                if sim > 0.0:
                    cleaned = dict(doc)
                    cleaned.pop("embedding", None)
                    scored.append((cleaned, sim))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:limit]

    async def keyword_search_chunks(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        query_text: str,
        filters: RetrievalFilters,
        limit: int = 12,
        index_name: str = "code_chunks_text_index",
    ) -> list[tuple[dict[str, Any], float]]:
        """Run MongoDB Atlas `$search` with local tokenized keyword fallback."""
        tokens = tokenize_code_query(query_text)
        if not tokens:
            return []

        if hasattr(self._chunks, "aggregate"):
            filter_clauses: list[dict[str, Any]] = [
                {"equals": {"path": "repoId", "value": repo_id}},
                {"equals": {"path": "commitSha", "value": commit_sha}},
            ]
            if filters.language:
                filter_clauses.append({"equals": {"path": "language", "value": filters.language}})
            if filters.symbol_type:
                filter_clauses.append(
                    {"equals": {"path": "symbolType", "value": filters.symbol_type}}
                )
            if not filters.include_tests:
                filter_clauses.append({"equals": {"path": "isTest", "value": False}})

            pipeline: list[dict[str, Any]] = [
                {
                    "$search": {
                        "index": index_name,
                        "compound": {
                            "filter": filter_clauses,
                            "must": [
                                {
                                    "text": {
                                        "query": query_text,
                                        "path": ["symbolName", "filePath", "content"],
                                    }
                                }
                            ],
                        },
                    }
                },
                {"$limit": limit * 2 if filters.file_path_prefix else limit},
                {"$project": {"_id": 0, "embedding": 0, "score": {"$meta": "searchScore"}}},
            ]
            try:
                cursor = await self._chunks.aggregate(pipeline)
                atlas_results: list[tuple[dict[str, Any], float]] = []
                async for doc in cursor:
                    if _matches_filters(doc, filters):
                        atlas_results.append((doc, float(doc.get("score", 0.0))))
                return atlas_results[:limit]
            except OperationFailure:
                pass

        # Commit-scoped lexical scoring fallback for local MongoDB & tests
        fallback_cursor = self._chunks.find(
            _build_base_query(repo_id, commit_sha, filters),
            {"embedding": 0},
        )
        scored: list[tuple[dict[str, Any], float]] = []
        async for doc in fallback_cursor:
            if not _matches_filters(doc, filters):
                continue
            score = _score_keyword_match(doc, tokens)
            if score > 0.0:
                scored.append((doc, score))

        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:limit]

    async def list_fallback_chunks(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        filters: RetrievalFilters,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Return representative chunks matching filters when search finds none."""
        cursor = self._chunks.find(
            _build_base_query(repo_id, commit_sha, filters),
            {"embedding": 0},
        )
        docs: list[dict[str, Any]] = []
        async for doc in cursor:
            if _matches_filters(doc, filters):
                docs.append(doc)

        def sort_key(doc: dict[str, Any]) -> tuple[int, int, str]:
            is_test = 1 if bool(doc.get("isTest", False)) else 0
            path = str(doc.get("filePath", "")).lower()
            priority = 2
            if path.endswith(".json") or path.startswith("readme"):
                priority = 0
            elif str(doc.get("symbolType", "")) in {"function", "method", "class"}:
                priority = 1
            return (is_test, priority, path)

        docs.sort(key=sort_key)
        return docs[:limit]

    async def find_related_chunks(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        symbol_names: list[str],
        parent_symbols: list[str],
        exclude_chunk_ids: set[str],
        limit: int = 4,
    ) -> list[tuple[dict[str, Any], str]]:
        """Retrieve parent classes, callers, and related test chunks for retrieved symbols."""
        if not symbol_names and not parent_symbols:
            return []

        target_symbols = {s for s in symbol_names if s and len(s) >= 2}
        target_parents = {p for p in parent_symbols if p and len(p) >= 2}
        cursor = self._chunks.find(
            {"repoId": repo_id, "commitSha": commit_sha},
            {"embedding": 0},
        )

        related: list[tuple[dict[str, Any], str]] = []
        async for doc in cursor:
            chunk_id = str(doc.get("chunkId", ""))
            if chunk_id in exclude_chunk_ids:
                continue

            sym = str(doc.get("symbolName", ""))
            content = str(doc.get("content", ""))
            is_test = bool(doc.get("isTest", False))

            if sym in target_parents:
                related.append((doc, "parent_class"))
            elif is_test and any(name in content or name in sym for name in target_symbols):
                related.append((doc, "related_test"))
            elif not is_test and any(
                re.search(rf"\b{re.escape(name)}\b", content) for name in target_symbols
            ):
                related.append((doc, "caller_or_reference"))

            if len(related) >= limit:
                break

        return related


def _score_keyword_match(doc: dict[str, Any], tokens: list[str]) -> float:
    symbol_lower = str(doc.get("symbolName", "")).lower()
    parent_lower = str(doc.get("parentSymbol") or "").lower()
    path_lower = str(doc.get("filePath", "")).lower()
    content_lower = str(doc.get("content", "")).lower()
    imports_lower = " ".join(str(i).lower() for i in doc.get("imports", []))

    score = 0.0
    matched_tokens = 0
    for token in tokens:
        token_score = 0.0
        if token == symbol_lower:
            token_score += 5.0
        elif token in symbol_lower:
            token_score += 3.0
        if token in parent_lower:
            token_score += 2.0
        if token in path_lower:
            token_score += 2.0
        if token in imports_lower:
            token_score += 1.0
        if token in content_lower:
            token_score += 1.0 + min(2.0, content_lower.count(token) * 0.25)

        if token_score > 0.0:
            matched_tokens += 1
            score += token_score

    if matched_tokens == 0:
        return 0.0
    coverage_bonus = matched_tokens / len(tokens)
    return score + coverage_bonus
