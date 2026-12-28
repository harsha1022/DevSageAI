"""Configurable LLM chat providers (OpenAI and Gemini) with streaming and retries."""

import re
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

from app.core.config import Settings
from app.core.exceptions import ConfigurationError, ExternalServiceError
from app.core.http_utils import post_json_with_retry, stream_sse_json


@dataclass(frozen=True)
class LLMMessage:
    """Normalized chat message passed to any LLM provider."""

    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class LLMUsage:
    """Token accounting reported by the provider when available."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class LLMResponse:
    """Complete non-streaming response from an LLM provider."""

    content: str
    model: str
    provider: str
    usage: LLMUsage = field(default_factory=LLMUsage)


class LLMProvider(ABC):
    """Abstract interface for chat completion and SSE token streaming."""

    provider_name: str
    model_name: str

    @property
    @abstractmethod
    def is_configured(self) -> bool:
        """Return True when the provider API key is present."""

    @abstractmethod
    async def generate(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.1,
        max_tokens: int = 1600,
    ) -> LLMResponse:
        """Generate a complete response."""

    @abstractmethod
    def stream(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.1,
        max_tokens: int = 1600,
    ) -> AsyncIterator[str]:
        """Yield incremental text tokens from the provider."""


# These models reject `max_tokens`, and accept `temperature` only when reasoning is off
_REASONING_MODEL_RE = re.compile(r"^(?:gpt-[5-9]|o\d)")
_REASONING_OPTIONAL_RE = re.compile(r"^gpt-6-(?:luna|sol)\b")
_REASONING_TOKEN_ALLOWANCE = 4000


def _openai_payload(
    model: str,
    messages: list[LLMMessage],
    *,
    temperature: float,
    max_tokens: int,
    stream: bool,
) -> dict[str, Any]:
    """Build a Chat Completions body with the parameters that the model accepts."""
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": m.role, "content": m.content} for m in messages],
        "stream": stream,
    }
    if not _REASONING_MODEL_RE.match(model):
        payload.update(temperature=temperature, max_tokens=max_tokens)
    elif _REASONING_OPTIONAL_RE.match(model):
        payload.update(
            reasoning_effort="none",
            temperature=temperature,
            max_completion_tokens=max_tokens,
        )
    else:
        # Hidden reasoning counts towards the limit, so leave room for the visible answer
        payload["max_completion_tokens"] = max_tokens + _REASONING_TOKEN_ALLOWANCE
    return payload


class OpenAILLMProvider(LLMProvider):
    """OpenAI Chat Completions provider supporting sync and SSE streaming."""

    def __init__(self, settings: Settings) -> None:
        self.provider_name = "openai"
        self.model_name = settings.openai_chat_model
        self._api_key = settings.openai_api_key
        self._base_url = settings.openai_base_url.rstrip("/")
        self._timeout = settings.llm_timeout_seconds
        self._max_retries = settings.llm_max_retries

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key and self._api_key.strip())

    def _headers(self) -> dict[str, str]:
        if not self.is_configured:
            raise ConfigurationError(
                "OPENAI_API_KEY is not configured. Add it to .env or switch LLM_PROVIDER."
            )
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    async def generate(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.1,
        max_tokens: int = 1600,
    ) -> LLMResponse:
        headers = self._headers()
        url = f"{self._base_url}/chat/completions"
        payload = _openai_payload(
            self.model_name,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
        )

        data = await post_json_with_retry(
            url=url,
            headers=headers,
            payload=payload,
            timeout_seconds=self._timeout,
            max_retries=self._max_retries,
            provider_label="OpenAI",
        )
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ExternalServiceError("OpenAI response contained no completion choices")
        message = choices[0].get("message", {})
        content = message.get("content")
        if not isinstance(content, str):
            raise ExternalServiceError("OpenAI response message content missing")

        raw_usage = data.get("usage", {})
        usage = LLMUsage(
            prompt_tokens=int(raw_usage.get("prompt_tokens", 0)),
            completion_tokens=int(raw_usage.get("completion_tokens", 0)),
            total_tokens=int(raw_usage.get("total_tokens", 0)),
        )
        return LLMResponse(
            content=content,
            model=self.model_name,
            provider=self.provider_name,
            usage=usage,
        )

    async def stream(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.1,
        max_tokens: int = 1600,
    ) -> AsyncIterator[str]:
        headers = self._headers()
        url = f"{self._base_url}/chat/completions"
        payload = _openai_payload(
            self.model_name,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
        )

        async for chunk in stream_sse_json(
            url=url,
            headers=headers,
            payload=payload,
            timeout_seconds=self._timeout,
            max_retries=self._max_retries,
            provider_label="OpenAI",
        ):
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta", {}).get("content")
            if isinstance(delta, str) and delta:
                yield delta


class GeminiLLMProvider(LLMProvider):
    """Google Gemini generateContent & streamGenerateContent provider."""

    def __init__(self, settings: Settings) -> None:
        self.provider_name = "gemini"
        self.model_name = settings.gemini_chat_model
        self._api_key = settings.gemini_api_key
        self._base_url = settings.gemini_base_url.rstrip("/")
        self._timeout = settings.llm_timeout_seconds
        self._max_retries = settings.llm_max_retries

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key and self._api_key.strip())

    def _headers(self) -> dict[str, str]:
        if not self.is_configured:
            raise ConfigurationError(
                "GEMINI_API_KEY is not configured. Add it to .env or switch LLM_PROVIDER."
            )
        return {
            "Content-Type": "application/json",
            "x-goog-api-key": str(self._api_key),
        }

    def _build_payload(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        system_parts = [m.content for m in messages if m.role == "system"]
        contents = [
            {
                "role": "model" if m.role == "assistant" else "user",
                "parts": [{"text": m.content}],
            }
            for m in messages
            if m.role != "system"
        ]
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        if system_parts:
            payload["systemInstruction"] = {
                "parts": [{"text": "\n\n".join(system_parts)}],
            }
        return payload

    async def generate(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.1,
        max_tokens: int = 1600,
    ) -> LLMResponse:
        headers = self._headers()
        url = f"{self._base_url}/models/{self.model_name}:generateContent"
        payload = self._build_payload(messages, temperature=temperature, max_tokens=max_tokens)

        data = await post_json_with_retry(
            url=url,
            headers=headers,
            payload=payload,
            timeout_seconds=self._timeout,
            max_retries=self._max_retries,
            provider_label="Gemini",
        )
        text = _extract_gemini_text(data)
        if not text:
            raise ExternalServiceError("Gemini response contained no candidate text")

        meta = data.get("usageMetadata", {})
        usage = LLMUsage(
            prompt_tokens=int(meta.get("promptTokenCount", 0)),
            completion_tokens=int(meta.get("candidatesTokenCount", 0)),
            total_tokens=int(meta.get("totalTokenCount", 0)),
        )
        return LLMResponse(
            content=text,
            model=self.model_name,
            provider=self.provider_name,
            usage=usage,
        )

    async def stream(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.1,
        max_tokens: int = 1600,
    ) -> AsyncIterator[str]:
        headers = self._headers()
        url = f"{self._base_url}/models/{self.model_name}:streamGenerateContent?alt=sse"
        payload = self._build_payload(messages, temperature=temperature, max_tokens=max_tokens)

        async for chunk in stream_sse_json(
            url=url,
            headers=headers,
            payload=payload,
            timeout_seconds=self._timeout,
            max_retries=self._max_retries,
            provider_label="Gemini",
        ):
            text = _extract_gemini_text(chunk)
            if text:
                yield text


def _extract_gemini_text(data: dict[str, Any]) -> str:
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return ""
    content = candidates[0].get("content", {})
    parts = content.get("parts") or []
    return "".join(
        str(part.get("text", "")) for part in parts if isinstance(part, dict) and "text" in part
    )


def get_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate the configured LLM chat provider from environment settings."""
    if settings.llm_provider == "gemini":
        return GeminiLLMProvider(settings)
    return OpenAILLMProvider(settings)
