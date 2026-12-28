"""MongoDB data access for background `jobs`."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pymongo import DESCENDING
from pymongo.asynchronous.database import AsyncDatabase


class JobRepository:
    """Data-access operations for the `jobs` collection."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._col = db["jobs"]

    async def create_job(
        self,
        *,
        user_id: str,
        repo_id: str,
        job_type: str,
        message: str = "Queued",
    ) -> dict[str, Any]:
        """Create a new background job record."""
        now = datetime.now(UTC)
        doc: dict[str, Any] = {
            "jobId": str(uuid4()),
            "userId": user_id,
            "repoId": repo_id,
            "jobType": job_type,
            "status": "queued",
            "progress": 0,
            "message": message,
            "error": None,
            "createdAt": now,
            "updatedAt": now,
        }
        await self._col.insert_one(doc)
        return doc

    async def update_job(
        self,
        job_id: str,
        *,
        status: str,
        progress: int,
        message: str,
        error: str | None = None,
    ) -> None:
        """Update job status and progress."""
        await self._col.update_one(
            {"jobId": job_id},
            {
                "$set": {
                    "status": status,
                    "progress": progress,
                    "message": message,
                    "error": error,
                    "updatedAt": datetime.now(UTC),
                }
            },
        )

    async def fail_unfinished_jobs(self, message: str) -> None:
        """Mark jobs left queued or running by a previous server process as failed."""
        for status in ("queued", "running"):
            await self._col.update_many(
                {"status": status},
                {
                    "$set": {
                        "status": "failed",
                        "progress": 100,
                        "message": "Indexing failed",
                        "error": message,
                        "updatedAt": datetime.now(UTC),
                    }
                },
            )

    async def get_latest_for_repo(self, repo_id: str, user_id: str) -> dict[str, Any] | None:
        """Fetch the most recent job for an owned repository."""
        cursor = (
            self._col.find({"repoId": repo_id, "userId": user_id})
            .sort("createdAt", DESCENDING)
            .limit(1)
        )
        items = [doc async for doc in cursor]
        return items[0] if items else None
