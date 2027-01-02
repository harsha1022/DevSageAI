"""MongoDB persistence for commit-scoped repository explanations."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pymongo.asynchronous.database import AsyncDatabase


class ExplanationRepository:
    """Stores and fetches generated repository explanations keyed by `(repoId, commitSha)`."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._col = db["explanations"]

    async def get_by_repo_and_commit(
        self,
        repo_id: str,
        commit_sha: str,
    ) -> dict[str, Any] | None:
        """Fetch saved explanation for a specific repository commit."""
        return await self._col.find_one({"repoId": repo_id, "commitSha": commit_sha})

    async def save_explanation(
        self,
        *,
        repo_id: str,
        user_id: str,
        repo_full_name: str,
        commit_sha: str,
        sections: list[dict[str, Any]],
        model: str,
        provider: str,
    ) -> dict[str, Any]:
        """Atomically save or replace the explanation document for `(repoId, commitSha)`."""
        doc: dict[str, Any] = {
            "explanationId": str(uuid4()),
            "repoId": repo_id,
            "userId": user_id,
            "repoFullName": repo_full_name,
            "commitSha": commit_sha,
            "sections": sections,
            "model": model,
            "provider": provider,
            "createdAt": datetime.now(UTC),
        }
        await self._col.replace_one(
            {"repoId": repo_id, "commitSha": commit_sha},
            doc,
            upsert=True,
        )
        return doc
