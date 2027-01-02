"""FastAPI application entrypoint for DevSage AI."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pymongo.errors import PyMongoError

from app.api.v1.router import api_v1_router
from app.core.config import get_settings
from app.core.database import db_manager
from app.core.exceptions import ConfigurationError, register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RateLimitMiddleware, SecurityHeadersMiddleware
from app.repositories.indexes import ensure_indexes
from app.repositories.job_repository import JobRepository
from app.repositories.repo_repository import RepoRepository

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage startup and shutdown of database and core services."""
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info(
        "Starting %s v%s (%s)",
        settings.app_name,
        settings.app_version,
        settings.environment,
    )
    if settings.environment == "production" and (
        settings.jwt_secret_key.startswith("change-me")
        or len(settings.jwt_secret_key) < 32
    ):
        raise ConfigurationError(
            "JWT_SECRET_KEY must be a random value of at least 32 characters in production"
        )
    await db_manager.connect(settings)
    await ensure_indexes(db_manager.database)
    await _release_interrupted_jobs()
    try:
        yield
    finally:
        await db_manager.disconnect()
        logger.info("Shutdown complete")


async def _release_interrupted_jobs() -> None:
    """Indexing runs inside this process, so jobs still marked as running did not survive."""
    try:
        await RepoRepository(db_manager.database).fail_interrupted_indexing()
        await JobRepository(db_manager.database).fail_unfinished_jobs(
            "The server restarted while indexing. Start indexing again."
        )
    except PyMongoError as exc:
        logger.warning("Skipping interrupted job cleanup: %s", type(exc).__name__)


def create_app() -> FastAPI:
    """Application factory creating the configured FastAPI instance."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Agentic Codebase Intelligence & Developer Assistant API",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url=f"{settings.api_v1_prefix}/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RateLimitMiddleware, settings=settings)

    register_exception_handlers(app)
    app.include_router(api_v1_router, prefix=settings.api_v1_prefix)

    return app


app = create_app()
