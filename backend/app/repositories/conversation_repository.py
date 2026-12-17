"""MongoDB data access for `conversations`."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pymongo import DESCENDING
from pymongo.asynchronous.database import AsyncDatabase


class ConversationRepository:
    """User-scoped persistence for codebase chat conversations."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._col = db["conversations"]

    async def create_conversation(
        self,
        *,
        user_id: str,
        repo_id: str,
        commit_sha: str,
        title: str,
    ) -> dict[str, Any]:
        """Create a new conversation document."""
        now = datetime.now(UTC)
        doc: dict[str, Any] = {
            "conversationId": str(uuid4()),
            "userId": user_id,
            "repoId": repo_id,
            "commitSha": commit_sha,
            "title": title.strip()[:120] or "Codebase Question",
            "messages": [],
            "createdAt": now,
            "updatedAt": now,
        }
        await self._col.insert_one(doc)
        return doc

    async def get_by_id_for_user(
        self,
        conversation_id: str,
        user_id: str,
    ) -> dict[str, Any] | None:
        """Fetch a conversation only if owned by `user_id`."""
        return await self._col.find_one(
            {"conversationId": conversation_id, "userId": user_id}
        )

    async def list_for_user(
        self,
        user_id: str,
        *,
        repo_id: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> list[dict[str, Any]]:
        """List recent conversations belonging to `user_id`."""
        query: dict[str, Any] = {"userId": user_id}
        if repo_id:
            query["repoId"] = repo_id
        skip = (page - 1) * page_size
        cursor = (
            self._col.find(query)
            .sort("updatedAt", DESCENDING)
            .skip(skip)
            .limit(page_size)
        )
        return [doc async for doc in cursor]

    async def append_messages(
        self,
        *,
        conversation_id: str,
        user_id: str,
        new_messages: list[dict[str, Any]],
        commit_sha: str | None = None,
    ) -> None:
        """Append messages to an owned conversation."""
        doc = await self.get_by_id_for_user(conversation_id, user_id)
        if doc is None:
            return
        existing = list(doc.get("messages", []))
        existing.extend(new_messages)
        updates: dict[str, Any] = {
            "messages": existing,
            "updatedAt": datetime.now(UTC),
        }
        if commit_sha:
            updates["commitSha"] = commit_sha
        await self._col.update_one(
            {"conversationId": conversation_id, "userId": user_id},
            {"$set": updates},
        )

    async def delete_for_user(self, conversation_id: str, user_id: str) -> bool:
        """Delete an owned conversation and return True if removed."""
        existing = await self.get_by_id_for_user(conversation_id, user_id)
        if existing is None:
            return False
        await self._col.delete_many(
            {"conversationId": conversation_id, "userId": user_id}
        )
        return True
