"""MongoDB index definitions and startup initialization."""

from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from app.core.logging import get_logger

logger = get_logger(__name__)


async def ensure_indexes(db: AsyncDatabase[dict[str, Any]]) -> None:
    """Create required MongoDB indexes idempotently."""
    try:
        await db["users"].create_index([("email", ASCENDING)], unique=True)
        await db["users"].create_index([("userId", ASCENDING)], unique=True)

        await db["repositories"].create_index([("repoId", ASCENDING)], unique=True)
        await db["repositories"].create_index(
            [("ownerId", ASCENDING), ("fullName", ASCENDING)],
            unique=True,
        )
        await db["repositories"].create_index([("ownerId", ASCENDING), ("createdAt", DESCENDING)])

        await db["code_chunks"].create_index([("chunkId", ASCENDING)], unique=True)
        await db["code_chunks"].create_index(
            [
                ("repoId", ASCENDING),
                ("commitSha", ASCENDING),
                ("filePath", ASCENDING),
                ("startLine", ASCENDING),
            ]
        )
        await db["code_chunks"].create_index(
            [("repoId", ASCENDING), ("commitSha", ASCENDING), ("symbolName", ASCENDING)]
        )
        await db["code_chunks"].create_index([("repoId", ASCENDING), ("contentHash", ASCENDING)])

        await db["file_metadata"].create_index(
            [("repoId", ASCENDING), ("commitSha", ASCENDING), ("filePath", ASCENDING)],
            unique=True,
        )
        await db["file_metadata"].create_index(
            [("repoId", ASCENDING), ("filePath", ASCENDING), ("contentHash", ASCENDING)]
        )

        await db["jobs"].create_index([("jobId", ASCENDING)], unique=True)
        await db["jobs"].create_index([("repoId", ASCENDING), ("createdAt", DESCENDING)])
        await db["jobs"].create_index([("userId", ASCENDING), ("status", ASCENDING)])

        await db["conversations"].create_index([("conversationId", ASCENDING)], unique=True)
        await db["conversations"].create_index(
            [("userId", ASCENDING), ("repoId", ASCENDING), ("updatedAt", DESCENDING)]
        )

        await db["explanations"].create_index([("explanationId", ASCENDING)], unique=True)
        await db["explanations"].create_index(
            [("repoId", ASCENDING), ("commitSha", ASCENDING)],
            unique=True,
        )

        logger.info("MongoDB indexes ensured successfully")
    except PyMongoError as exc:
        logger.warning(
            "Skipping MongoDB index creation (database unreachable): %s",
            type(exc).__name__,
        )
