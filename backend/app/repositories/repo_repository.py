"""MongoDB data access for connected repositories."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pymongo import DESCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app.core.exceptions import ConflictError


class RepoRepository:
    """Owner-scoped data access for the `repositories` collection."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._col = db["repositories"]

    async def create_repository(
        self,
        *,
        owner_id: str,
        repo_name: str,
        full_name: str,
        description: str | None,
        default_branch: str,
        selected_branch: str,
    ) -> dict[str, Any]:
        """Create a repository document for the authenticated owner."""
        now = datetime.now(UTC)
        doc: dict[str, Any] = {
            "repoId": str(uuid4()),
            "ownerId": owner_id,
            "repoName": repo_name,
            "fullName": full_name,
            "description": description,
            "provider": "github_public",
            "defaultBranch": default_branch,
            "selectedBranch": selected_branch,
            "currentCommitSha": None,
            "indexingStatus": "pending",
            "languages": {},
            "fileCount": 0,
            "chunkCount": 0,
            "lastIndexedAt": None,
            "createdAt": now,
        }
        try:
            await self._col.insert_one(doc)
        except DuplicateKeyError as exc:
            raise ConflictError(f"Repository '{full_name}' is already connected") from exc
        return doc

    async def get_by_id_for_owner(self, repo_id: str, owner_id: str) -> dict[str, Any] | None:
        """Fetch a repository only if owned by `owner_id`."""
        return await self._col.find_one({"repoId": repo_id, "ownerId": owner_id})

    async def get_by_id_internal(self, repo_id: str) -> dict[str, Any] | None:
        """Fetch a repository by ID for background worker execution after auth check."""
        return await self._col.find_one({"repoId": repo_id})

    async def find_by_full_name_and_branch(
        self,
        full_name: str,
        branch: str,
    ) -> list[dict[str, Any]]:
        """Find connected repositories matching a GitHub `owner/repo` and active branch."""
        cursor = self._col.find({"fullName": full_name, "selectedBranch": branch})
        return [doc async for doc in cursor]

    async def list_for_owner(
        self,
        owner_id: str,
        *,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return paginated repositories belonging to `owner_id`."""
        query = {"ownerId": owner_id}
        total = await self._col.count_documents(query)
        skip = (page - 1) * page_size
        cursor = (
            self._col.find(query)
            .sort("createdAt", DESCENDING)
            .skip(skip)
            .limit(page_size)
        )
        items = [doc async for doc in cursor]
        return items, total

    async def update_for_owner(
        self,
        repo_id: str,
        owner_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Update repository fields enforcing ownership."""
        await self._col.update_one(
            {"repoId": repo_id, "ownerId": owner_id},
            {"$set": updates},
        )
        return await self.get_by_id_for_owner(repo_id, owner_id)

    async def acquire_indexing_lock(
        self,
        repo_id: str,
        owner_id: str,
        selected_branch: str,
    ) -> dict[str, Any] | None:
        """Atomically transition repo to `indexing` unless an index job is already running."""
        return await self._col.find_one_and_update(
            {
                "repoId": repo_id,
                "ownerId": owner_id,
                "indexingStatus": {"$ne": "indexing"},
            },
            {
                "$set": {
                    "selectedBranch": selected_branch,
                    "indexingStatus": "indexing",
                }
            },
            return_document=ReturnDocument.AFTER,
        )

    async def fail_interrupted_indexing(self) -> None:
        """Release repositories stuck in `indexing` after a server restart."""
        await self._col.update_many(
            {"indexingStatus": "indexing"},
            {"$set": {"indexingStatus": "failed"}},
        )

    async def update_internal(self, repo_id: str, updates: dict[str, Any]) -> None:
        """Update repository state from an internal indexing worker."""
        await self._col.update_one({"repoId": repo_id}, {"$set": updates})
