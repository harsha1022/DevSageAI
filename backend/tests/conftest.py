"""Shared Pytest fixtures for Repo Explainer backend."""

from collections.abc import AsyncIterator, Iterator

import pytest
from app.core.config import get_settings
from app.main import create_app
from httpx import ASGITransport, AsyncClient


@pytest.fixture(autouse=True)
def isolate_test_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Ensure local `.env` credentials never leak into automated offline tests."""
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GITHUB_TOKEN", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def async_client() -> AsyncIterator[AsyncClient]:
    """Provide an HTTPX async test client against the FastAPI application."""
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
