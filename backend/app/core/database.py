"""MongoDB async connection lifecycle powered by PyMongo AsyncMongoClient."""

from typing import Any

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class DatabaseManager:
    """Manages the PyMongo Async client and database handle."""

    def __init__(self) -> None:
        self._client: AsyncMongoClient[dict[str, Any]] | None = None
        self._db_name: str = "repo_explainer"

    async def connect(self, settings: Settings) -> None:
        """Initialize the AsyncMongoClient instance."""
        self._db_name = settings.mongodb_db_name
        self._client = AsyncMongoClient(
            settings.mongodb_uri,
            serverSelectionTimeoutMS=settings.mongodb_server_selection_timeout_ms,
        )
        logger.info("Initialized PyMongo AsyncMongoClient for database '%s'", self._db_name)

    async def disconnect(self) -> None:
        """Close the MongoDB client connection cleanly."""
        if self._client is not None:
            await self._client.close()
            self._client = None
            logger.info("Closed PyMongo AsyncMongoClient connection")

    @property
    def client(self) -> AsyncMongoClient[dict[str, Any]]:
        """Return active AsyncMongoClient or raise if uninitialized."""
        if self._client is None:
            raise RuntimeError("Database client is not initialized.")
        return self._client

    @property
    def database(self) -> AsyncDatabase[dict[str, Any]]:
        """Return configured application database handle."""
        return self.client[self._db_name]

    async def ping(self) -> tuple[bool, str]:
        """Verify MongoDB connectivity without crashing startup on offline local setups."""
        if self._client is None:
            return False, "not_initialized"
        try:
            await self._client.admin.command("ping")
            return True, "connected"
        except PyMongoError as exc:
            logger.warning("MongoDB health ping failed: %s", type(exc).__name__)
            return False, "unreachable"


db_manager = DatabaseManager()


async def get_database() -> AsyncDatabase[dict[str, Any]]:
    """FastAPI dependency returning the active async MongoDB database."""
    return db_manager.database
