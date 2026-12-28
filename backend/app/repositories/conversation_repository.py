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

    @staticmethod
    def new_conversation(
        *,
        user_id: str,
        repo_id: str,
        commit_sha: str,
        title: str,
    ) -> dict[str, Any]:
        """Build an unsaved conversation; `append_messages` stores it with its first answer."""
        now = datetime.now(UTC)
        return {
            "conversationId": str(uuid4()),
            "userId": user_id,
            "repoId": repo_id,
            "commitSha": commit_sha,
            "title": title.strip()[:120] or "Codebase Question",
            "messages": [],
            "createdAt": now,
            "updatedAt": now,
        }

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
            # The list only needs a message count, not the stored answers and source chunks
            self._col.find(
                query,
                {
                    "messages.content": 0,
                    "messages.citations": 0,
                    "messages.retrievedChunks": 0,
                },
            )
            .sort("updatedAt", DESCENDING)
            .skip(skip)
            .limit(page_size)
        )
        return [doc async for doc in cursor]

    async def append_messages(
        self,
        *,
        conversation: dict[str, Any],
        is_new: bool,
        new_messages: list[dict[str, Any]],
        commit_sha: str,
    ) -> None:
        """Append messages, storing the conversation first if this is its first answer."""
        if is_new:
            await self._col.insert_one({**conversation, "messages": new_messages})
            return
        await self._col.update_one(
            {
                "conversationId": conversation["conversationId"],
                "userId": conversation["userId"],
            },
            {
                "$push": {"messages": {"$each": new_messages}},
                "$set": {"commitSha": commit_sha, "updatedAt": datetime.now(UTC)},
            },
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
