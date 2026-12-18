"""Repository authorization, API workflow, and incremental ingestion tests."""

import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from app.core.config import Settings
from app.core.database import get_database
from app.github.client import GitHubPublicClient, GitHubRepoMetadata
from app.main import create_app
from app.repositories.chunk_repository import ChunkRepository
from app.repositories.job_repository import JobRepository
from app.repositories.repo_repository import RepoRepository
from app.schemas.repository import BranchInfo
from app.services.ingestion_service import IngestionService
from httpx import ASGITransport, AsyncClient

from tests.in_memory_db import InMemoryDatabase

FIXTURE_REPO = Path(__file__).parent / "fixtures" / "sample_repo"


@pytest.fixture
async def repo_test_ctx() -> AsyncIterator[tuple[AsyncClient, InMemoryDatabase]]:
    """Provide an HTTPX client backed by InMemoryDatabase."""
    db = InMemoryDatabase()
    app = create_app()
    app.dependency_overrides[get_database] = lambda: db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, db


async def _register_and_get_headers(client: AsyncClient, email: str, name: str) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"name": name, "email": email, "password": "StrongPassword123!"},
    )
    assert resp.status_code == 201
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_repository_connect_ownership_and_explorer_apis(
    repo_test_ctx: tuple[AsyncClient, InMemoryDatabase],
) -> None:
    """Users can connect public repos and cannot access repositories owned by another user."""
    client, db = repo_test_ctx
    user_a = await _register_and_get_headers(client, "alice@example.com", "Alice")
    user_b = await _register_and_get_headers(client, "bob@example.com", "Bob")

    mock_meta = GitHubRepoMetadata(
        repo_name="sample-repo",
        full_name="octocat/sample-repo",
        description="Sample repository",
        default_branch="main",
        is_private=False,
    )

    with (
        patch.object(
            GitHubPublicClient,
            "get_repository",
            new=AsyncMock(return_value=mock_meta),
        ),
        patch.object(
            GitHubPublicClient,
            "list_branches",
            new=AsyncMock(return_value=[BranchInfo(name="main"), BranchInfo(name="dev")]),
        ),
        patch.object(
            GitHubPublicClient,
            "get_branch_commit_sha",
            new=AsyncMock(return_value="abc1234567890"),
        ),
    ):
        connect_resp = await client.post(
            "/api/v1/repositories/connect",
            json={"repo_url": "https://github.com/octocat/sample-repo"},
            headers=user_a,
        )
        assert connect_resp.status_code == 201
        repo_id = connect_resp.json()["repo_id"]
        assert connect_resp.json()["default_branch"] == "main"

        # User B cannot see or access User A's repository
        b_list = await client.get("/api/v1/repositories", headers=user_b)
        assert b_list.status_code == 200
        assert b_list.json()["total"] == 0

        for method, path in (
            ("GET", f"/api/v1/repositories/{repo_id}"),
            ("GET", f"/api/v1/repositories/{repo_id}/status"),
            ("GET", f"/api/v1/repositories/{repo_id}/files"),
            ("POST", f"/api/v1/repositories/{repo_id}/index"),
        ):
            resp = await client.request(method, path, headers=user_b)
            assert resp.status_code == 404

        # Switch branch as User A
        branch_resp = await client.patch(
            f"/api/v1/repositories/{repo_id}/branch",
            json={"branch": "dev"},
            headers=user_a,
        )
        assert branch_resp.status_code == 200
        assert branch_resp.json()["selected_branch"] == "dev"

    # Run ingestion directly against sample_repo fixture for User A's repo
    settings = Settings()
    ingestion = IngestionService(
        repo_repo=RepoRepository(db),  # type: ignore[arg-type]
        chunk_repo=ChunkRepository(db),  # type: ignore[arg-type]
        job_repo=JobRepository(db),  # type: ignore[arg-type]
        github_client=GitHubPublicClient(settings),
        settings=settings,
    )
    result = await ingestion.index_directory(
        repo_id=repo_id,
        job_id=None,
        root_dir=FIXTURE_REPO,
        commit_sha="commit_sha_1",
    )
    assert result["status"] == "completed"
    assert result["file_count"] == 5
    assert result["chunk_count"] > 5

    # Explorer endpoints return indexed files and source content
    files_resp = await client.get(f"/api/v1/repositories/{repo_id}/files", headers=user_a)
    assert files_resp.status_code == 200
    paths = [item["file_path"] for item in files_resp.json()]
    assert "python_app/auth.py" in paths

    content_resp = await client.get(
        f"/api/v1/repositories/{repo_id}/files/content",
        params={"path": "python_app/auth.py"},
        headers=user_a,
    )
    assert content_resp.status_code == 200
    payload = content_resp.json()
    assert payload["commit_sha"] == "commit_sha_1"
    assert "class AuthManager" in payload["content"]
    assert any(chunk["symbol_name"] == "AuthManager" for chunk in payload["chunks"])


