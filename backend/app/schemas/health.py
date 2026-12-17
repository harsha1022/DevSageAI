"""Health and system status schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class DependencyStatus(BaseModel):
    """Connectivity status for an external dependency."""

    status: Literal["connected", "unreachable", "not_initialized", "configured", "unconfigured"]


class HealthResponse(BaseModel):
    """API health check payload."""

    status: Literal["ok", "degraded"]
    service: str
    version: str
    environment: str
    timestamp: datetime
    dependencies: dict[str, DependencyStatus]
    llm_provider: str
