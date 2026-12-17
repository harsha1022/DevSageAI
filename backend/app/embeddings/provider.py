"""Configurable embedding providers for OpenAI and Gemini with batching and retries."""

from abc import ABC, abstractmethod

from app.core.config import Settings
from app.core.exceptions import ConfigurationError, ExternalServiceError
from app.core.http_utils import post_json_with_retry


class EmbeddingProvider(ABC):
    """Abstract interface for text/code embedding generation."""

    provider_name: str
    model_name: str

    @property
    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if provider credentials are present."""

    @abstractmethod
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Generate embedding vectors for a batch of texts."""

    async def embed_query(self, text: str) -> list[float]:
        """Generate an embedding vector for a single search query."""
        vectors = await self.embed_texts([text])
        if not vectors:
            raise ExternalServiceError("Embedding provider returned an empty vector")
        return vectors[0]


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """OpenAI Embeddings API implementation."""

    def __init__(self, settings: Settings) -> None:
        self.provider_name = "openai"
        self.model_name = settings.openai_embedding_model
        self._api_key = settings.openai_api_key
        self._base_url = settings.openai_base_url.rstrip("/")
        self._timeout = settings.llm_timeout_seconds
        self._max_retries = settings.llm_max_retries
        self._batch_size = settings.embedding_batch_size

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key and self._api_key.strip())

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self.is_configured:
            raise ConfigurationError("OPENAI_API_KEY is not configured for embeddings")

        url = f"{self._base_url}/embeddings"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        vectors: list[list[float]] = []

        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            data = await post_json_with_retry(
                url=url,
                headers=headers,
                payload={"model": self.model_name, "input": batch},
                timeout_seconds=self._timeout,
                max_retries=self._max_retries,
                provider_label="OpenAI",
            )
            items = data.get("data")
            if not isinstance(items, list) or len(items) != len(batch):
                raise ExternalServiceError("OpenAI embedding response count mismatch")
            ordered = sorted(items, key=lambda item: int(item.get("index", 0)))
            for item in ordered:
                embedding = item.get("embedding")
                if not isinstance(embedding, list):
                    raise ExternalServiceError("OpenAI embedding payload missing vector")
                vectors.append([float(v) for v in embedding])

        return vectors


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Google Gemini batchEmbedContents API implementation."""

    def __init__(self, settings: Settings) -> None:
        self.provider_name = "gemini"
        self.model_name = settings.gemini_embedding_model
        self._api_key = settings.gemini_api_key
        self._base_url = settings.gemini_base_url.rstrip("/")
        self._timeout = settings.llm_timeout_seconds
        self._max_retries = settings.llm_max_retries
        self._batch_size = settings.embedding_batch_size

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key and self._api_key.strip())

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self.is_configured:
            raise ConfigurationError("GEMINI_API_KEY is not configured for embeddings")

        url = f"{self._base_url}/models/{self.model_name}:batchEmbedContents"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": str(self._api_key),
        }
        vectors: list[list[float]] = []

        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            requests = [
                {
                    "model": f"models/{self.model_name}",
                    "content": {"parts": [{"text": text}]},
                }
                for text in batch
            ]
            data = await post_json_with_retry(
                url=url,
                headers=headers,
                payload={"requests": requests},
                timeout_seconds=self._timeout,
                max_retries=self._max_retries,
                provider_label="Gemini",
            )
            embeddings = data.get("embeddings")
            if not isinstance(embeddings, list) or len(embeddings) != len(batch):
                raise ExternalServiceError("Gemini embedding response count mismatch")
            for item in embeddings:
                values = item.get("values") if isinstance(item, dict) else None
                if not isinstance(values, list):
                    raise ExternalServiceError("Gemini embedding payload missing values")
                vectors.append([float(v) for v in values])

        return vectors


def get_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Instantiate the configured embedding provider based on environment settings."""
    if settings.llm_provider == "gemini":
        return GeminiEmbeddingProvider(settings)
    return OpenAIEmbeddingProvider(settings)
