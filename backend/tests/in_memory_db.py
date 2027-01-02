"""Lightweight async in-memory MongoDB double for deterministic unit and API tests."""

from copy import deepcopy
from typing import Any

from pymongo.errors import DuplicateKeyError


def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    return all(_value_matches(doc.get(key), expected) for key, expected in query.items())


def _value_matches(value: Any, expected: Any) -> bool:
    if isinstance(expected, dict):
        if "$in" in expected:
            return value in expected["$in"]
        if "$nin" in expected:
            return value not in expected["$nin"]
        if "$ne" in expected:
            return bool(value != expected["$ne"])
    return bool(value == expected)


def _apply_projection(doc: dict[str, Any], projection: dict[str, int] | None) -> dict[str, Any]:
    copied = deepcopy(doc)
    if not projection:
        return copied
    for field, include in projection.items():
        if include == 0:
            copied.pop(field, None)
    return copied


def _sort_key(doc: dict[str, Any], key: str) -> tuple[int, str]:
    val = doc.get(key)
    if val is None:
        return (0, "")
    if isinstance(val, int):
        return (1, f"{val:020d}")
    return (2, str(val))


class InMemoryCursor:
    """Async cursor supporting sort, skip, and limit."""

    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, key: str, direction: int = 1) -> "InMemoryCursor":
        reverse = direction < 0
        self._docs.sort(key=lambda d: _sort_key(d, key), reverse=reverse)
        return self

    def skip(self, count: int) -> "InMemoryCursor":
        self._docs = self._docs[count:]
        return self

    def limit(self, count: int) -> "InMemoryCursor":
        self._docs = self._docs[:count]
        return self

    def __aiter__(self) -> "InMemoryCursor":
        self._index = 0
        return self

    async def __anext__(self) -> dict[str, Any]:
        if self._index >= len(self._docs):
            raise StopAsyncIteration
        item = self._docs[self._index]
        self._index += 1
        return deepcopy(item)


class InMemoryCollection:
    """Async subset of PyMongo collection methods used by repositories."""

    def __init__(self, unique_constraints: list[tuple[str, ...]] | None = None) -> None:
        self.docs: list[dict[str, Any]] = []
        self._unique = unique_constraints or []

    def _check_unique(self, candidate: dict[str, Any]) -> None:
        for fields in self._unique:
            for existing in self.docs:
                if all(existing.get(f) == candidate.get(f) for f in fields):
                    raise DuplicateKeyError(f"Duplicate key on {fields}")

    async def create_index(self, *_args: Any, **_kwargs: Any) -> str:
        return "ok"

    async def insert_one(self, doc: dict[str, Any]) -> None:
        self._check_unique(doc)
        self.docs.append(deepcopy(doc))

    async def insert_many(self, docs: list[dict[str, Any]]) -> None:
        for doc in docs:
            await self.insert_one(doc)

    async def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        for doc in self.docs:
            if _matches(doc, query):
                return deepcopy(doc)
        return None

    def find(
        self,
        query: dict[str, Any],
        projection: dict[str, int] | None = None,
    ) -> InMemoryCursor:
        matched = [_apply_projection(doc, projection) for doc in self.docs if _matches(doc, query)]
        return InMemoryCursor(matched)

    async def count_documents(self, query: dict[str, Any]) -> int:
        return sum(1 for doc in self.docs if _matches(doc, query))

    async def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        *,
        upsert: bool = False,
    ) -> None:
        for doc in self.docs:
            if _matches(doc, query):
                self._apply_update(doc, update)
                return
        if upsert:
            new_doc = {k: deepcopy(v) for k, v in query.items() if not isinstance(v, dict)}
            self._apply_update(new_doc, update)
            self._check_unique(new_doc)
            self.docs.append(new_doc)

    async def replace_one(
        self,
        query: dict[str, Any],
        replacement: dict[str, Any],
        *,
        upsert: bool = False,
    ) -> None:
        for idx, doc in enumerate(self.docs):
            if _matches(doc, query):
                self.docs[idx] = deepcopy(replacement)
                return
        if upsert:
            await self.insert_one(replacement)

    async def find_one_and_update(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        *,
        return_document: Any = None,
    ) -> dict[str, Any] | None:
        del return_document
        for doc in self.docs:
            if _matches(doc, query):
                self._apply_update(doc, update)
                return deepcopy(doc)
        return None

    async def update_many(self, query: dict[str, Any], update: dict[str, Any]) -> None:
        for doc in self.docs:
            if _matches(doc, query):
                self._apply_update(doc, update)

    @staticmethod
    def _apply_update(doc: dict[str, Any], update: dict[str, Any]) -> None:
        for k, v in update.get("$set", {}).items():
            doc[k] = deepcopy(v)
        for k, v in update.get("$push", {}).items():
            doc.setdefault(k, []).extend(deepcopy(v["$each"]))

    async def delete_many(self, query: dict[str, Any]) -> None:
        self.docs = [doc for doc in self.docs if not _matches(doc, query)]

    async def delete_one(self, query: dict[str, Any]) -> None:
        for idx, doc in enumerate(self.docs):
            if _matches(doc, query):
                self.docs.pop(idx)
                return


class InMemoryDatabase:
    """In-memory database container indexed by collection name."""

    def __init__(self) -> None:
        self._collections: dict[str, InMemoryCollection] = {
            "users": InMemoryCollection([("email",), ("userId",)]),
            "repositories": InMemoryCollection([("repoId",), ("ownerId", "fullName")]),
            "code_chunks": InMemoryCollection([("chunkId",)]),
            "file_metadata": InMemoryCollection([("repoId", "commitSha", "filePath")]),
            "jobs": InMemoryCollection([("jobId",)]),
            "explanations": InMemoryCollection([("explanationId",), ("repoId", "commitSha")]),
        }

    def __getitem__(self, name: str) -> InMemoryCollection:
        if name not in self._collections:
            self._collections[name] = InMemoryCollection()
        return self._collections[name]
