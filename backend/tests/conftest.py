"""Shared Pytest fixtures for DevSage AI backend."""

from collections.abc import AsyncIterator

import pytest
from app.main import create_app
from httpx import ASGITransport, AsyncClient


@pytest.fixture
async def async_client() -> AsyncIterator[AsyncClient]:
    """Provide an HTTPX async test client against the FastAPI application."""
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