async def test_incremental_indexing_reuses_unchanged_files_across_commits(tmp_path: Path) -> None:
    """Re-indexing a new commit reuses chunks for unchanged files without mixing commits."""
    db = InMemoryDatabase()
    settings = Settings()
    repo_repo = RepoRepository(db)  # type: ignore[arg-type]
    chunk_repo = ChunkRepository(db)  # type: ignore[arg-type]
    job_repo = JobRepository(db)  # type: ignore[arg-type]

    repo_doc = await repo_repo.create_repository(
        owner_id="owner-1",
        repo_name="sample",
        full_name="octocat/sample",
        description=None,
        default_branch="main",
        selected_branch="main",
    )
    repo_id = str(repo_doc["repoId"])

    work_repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, work_repo)

    service = IngestionService(
        repo_repo=repo_repo,
        chunk_repo=chunk_repo,
        job_repo=job_repo,
        github_client=GitHubPublicClient(settings),
        settings=settings,
    )

    first = await service.index_directory(
        repo_id=repo_id,
        job_id=None,
        root_dir=work_repo,
        commit_sha="sha_v1",
    )
    assert first["parsed_files"] == 5
    assert first["reused_files"] == 0

    # Modify only one file, keep the other 4 unchanged
    (work_repo / "web" / "helper.js").write_text(
        "export function formatError(err) { return `ERR: ${err}`; }\n",
        encoding="utf-8",
    )

    second = await service.index_directory(
        repo_id=repo_id,
        job_id=None,
        root_dir=work_repo,
        commit_sha="sha_v2",
        previous_commit_sha="sha_v1",
    )
    assert second["parsed_files"] == 1
    assert second["reused_files"] == 4

    v1_chunks = await chunk_repo.get_chunks_by_commit(repo_id, "sha_v1")
    v2_chunks = await chunk_repo.get_chunks_by_commit(repo_id, "sha_v2")
    assert all(c["commitSha"] == "sha_v1" for c in v1_chunks)
    assert all(c["commitSha"] == "sha_v2" for c in v2_chunks)


async def test_ingestion_stores_readme_and_manifests_in_file_metadata(tmp_path: Path) -> None:
    """Indexing persists README and manifest contents in file_metadata."""
    db = InMemoryDatabase()
    settings = Settings()
    repo_repo = RepoRepository(db)  # type: ignore[arg-type]
    chunk_repo = ChunkRepository(db)  # type: ignore[arg-type]
    job_repo = JobRepository(db)  # type: ignore[arg-type]

    repo_doc = await repo_repo.create_repository(
        owner_id="owner-1",
        repo_name="demo",
        full_name="octocat/demo",
        description=None,
        default_branch="main",
        selected_branch="main",
    )
    repo_id = str(repo_doc["repoId"])

    (tmp_path / "README.md").write_text("# Demo\nLine two\n", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("fastapi==0.115.0\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("def hello() -> str:\n    return 'hi'\n", encoding="utf-8")

    service = IngestionService(
        repo_repo=repo_repo,
        chunk_repo=chunk_repo,
        job_repo=job_repo,
        github_client=GitHubPublicClient(settings),
        settings=settings,
    )
    summary = await service.index_directory(
        repo_id=repo_id,
        job_id=None,
        root_dir=tmp_path,
        commit_sha="sha_docs",
    )
    assert summary["file_count"] == 3

    file_map = await chunk_repo.get_file_metadata_map(repo_id, "sha_docs")
    assert file_map["README.md"]["fileKind"] == "readme"
    assert "# Demo" in file_map["README.md"]["content"]
    assert file_map["requirements.txt"]["fileKind"] == "manifest"
    assert file_map["main.py"]["fileKind"] == "source"


async def test_ingestion_completes_when_embeddings_hit_rate_limit(tmp_path: Path) -> None:
    """Rate limits during embedding still persist all parsed files and chunks cleanly."""
    from app.core.exceptions import ExternalServiceError
    from app.embeddings.provider import EmbeddingProvider

    class FlakyRateLimitEmbedder(EmbeddingProvider):
        provider_name = "gemini"
        model_name = "gemini-embedding-001"
        calls = 0

        @property
        def is_configured(self) -> bool:
            return True

        async def embed_texts(self, texts: list[str]) -> list[list[float]]:
            self.calls += 1
            if self.calls == 1:
                return [[0.1, 0.2] for _ in texts]
            raise ExternalServiceError(
                "Gemini API rate limit reached; retry shortly",
                status_code=503,
            )

    db = InMemoryDatabase()
    settings = Settings(embedding_batch_size=1)
    repo_repo = RepoRepository(db)  # type: ignore[arg-type]
    chunk_repo = ChunkRepository(db)  # type: ignore[arg-type]
    job_repo = JobRepository(db)  # type: ignore[arg-type]

    repo_doc = await repo_repo.create_repository(
        owner_id="owner-1",
        repo_name="tour",
        full_name="octocat/tour",
        description=None,
        default_branch="main",
        selected_branch="main",
    )
    repo_id = str(repo_doc["repoId"])

    (tmp_path / "a.py").write_text("def first() -> int:\n    return 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def second() -> int:\n    return 2\n", encoding="utf-8")

    service = IngestionService(
        repo_repo=repo_repo,
        chunk_repo=chunk_repo,
        job_repo=job_repo,
        github_client=GitHubPublicClient(settings),
        settings=settings,
        embedding_provider=FlakyRateLimitEmbedder(),
    )
    with patch("app.services.ingestion_service.asyncio.sleep", new=AsyncMock()):
        summary = await service.index_directory(
            repo_id=repo_id,
            job_id=None,
            root_dir=tmp_path,
            commit_sha="sha_rl",
        )

    assert summary["status"] == "completed"
    assert summary["file_count"] == 2
    assert summary["chunk_count"] == 2
    assert summary["embeddings_generated"] == 1
    chunks = await chunk_repo.get_chunks_by_commit(repo_id, "sha_rl")
    assert sum(1 for c in chunks if c["embedding"] is not None) == 1
