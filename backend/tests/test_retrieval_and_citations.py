"""Tests for hybrid retrieval, metadata filtering, commit isolation, and citation validation."""

from pathlib import Path

from app.core.config import Settings
from app.embeddings.provider import EmbeddingProvider
from app.github.client import GitHubPublicClient
from app.repositories.chunk_repository import ChunkRepository
from app.repositories.job_repository import JobRepository
from app.repositories.repo_repository import RepoRepository
from app.retrieval.citation_validator import validate_citations
from app.retrieval.hybrid_retriever import HybridRetriever
from app.schemas.chat import RetrievalFilters
from app.services.ingestion_service import IngestionService

from tests.in_memory_db import InMemoryDatabase

FIXTURE_REPO = Path(__file__).parent / "fixtures" / "sample_repo"


class DeterministicTestEmbedder(EmbeddingProvider):
    """Deterministic local embedder for testing vector + hybrid retrieval ranking."""

    def __init__(self) -> None:
        self.provider_name = "test"
        self.model_name = "deterministic-4d"

    @property
    def is_configured(self) -> bool:
        return True

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            lower = text.lower()
            vectors.append(
                [
                    1.0 if ("token" in lower or "auth" in lower or "hmac" in lower) else 0.1,
                    1.0 if ("apiclient" in lower or "fetch" in lower) else 0.1,
                    1.0 if ("queue" in lower or "worker" in lower) else 0.1,
                    1.0 if ("order" in lower or "java" in lower) else 0.1,
                ]
            )
        return vectors


async def _index_sample_repo(
    db: InMemoryDatabase,
    *,
    repo_id: str,
    commit_sha: str,
) -> tuple[ChunkRepository, dict[str, dict[str, object]]]:
    settings = Settings()
    repo_repo = RepoRepository(db)  # type: ignore[arg-type]
    chunk_repo = ChunkRepository(db)  # type: ignore[arg-type]
    job_repo = JobRepository(db)  # type: ignore[arg-type]

    if await repo_repo.get_by_id_internal(repo_id) is None:
        await repo_repo._col.insert_one(
            {
                "repoId": repo_id,
                "ownerId": "owner-1",
                "repoName": "sample_repo",
                "fullName": "octocat/sample_repo",
                "defaultBranch": "main",
                "selectedBranch": "main",
                "currentCommitSha": None,
                "indexingStatus": "pending",
                "languages": {},
            }
        )

    service = IngestionService(
        repo_repo=repo_repo,
        chunk_repo=chunk_repo,
        job_repo=job_repo,
        github_client=GitHubPublicClient(settings),
        settings=settings,
        embedding_provider=DeterministicTestEmbedder(),
    )
    await service.index_directory(
        repo_id=repo_id,
        job_id=None,
        root_dir=FIXTURE_REPO,
        commit_sha=commit_sha,
    )
    file_map = await chunk_repo.get_file_metadata_map(repo_id, commit_sha)
    return chunk_repo, file_map


async def test_hybrid_retrieval_ranks_relevant_chunks_and_respects_filters() -> None:
    """Hybrid retrieval returns ranked auth chunks, expands tests, and applies metadata filters."""
    db = InMemoryDatabase()
    chunk_repo, _ = await _index_sample_repo(db, repo_id="repo-1", commit_sha="sha-main")
    retriever = HybridRetriever(
        chunk_repo=chunk_repo,
        embedding_provider=DeterministicTestEmbedder(),
        settings=Settings(retrieval_top_k=5),
    )

    results = await retriever.retrieve(
        repo_id="repo-1",
        commit_sha="sha-main",
        query="How does AuthManager sign_token verify HMAC tokens?",
    )
    assert len(results) >= 1
    top_files = [chunk.file_path for chunk in results]
    assert "python_app/auth.py" in top_files
    assert any(chunk.source == "hybrid" for chunk in results)

    # Filter strictly to Java language
    java_only = await retriever.retrieve(
        repo_id="repo-1",
        commit_sha="sha-main",
        query="countItems OrderService",
        filters=RetrievalFilters(language="java"),
    )
    assert len(java_only) >= 1
    assert all(chunk.language == "java" for chunk in java_only)

    # Commit isolation: querying an unindexed commit returns zero chunks
    other_commit = await retriever.retrieve(
        repo_id="repo-1",
        commit_sha="sha-nonexistent",
        query="AuthManager sign_token",
    )
    assert other_commit == []


async def test_citation_validator_accepts_valid_refs_and_strips_hallucinations() -> None:
    """Citation validator verifies real file/line spans and rejects fabricated paths or lines."""
    db = InMemoryDatabase()
    chunk_repo, file_map = await _index_sample_repo(db, repo_id="repo-1", commit_sha="sha-main")
    retriever = HybridRetriever(
        chunk_repo=chunk_repo,
        embedding_provider=DeterministicTestEmbedder(),
        settings=Settings(retrieval_top_k=4),
    )
    chunks = await retriever.retrieve(
        repo_id="repo-1",
        commit_sha="sha-main",
        query="sign_token AuthManager",
    )

    auth_chunk = next(c for c in chunks if c.file_path == "python_app/auth.py")
    cit_ref = f"[{auth_chunk.file_path}:{auth_chunk.start_line}-{auth_chunk.end_line}]"
    raw_answer = (
        f"Tokens are signed in {cit_ref}. "
        "Also fabricated [nonexistent/secret.py:1-10] and out of bounds "
        "[python_app/auth.py:999-1050]."
    )

    validated = validate_citations(
        answer_text=raw_answer,
        file_metadata_map=file_map,
        retrieved_chunks=chunks,
    )

    assert len(validated.citations) == 1
    cit = validated.citations[0]
    assert cit.file_path == "python_app/auth.py"
    assert cit.start_line == auth_chunk.start_line
    assert cit.end_line == auth_chunk.end_line
    assert cit.verified is True
    assert cit.snippet is not None
    assert validated.rejected_count == 2
    assert "[unverified:nonexistent/secret.py]" in validated.answer
    assert "[unverified:python_app/auth.py:999-1050]" in validated.answer


async def test_retriever_falls_back_to_commit_chunks_when_keywords_dont_match() -> None:
    """When keyword search matches no tokens on a real commit, return representative chunks."""
    class _UnconfiguredEmbedder(DeterministicTestEmbedder):
        @property
        def is_configured(self) -> bool:
            return False

    db = InMemoryDatabase()
    chunk_repo, _ = await _index_sample_repo(db, repo_id="repo-1", commit_sha="sha-main")
    retriever = HybridRetriever(
        chunk_repo=chunk_repo,
        embedding_provider=_UnconfiguredEmbedder(),
        settings=Settings(retrieval_top_k=4),
    )

    chunks = await retriever.retrieve(
        repo_id="repo-1",
        commit_sha="sha-main",
        query="completely_unmatched_phrase_xyz",
    )
    assert len(chunks) >= 1
    assert all(c.file_path for c in chunks)

    # Unindexed commit still strictly returns empty list
    empty = await retriever.retrieve(
        repo_id="repo-1",
        commit_sha="sha-missing",
        query="completely_unmatched_phrase_xyz",
    )
    assert empty == []
