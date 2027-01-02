"""MongoDB data access for `file_metadata` and `code_chunks` including hybrid search."""

import math
import re
from collections.abc import Callable
from itertools import zip_longest
from typing import Any
from weakref import WeakKeyDictionary

from pymongo import ASCENDING
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import OperationFailure

from app.schemas.chat import RetrievalFilters

# Remember Atlas Search availability per database handle so local mongod skips failed stages
_ATLAS_VECTOR_UNAVAILABLE: WeakKeyDictionary[Any, bool] = WeakKeyDictionary()
_ATLAS_TEXT_UNAVAILABLE: WeakKeyDictionary[Any, bool] = WeakKeyDictionary()


def _is_unsupported_search_stage(exc: OperationFailure) -> bool:
    """Return True when MongoDB rejects `$vectorSearch`/`$search` as unsupported."""
    if exc.code in {40324, 31082, 59, 6047401}:
        return True
    msg = str(exc).lower()
    return (
        "unrecognized pipeline stage" in msg
        or "atlas" in msg
        or "$vectorsearch" in msg
        or "$search" in msg
    )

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
        "do",
        "can",
        "you",
        "we",
        "my",
        "me",
        "its",
        "there",
        "about",
        "used",
        "use",
        "like",
        "such",
        "happens",
        "who",
        "why",
        "was",
        "were",
        "has",
        "have",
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


