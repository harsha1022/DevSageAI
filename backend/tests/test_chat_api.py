"""API tests for RAG chat (JSON + SSE streaming) and conversation history authorization."""

from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import patch

import pytest
from app.core.config import Settings, get_settings
from app.core.database import get_database
from app.github.client import GitHubPublicClient
from app.main import create_app
from app.repositories.chunk_repository import ChunkRepository
from app.repositories.job_repository import JobRepository
from app.repositories.repo_repository import RepoRepository
from app.services.ingestion_service import IngestionService
from app.services.llm_provider import LLMMessage, LLMProvider, LLMResponse, LLMUsage
from httpx import ASGITransport, AsyncClient

from tests.in_memory_db import InMemoryDatabase
from tests.test_retrieval_and_citations import DeterministicTestEmbedder

FIXTURE_REPO = Path(__file__).parent / "fixtures" / "sample_repo"


class FakeConfiguredLLM(LLMProvider):
    """Stub LLM returning deterministic grounded citations from the provided prompt."""

    def __init__(self) -> None:
        self.provider_name = "openai"
        self.model_name = "gpt-4o-mini"

    @property
    def is_configured(self) -> bool:
        return True

    async def generate(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.1,
        max_tokens: int = 1600,
    ) -> LLMResponse:
        return LLMResponse(
            content="Session signing happens in [python_app/auth.py:13-19].",
            model=self.model_name,
            provider=self.provider_name,
            usage=LLMUsage(prompt_tokens=20, completion_tokens=10, total_tokens=30),
        )

    async def stream(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.1,
        max_tokens: int = 1600,
    ) -> AsyncIterator[str]:
        yield "Session signing happens in "
        yield "[python_app/auth.py:13-19]."


