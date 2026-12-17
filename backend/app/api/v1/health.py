"""Health check endpoint."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.core.database import db_manager
from app.schemas.health import DependencyStatus, HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, summary="Service health check")
async def get_health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Return service readiness and dependency status."""
    mongo_ok, mongo_state = await db_manager.ping()
    overall_status = "ok" if mongo_ok else "degraded"

    llm_configured = bool(
        (settings.llm_provider == "openai" and settings.openai_api_key)
        or (settings.llm_provider == "gemini" and settings.gemini_api_key)
    )

    return HealthResponse(
        status=overall_status,
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        timestamp=datetime.now(UTC),
        dependencies={
            "mongodb": DependencyStatus(
                status="connected"
                if mongo_state == "connected"
                else "not_initialized"
                if mongo_state == "not_initialized"
                else "unreachable"
            ),
            "llm_provider": DependencyStatus(
                status="configured" if llm_configured else "unconfigured"
            ),
        },
        llm_provider=settings.llm_provider,
    )
