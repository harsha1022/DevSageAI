"""Tests for OpenAI and Gemini embedding and LLM provider abstractions."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.core.config import Settings
from app.core.exceptions import ConfigurationError, ExternalServiceError
from app.embeddings.provider import get_embedding_provider
from app.services.llm_provider import LLMMessage, get_llm_provider


def test_provider_selection_from_environment_settings() -> None:
    """Environment configuration selects OpenAI or Gemini providers."""
    openai_settings = Settings(llm_provider="openai", openai_api_key="sk-test")
    gemini_settings = Settings(llm_provider="gemini", gemini_api_key="AIzaTest")

    assert get_embedding_provider(openai_settings).provider_name == "openai"
    assert get_llm_provider(openai_settings).provider_name == "openai"
    assert get_embedding_provider(gemini_settings).provider_name == "gemini"
    assert get_llm_provider(gemini_settings).provider_name == "gemini"


async def test_unconfigured_providers_raise_configuration_error() -> None:
    """Calling providers without API keys fails explicitly rather than mocking answers."""
    settings = Settings(llm_provider="openai", openai_api_key=None)
    embedder = get_embedding_provider(settings)
    llm = get_llm_provider(settings)

    assert not embedder.is_configured
    assert not llm.is_configured

    with pytest.raises(ConfigurationError):
        await embedder.embed_texts(["hello"])

    with pytest.raises(ConfigurationError):
        await llm.generate([LLMMessage(role="user", content="hello")])


async def test_openai_embedding_retries_on_rate_limit_and_returns_vectors() -> None:
    """OpenAI embedding provider retries 429 rate-limit responses and preserves vector order."""
    settings = Settings(
        llm_provider="openai",
        openai_api_key="sk-test-key",
        llm_max_retries=1,
    )
    embedder = get_embedding_provider(settings)

    rate_limit_resp = MagicMock(status_code=429)
    ok_resp = MagicMock(
        status_code=200,
        json=lambda: {
            "data": [
                {"index": 1, "embedding": [0.2, 0.8]},
                {"index": 0, "embedding": [0.9, 0.1]},
            ]
        },
    )

    mock_client = AsyncMock()
    mock_client.post = AsyncMock(side_effect=[rate_limit_resp, ok_resp])
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with (
        patch("app.core.http_utils.httpx.AsyncClient", return_value=mock_client),
        patch("app.core.http_utils.asyncio.sleep", new=AsyncMock()),
    ):
        vectors = await embedder.embed_texts(["first", "second"])

    assert vectors == [[0.9, 0.1], [0.2, 0.8]]


async def test_gemini_chat_provider_parses_response_and_errors_cleanly() -> None:
    """Gemini LLM provider formats system/user messages and parses candidate text."""
    settings = Settings(
        llm_provider="gemini",
        gemini_api_key="AIzaTestKey123",
        llm_max_retries=0,
    )
    llm = get_llm_provider(settings)

    ok_resp = MagicMock(
        status_code=200,
        json=lambda: {
            "candidates": [{"content": {"parts": [{"text": "Grounded answer"}]}}],
            "usageMetadata": {
                "promptTokenCount": 12,
                "candidatesTokenCount": 4,
                "totalTokenCount": 16,
            },
        },
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=ok_resp)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.core.http_utils.httpx.AsyncClient", return_value=mock_client):
        result = await llm.generate(
            [
                LLMMessage(role="system", content="Follow grounding rules."),
                LLMMessage(role="user", content="Explain auth."),
            ]
        )

    assert result.content == "Grounded answer"
    assert result.usage.total_tokens == 16

    fail_resp = MagicMock(status_code=429)
    mock_client.post = AsyncMock(return_value=fail_resp)
    with (
        patch("app.core.http_utils.httpx.AsyncClient", return_value=mock_client),
        pytest.raises(ExternalServiceError),
    ):
        await llm.generate([LLMMessage(role="user", content="Explain auth.")])
