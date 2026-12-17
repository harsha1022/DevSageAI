"""MongoDB data access for user accounts."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app.core.exceptions import ConflictError


class UserRepository:
    """Data-access operations for the `users` collection."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._col = db["users"]

    async def create_user(self, *, name: str, email: str, password_hash: str) -> dict[str, Any]:
        """Insert a new user document and return it."""
        now = datetime.now(UTC)
        doc: dict[str, Any] = {
            "userId": str(uuid4()),
            "name": name.strip(),
            "email": email.strip().lower(),
            "passwordHash": password_hash,
            "role": "developer",
            "createdAt": now,
            "updatedAt": now,
        }
        try:
            await self._col.insert_one(doc)
        except DuplicateKeyError as exc:
            raise ConflictError("An account with this email already exists") from exc
        return doc

    async def get_by_email(self, email: str) -> dict[str, Any] | None:
        """Look up a user by normalized email address."""
        return await self._col.find_one({"email": email.strip().lower()})

    async def get_by_id(self, user_id: str) -> dict[str, Any] | None:
        """Look up a user by external userId."""
        return await self._col.find_one({"userId": user_id})