@pytest.fixture
async def chat_ctx() -> AsyncIterator[tuple[AsyncClient, InMemoryDatabase]]:
    """Provide an HTTPX client backed by InMemoryDatabase and deterministic test settings."""
    db = InMemoryDatabase()
    app = create_app()
    app.dependency_overrides[get_database] = lambda: db
    app.dependency_overrides[get_settings] = lambda: Settings(
        llm_provider="openai",
        openai_api_key="sk-test-configured",
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, db


async def _setup_user_and_indexed_repo(
    client: AsyncClient,
    db: InMemoryDatabase,
    *,
    email: str,
) -> tuple[dict[str, str], str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"name": "Dev", "email": email, "password": "StrongPassword123!"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    user_id = reg.json()["user"]["user_id"]
    headers = {"Authorization": f"Bearer {token}"}

    repo_repo = RepoRepository(db)  # type: ignore[arg-type]
    repo_doc = await repo_repo.create_repository(
        owner_id=user_id,
        repo_name="sample_repo",
        full_name="octocat/sample_repo",
        description="Sample repo",
        default_branch="main",
        selected_branch="main",
    )
    repo_id = str(repo_doc["repoId"])

    settings = Settings()
    ingestion = IngestionService(
        repo_repo=repo_repo,
        chunk_repo=ChunkRepository(db),  # type: ignore[arg-type]
        job_repo=JobRepository(db),  # type: ignore[arg-type]
        github_client=GitHubPublicClient(settings),
        settings=settings,
    )
    await ingestion.index_directory(
        repo_id=repo_id,
        job_id=None,
        root_dir=FIXTURE_REPO,
        commit_sha="commit-main-1",
    )
    return headers, repo_id


async def test_chat_sync_followup_and_conversation_ownership(
    chat_ctx: tuple[AsyncClient, InMemoryDatabase],
) -> None:
    """Chat returns verified citations, persists follow-up turns, and enforces ownership."""
    client, db = chat_ctx
    alice_headers, repo_id = await _setup_user_and_indexed_repo(
        client, db, email="alice.chat@example.com"
    )
    bob_headers, _ = await _setup_user_and_indexed_repo(
        client, db, email="bob.chat@example.com"
    )

    with (
        patch("app.api.v1.chat.get_llm_provider", return_value=FakeConfiguredLLM()),
        patch(
            "app.api.v1.chat.get_embedding_provider",
            return_value=DeterministicTestEmbedder(),
        ),
    ):
        first = await client.post(
            "/api/v1/chat",
            json={
                "repo_id": repo_id,
                "message": "Where does AuthManager sign_token create HMAC signatures?",
                "stream": False,
            },
            headers=alice_headers,
        )
        assert first.status_code == 200
        data = first.json()
        assert data["commit_sha"] == "commit-main-1"
        assert len(data["citations"]) == 1
        assert data["citations"][0]["file_path"] == "python_app/auth.py"
        conv_id = data["conversation_id"]

        # Follow-up question on the same conversation
        followup = await client.post(
            "/api/v1/chat",
            json={
                "repo_id": repo_id,
                "conversation_id": conv_id,
                "message": "How does verify_token check the signature?",
                "stream": False,
            },
            headers=alice_headers,
        )
        assert followup.status_code == 200
        assert followup.json()["conversation_id"] == conv_id

    # Alice sees 1 conversation with 4 messages (2 user + 2 assistant)
    list_resp = await client.get(f"/api/v1/conversations?repo_id={repo_id}", headers=alice_headers)
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1
    assert list_resp.json()[0]["message_count"] == 4

    detail_resp = await client.get(f"/api/v1/conversations/{conv_id}", headers=alice_headers)
    assert detail_resp.status_code == 200
    assert len(detail_resp.json()["messages"]) == 4

    # Bob cannot read or delete Alice's conversation
    bob_get = await client.get(f"/api/v1/conversations/{conv_id}", headers=bob_headers)
    assert bob_get.status_code == 404
    bob_del = await client.delete(f"/api/v1/conversations/{conv_id}", headers=bob_headers)
    assert bob_del.status_code == 404


async def test_chat_sse_streaming_emits_retrieval_tokens_citations_and_done(
    chat_ctx: tuple[AsyncClient, InMemoryDatabase],
) -> None:
    """SSE chat stream emits status, retrieval, token, citations, and done events."""
    client, db = chat_ctx
    alice_headers, repo_id = await _setup_user_and_indexed_repo(
        client, db, email="stream@example.com"
    )

    with (
        patch("app.api.v1.chat.get_llm_provider", return_value=FakeConfiguredLLM()),
        patch(
            "app.api.v1.chat.get_embedding_provider",
            return_value=DeterministicTestEmbedder(),
        ),
    ):
        resp = await client.post(
            "/api/v1/chat",
            json={
                "repo_id": repo_id,
                "message": "Explain AuthManager sign_token",
                "stream": True,
            },
            headers=alice_headers,
        )

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    body = resp.text
    assert "event: status" in body
    assert "event: retrieval" in body
    assert "event: token" in body
    assert "event: citations" in body
    assert "event: done" in body
    assert "python_app/auth.py" in body


async def test_chat_without_llm_key_returns_503() -> None:
    """Missing LLM API key raises 503 ConfigurationError cleanly."""
    db = InMemoryDatabase()
    app = create_app()
    app.dependency_overrides[get_database] = lambda: db
    app.dependency_overrides[get_settings] = lambda: Settings(
        llm_provider="openai",
        openai_api_key=None,
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers, repo_id = await _setup_user_and_indexed_repo(
            client, db, email="nokey@example.com"
        )
        resp = await client.post(
            "/api/v1/chat",
            json={"repo_id": repo_id, "message": "Explain auth", "stream": True},
            headers=headers,
        )
        assert resp.status_code == 503


async def test_chat_sync_relaxes_incompatible_filters_to_retrieve_evidence(
    chat_ctx: tuple[AsyncClient, InMemoryDatabase],
) -> None:
    """Incompatible filters broaden gracefully instead of failing with 0 hits."""
    client, db = chat_ctx
    headers, repo_id = await _setup_user_and_indexed_repo(
        client, db, email="filter.fallback@example.com"
    )

    with (
        patch("app.api.v1.chat.get_llm_provider", return_value=FakeConfiguredLLM()),
        patch(
            "app.api.v1.chat.get_embedding_provider",
            return_value=DeterministicTestEmbedder(),
        ),
    ):
        resp = await client.post(
            "/api/v1/chat",
            json={
                "repo_id": repo_id,
                "message": "Where is AuthManager sign_token defined?",
                "stream": False,
                "filters": {
                    "language": "python",
                    "symbol_type": "interface",
                    "include_tests": True,
                },
            },
            headers=headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["retrieved_chunks"]) >= 1
        assert "searched all indexed files for that language" in body["answer"]
