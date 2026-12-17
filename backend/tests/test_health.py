"""Health endpoint tests."""

from unittest.mock import AsyncMock, patch

from httpx import AsyncClient


async def test_health_returns_ok_when_mongodb_connected(async_client: AsyncClient) -> None:
    """Health endpoint returns ok when MongoDB ping succeeds."""
    with patch(
        "app.api.v1.health.db_manager.ping",
        new=AsyncMock(return_value=(True, "connected")),
    ):
        response = await async_client.get("/api/v1/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "Repo Explainer"
    assert payload["dependencies"]["mongodb"]["status"] == "connected"


async def test_health_returns_degraded_when_mongodb_unreachable(async_client: AsyncClient) -> None:
    """Health endpoint reports degraded without crashing when MongoDB is unreachable."""
    with patch(
        "app.api.v1.health.db_manager.ping",
        new=AsyncMock(return_value=(False, "unreachable")),
    ):
        response = await async_client.get("/api/v1/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["dependencies"]["mongodb"]["status"] == "unreachable"