def stem_token(token: str) -> str:
    """Strip common English endings so `signed` and `cookies` match `sign` and `cookie`."""
    for suffix in ("ing", "ed"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 4:
            return token[: -len(suffix)]
    if token.endswith("s") and not token.endswith("ss") and len(token) >= 5:
        return token[:-1]
    return token


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if not a or len(a) != len(b):
        return 0.0
    dot = math.sumprod(a, b)
    norm_a = math.sqrt(math.sumprod(a, a))
    norm_b = math.sqrt(math.sumprod(b, b))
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
        self._db = db
        self._files = db["file_metadata"]
        self._chunks = db["code_chunks"]

    def _can_use_weakref(self) -> bool:
        try:
            _ATLAS_VECTOR_UNAVAILABLE.get(self._db)
            return True
        except TypeError:
            return False

    async def replace_commit_index(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        file_docs: list[dict[str, Any]],
        chunk_docs: list[dict[str, Any]],
    ) -> None:
        """Replace commit index write-first so a partial failure never wipes existing data."""
        for file_doc in file_docs:
            await self._files.replace_one(
                {
                    "repoId": repo_id,
                    "commitSha": commit_sha,
                    "filePath": file_doc["filePath"],
                },
                file_doc,
                upsert=True,
            )

        if chunk_docs:
            await self._chunks.insert_many(chunk_docs)

        # Remove superseded files/chunks only after every new write has succeeded
        keep_paths = [str(d["filePath"]) for d in file_docs]
        file_prune: dict[str, Any] = {"repoId": repo_id, "commitSha": commit_sha}
        if keep_paths:
            file_prune["filePath"] = {"$nin": keep_paths}
        await self._files.delete_many(file_prune)

        keep_chunk_ids = [str(d["chunkId"]) for d in chunk_docs]
        chunk_prune: dict[str, Any] = {"repoId": repo_id, "commitSha": commit_sha}
        if keep_chunk_ids:
            chunk_prune["chunkId"] = {"$nin": keep_chunk_ids}
        await self._chunks.delete_many(chunk_prune)

    async def delete_other_commits(self, *, repo_id: str, commit_sha: str) -> None:
        """Drop index data of superseded commits, which nothing reads once `commit_sha` is live."""
        query = {"repoId": repo_id, "commitSha": {"$ne": commit_sha}}
        await self._files.delete_many(query)
        await self._chunks.delete_many(query)

    async def is_index_current(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        index_version: int,
        embedding_model: str | None,
    ) -> bool:
        """Return True when every chunk of a commit was built and embedded the current way."""
        base = {"repoId": repo_id, "commitSha": commit_sha}
        total = await self._chunks.count_documents(base)
        if total == 0:
            return False
        wanted: dict[str, Any] = {**base, "indexVersion": index_version}
        if embedding_model is not None:
            wanted["embeddingModel"] = embedding_model
        return await self._chunks.count_documents(wanted) == total

    async def get_file_metadata_map(
        self,
        repo_id: str,
        commit_sha: str,
        *,
        paths: set[str] | None = None,
        include_content: bool = True,
    ) -> dict[str, dict[str, Any]]:
        """Return `{filePath: doc}` for an indexed commit, optionally only for `paths`."""
        query: dict[str, Any] = {"repoId": repo_id, "commitSha": commit_sha}
        if paths is not None:
            if not paths:
                return {}
            query["filePath"] = {"$in": sorted(paths)}
        cursor = self._files.find(query, None if include_content else {"content": 0})
        result: dict[str, dict[str, Any]] = {}
        async for doc in cursor:
            result[str(doc["filePath"])] = doc
        return result

    async def get_chunks_by_commit(
        self,
        repo_id: str,
        commit_sha: str,
        *,
        include_embeddings: bool = True,
    ) -> list[dict[str, Any]]:
        """Return all chunks for a `(repoId, commitSha)`."""
        cursor = self._chunks.find(
            {"repoId": repo_id, "commitSha": commit_sha},
            None if include_embeddings else {"embedding": 0},
        )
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
            {"repoId": repo_id, "commitSha": commit_sha, "filePath": file_path},
            {"embedding": 0},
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

        use_weakref = self._can_use_weakref()
        if hasattr(self._chunks, "aggregate") and not (
            use_weakref and _ATLAS_VECTOR_UNAVAILABLE.get(self._db)
        ):
            try:
                cursor = await self._chunks.aggregate(pipeline)
                atlas_results: list[tuple[dict[str, Any], float]] = []
                async for doc in cursor:
                    if _matches_filters(doc, filters):
                        atlas_results.append((doc, float(doc.get("score", 0.0))))
                # A missing search index yields no rows rather than an error, so fall through
                if atlas_results:
                    return atlas_results[:limit]
            except OperationFailure as exc:
                # Local standalone mongod does not support Atlas $vectorSearch
                if use_weakref and _is_unsupported_search_stage(exc):
                    _ATLAS_VECTOR_UNAVAILABLE[self._db] = True

        # Compatibility fallback for local MongoDB / tests with stored embeddings
        fallback_cursor = self._chunks.find(_build_base_query(repo_id, commit_sha, filters))
        scored: list[tuple[dict[str, Any], float]] = []
        async for doc in fallback_cursor:
            if not _matches_filters(doc, filters):
                continue
            emb = doc.get("embedding")
            if isinstance(emb, list) and emb:
                sim = cosine_similarity(query_vector, emb)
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

        use_weakref = self._can_use_weakref()
        if hasattr(self._chunks, "aggregate") and not (
            use_weakref and _ATLAS_TEXT_UNAVAILABLE.get(self._db)
        ):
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
                if atlas_results:
                    return atlas_results[:limit]
            except OperationFailure as exc:
                if use_weakref and _is_unsupported_search_stage(exc):
                    _ATLAS_TEXT_UNAVAILABLE[self._db] = True

        # Commit-scoped lexical scoring fallback for local MongoDB & tests
        fallback_cursor = self._chunks.find(
            _build_base_query(repo_id, commit_sha, filters),
            {"embedding": 0},
        )
        docs = [doc async for doc in fallback_cursor if _matches_filters(doc, filters)]
        return _rank_by_keywords(docs, tokens)[:limit]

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

        # Compile once: the scan visits every chunk of the commit
        reference_re = (
            re.compile(
                r"(?<!\w)(?:"
                + "|".join(re.escape(name) for name in sorted(target_symbols))
                + r")(?!\w)"
            )
            if target_symbols
            else None
        )
        by_relation: dict[str, list[dict[str, Any]]] = {
            "parent_class": [],
            "caller_or_reference": [],
            "related_test": [],
        }
        async for doc in cursor:
            chunk_id = str(doc.get("chunkId", ""))
            if chunk_id in exclude_chunk_ids:
                continue

            sym = str(doc.get("symbolName", ""))
            content = str(doc.get("content", ""))
            is_test = bool(doc.get("isTest", False))

            if sym in target_parents:
                by_relation["parent_class"].append(doc)
            elif reference_re is not None and reference_re.search(content):
                by_relation["related_test" if is_test else "caller_or_reference"].append(doc)

        # Take one of each kind in turn so a common name cannot crowd out the parent or the tests
        related: list[tuple[dict[str, Any], str]] = []
        for group in zip_longest(*by_relation.values()):
            for relation, match in zip(by_relation, group, strict=True):
                if match is not None:
                    related.append((match, relation))
        return related[:limit]


def _token_matcher(token: str) -> Callable[[str, str], int]:
    """Return a counter for `token` taking the original text and its lowercase form."""
    stem = stem_token(token)
    if len(stem) >= 4:
        return lambda _text, lowered: lowered.count(stem)
    # Short tokens such as `ip` or `db` must be whole words, or they match inside `description`
    pattern = re.compile(
        rf"(?<![A-Za-z])(?:{re.escape(stem)}|{re.escape(stem.upper())}|"
        rf"{re.escape(stem.capitalize())})(?![a-z])"
        rf"|(?<=[a-z]){re.escape(stem.capitalize())}(?![a-z])"
    )
    return lambda text, _lowered: len(pattern.findall(text))


def _rank_by_keywords(
    docs: list[dict[str, Any]],
    tokens: list[str],
) -> list[tuple[dict[str, Any], float]]:
    """Rank chunks BM25-style: rare query words count more, long chunks do not win by length."""
    if not docs:
        return []
    unique_tokens = list({stem_token(t): t for t in reversed(tokens)}.values())
    matchers = [_token_matcher(token) for token in unique_tokens]
    lengths = [max(1, len(str(doc.get("content", "")))) for doc in docs]
    average_length = sum(lengths) / len(lengths)

    frequencies: list[list[float]] = []
    document_counts = [0] * len(matchers)
    for doc in docs:
        content = str(doc.get("content", ""))
        fields = (
            (str(doc.get("symbolName", "")).split("#part", 1)[0], 4.0),
            (str(doc.get("parentSymbol") or ""), 1.5),
            (str(doc.get("filePath", "")), 2.0),
            (content, 1.0),
        )
        lowered = [(text, text.lower(), weight) for text, weight in fields]
        row = [
            sum(weight * min(count(text, low), 10) for text, low, weight in lowered)
            for count in matchers
        ]
        frequencies.append(row)
        for index, value in enumerate(row):
            if value > 0:
                document_counts[index] += 1

    rarity = [
        math.log(1.0 + (len(docs) - count + 0.5) / (count + 0.5)) for count in document_counts
    ]
    wants_tests = any(stem_token(token) == "test" for token in tokens)

    scored: list[tuple[dict[str, Any], float]] = []
    for doc, row, length in zip(docs, frequencies, lengths, strict=True):
        saturation = 1.2 * (0.6 + 0.4 * length / average_length)
        score = sum(
            weight * value * 2.2 / (value + saturation)
            for weight, value in zip(rarity, row, strict=True)
        )
        if score <= 0.0:
            continue
        coverage = sum(1 for value in row if value > 0) / len(row)
        score *= 0.5 + 0.5 * coverage
        if doc.get("isTest") and not wants_tests:
            score *= 0.6
        scored.append((doc, score))

    scored.sort(key=lambda item: item[1], reverse=True)
    return scored
