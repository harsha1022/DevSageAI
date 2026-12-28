"""Shared async HTTP helpers with bounded retries and provider error mapping."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.core.exceptions import ExternalServiceError


def raise_for_provider_status(status_code: int, provider_label: str) -> None:
    """Map upstream AI provider HTTP status codes to structured DevSage errors."""
    if status_code in {401, 403}:
        raise ExternalServiceError(
            f"{provider_label} authentication failed ({status_code})",
            status_code=502,
        )
    if status_code == 429:
        raise ExternalServiceError(
            f"{provider_label} API rate limit reached; retry shortly",
            status_code=503,
        )
    if status_code >= 400:
        raise ExternalServiceError(f"{provider_label} API returned status {status_code}")


def _retry_delay_seconds(response: httpx.Response, attempt: int) -> float:
    """Compute backoff delay, honoring Retry-After headers when rate-limited."""
    retry_after = response.headers.get("retry-after") if hasattr(response, "headers") else None
    if retry_after:
        try:
            return max(0.5, min(30.0, float(retry_after)))
        except ValueError:
            pass
    if response.status_code == 429:
        return float(min(15.0, 2.0 * (2**attempt)))
    return float(0.5 * (2**attempt))


_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


async def stream_sse_json(
    *,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: float,
    max_retries: int,
    provider_label: str,
) -> AsyncIterator[dict[str, Any]]:
    """Yield JSON events of an SSE response, retrying only until the stream has started."""
    timeout = httpx.Timeout(timeout_seconds, read=120.0)
    for attempt in range(max_retries + 1):
        can_retry = attempt < max_retries
        started = False
        delay = 0.5 * (2**attempt)
        try:
            async with (
                httpx.AsyncClient(timeout=timeout) as client,
                client.stream("POST", url, headers=headers, json=payload) as response,
            ):
                if response.status_code in _RETRYABLE_STATUS and can_retry:
                    delay = _retry_delay_seconds(response, attempt)
                else:
                    raise_for_provider_status(response.status_code, provider_label)
                    async for line in response.aiter_lines():
                        data = line[5:].strip() if line.startswith("data:") else ""
                        if not data or data == "[DONE]":
                            continue
                        started = True
                        yield json.loads(data)
                    return
        except httpx.TimeoutException as exc:
            if started or not can_retry:
                raise ExternalServiceError(
                    f"{provider_label} streaming request timed out",
                    status_code=504,
                ) from exc
        except httpx.HTTPError as exc:
            if started or not can_retry:
                raise ExternalServiceError(
                    f"{provider_label} streaming error: {type(exc).__name__}"
                ) from exc
        await asyncio.sleep(delay)


async def post_json_with_retry(
    *,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: float,
    max_retries: int,
    provider_label: str,
) -> dict[str, Any]:
    """Execute an async JSON POST with exponential backoff on transient failures."""
    for attempt in range(max_retries + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                response = await client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            if attempt < max_retries:
                await asyncio.sleep(0.5 * (2**attempt))
                continue
            raise ExternalServiceError(
                f"{provider_label} request timed out",
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            if attempt < max_retries:
                await asyncio.sleep(0.5 * (2**attempt))
                continue
            raise ExternalServiceError(
                f"{provider_label} network error: {type(exc).__name__}"
            ) from exc

        if response.status_code in _RETRYABLE_STATUS and attempt < max_retries:
            await asyncio.sleep(_retry_delay_seconds(response, attempt))
            continue

        raise_for_provider_status(response.status_code, provider_label)
        data = response.json()
        if not isinstance(data, dict):
            raise ExternalServiceError(f"{provider_label} returned invalid JSON payload")
        return data

    raise ExternalServiceError(f"{provider_label} request failed after retries")
