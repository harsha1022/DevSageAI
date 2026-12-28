"""Regression tests for index coverage, search ranking, citations, and recovery from failures."""

import io
import tarfile
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from app.chunker.code_chunker import CodeChunkData, build_code_chunks
from app.core.config import Settings
from app.core.exceptions import ExternalServiceError
from app.embeddings.provider import EmbeddingProvider
from app.github.client import GitHubPublicClient, _safe_extract_tarball
from app.ingestion.discovery import DiscoveredFile, compute_sha256
from app.parser.ast_parser import parse_source_file
from app.prompts.rag_prompts import build_rag_messages
from app.repositories.chunk_repository import ChunkRepository
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.job_repository import JobRepository
from app.repositories.repo_repository import RepoRepository
from app.retrieval.citation_validator import extract_cited_paths, normalize_citations
from app.retrieval.hybrid_retriever import HybridRetriever
from app.schemas.chat import ChatRequest, RetrievedChunk
from app.services.chat_service import ChatService
from app.services.ingestion_service import IngestionService
from app.services.llm_provider import LLMMessage, _openai_payload, get_llm_provider

from tests.in_memory_db import InMemoryDatabase
from tests.test_retrieval_and_citations import DeterministicTestEmbedder


def _chunks(path: str, language: str, content: str, *, max_lines: int = 120) -> list[CodeChunkData]:
    discovered = DiscoveredFile(
        file_path=path,
        language=language,
        content=content,
        content_hash=compute_sha256(content),
        line_count=len(content.splitlines()),
        is_test=False,
    )
    parsed = parse_source_file(language=language, file_path=path, content=content)
    return build_code_chunks(discovered=discovered, parsed=parsed, max_chunk_lines=max_lines)


def test_assigned_functions_and_module_level_code_are_searchable() -> None:
    """Express-style assignments, routes, and wrapped components all end up in a chunk."""
    source = """const express = require('express');
const app = express();

/** Send a response. */
res.send = function send(body) {
  return body;
};

module.exports = function create() {
  return app;
};

app.get('/users', (req, res) => res.json(listUsers()));

const Row = memo(({ id }) => {
  return id;
});

const names = users.map((user) => user.name);
"""
    chunks = _chunks("lib/app.js", "javascript", source)
    by_name = {chunk.symbol_name: chunk for chunk in chunks}

    assert by_name["res.send"].symbol_type == "function"
    assert by_name["res.send"].content.startswith("/** Send a response. */")
    assert by_name["res.send"].start_line == 4
    assert "module.exports" in by_name
    assert by_name["Row"].symbol_type == "function"
    assert "names" not in by_name

    module_text = "\n".join(c.content for c in chunks if c.symbol_type == "module")
    assert "app.get('/users'" in module_text
    assert "users.map" in module_text


def test_module_chunks_keep_exact_line_numbers() -> None:
    """Each chunk's content equals the source lines that it claims to hold."""
    source = "import os\n\nLIMIT = 100\nRETRIES = 3\n\n\ndef run() -> int:\n    return LIMIT\n\n\n"
    source += "if __name__ == '__main__':\n    run()\n"
    lines = source.splitlines()
    chunks = _chunks("job.py", "python", source)
    assert {c.symbol_type for c in chunks} == {"module", "function"}
    assert any("LIMIT = 100" in c.content for c in chunks)
    assert any("__main__" in c.content for c in chunks)
    for chunk in chunks:
        assert chunk.content == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])


def test_large_class_does_not_repeat_its_methods() -> None:
    """An oversized class is stored once: its header plus one chunk for each method."""
    methods = "".join(
        f"    def step_{i}(self) -> int:\n        value = {i}\n        return value\n\n"
        for i in range(10)
    )
    source = f'class Pipeline:\n    """Runs steps."""\n\n    retries = 3\n\n{methods}'
    chunks = _chunks("pipeline.py", "python", source, max_lines=20)
    assert sum("value = 4\n" in c.content for c in chunks) == 1
    header = next(c for c in chunks if c.symbol_name == "Pipeline")
    assert "retries = 3" in header.content


def test_citation_variants_are_normalized() -> None:
    """Grouped, L-prefixed, and framework-style paths become plain citations."""
    assert normalize_citations("See [a/b.py:1-5, c.ts:7].") == "See [a/b.py:1-5] [c.ts:7]."
    assert normalize_citations("[a.py:1-5, 9-12]") == "[a.py:1-5] [a.py:9-12]"
    assert normalize_citations("[a.py:L3-L8]") == "[a.py:3-8]"
    assert normalize_citations("items[0] and [note: 5]") == "items[0] and [note: 5]"
    assert extract_cited_paths("[app/(shop)/[id]/page.tsx:2-4] [Dockerfile:1]") == {
        "app/(shop)/[id]/page.tsx",
        "Dockerfile",
    }


def _retrieved(name: str, content: str, start_line: int = 1) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=name,
        file_path=f"{name}.py",
        language="python",
        symbol_name=name,
        symbol_type="function",
        start_line=start_line,
        end_line=start_line + len(content.splitlines()) - 1,
        content=content,
        score=1.0,
        source="keyword",
    )


def test_prompt_numbers_lines_and_skips_only_oversized_chunks() -> None:
    """The model sees real line numbers, and one huge chunk does not drop the ones after it."""
    messages = build_rag_messages(
        repo_full_name="o/r",
        commit_sha="abc1234",
        question="q",
        chunks=[
            _retrieved("first", "def first():\n    pass", start_line=41),
            _retrieved("huge", "x" * 5000),
            _retrieved("last", "def last():\n    pass"),
        ],
        history=[],
        max_context_chars=1500,
    )
    prompt = messages[-1].content
    assert "41| def first():\n42|     pass" in prompt
    assert 'file="huge.py"' not in prompt
    assert 'file="last.py"' in prompt


def _service(db: InMemoryDatabase, embedder: EmbeddingProvider) -> IngestionService:
    settings = Settings()
    return IngestionService(
        repo_repo=RepoRepository(db),  # type: ignore[arg-type]
        chunk_repo=ChunkRepository(db),  # type: ignore[arg-type]
        job_repo=JobRepository(db),  # type: ignore[arg-type]
        github_client=GitHubPublicClient(settings),
        settings=settings,
        embedding_provider=embedder,
    )


async def _create_repo(db: InMemoryDatabase) -> str:
    doc = await RepoRepository(db).create_repository(  # type: ignore[arg-type]
        owner_id="owner-1",
        repo_name="demo",
        full_name="octocat/demo",
        description=None,
        default_branch="main",
        selected_branch="main",
    )
    return str(doc["repoId"])


class _SwitchableEmbedder(DeterministicTestEmbedder):
    """Embedder whose failures can be switched on and off."""

    def __init__(self) -> None:
        super().__init__()
        self.error: ExternalServiceError | None = None

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if self.error is not None:
            raise self.error
        return await super().embed_texts(texts)


async def test_reindexing_same_commit_fills_in_missing_embeddings(tmp_path: Path) -> None:
    """After an embedding outage, indexing again embeds the reused chunks instead of skipping."""
    (tmp_path / "a.py").write_text("def first() -> int:\n    return 1\n", encoding="utf-8")
    db = InMemoryDatabase()
    repo_id = await _create_repo(db)
    embedder = _SwitchableEmbedder()
    embedder.error = ExternalServiceError("authentication failed", status_code=502)
    service = _service(db, embedder)
    await service.index_directory(
        repo_id=repo_id, job_id=None, root_dir=tmp_path, commit_sha="sha1"
    )
    assert db["code_chunks"].docs[0]["embedding"] is None

    embedder.error = None
    job = await JobRepository(db).create_job(  # type: ignore[arg-type]
        user_id="owner-1", repo_id=repo_id, job_type="repo_index"
    )
    with (
        patch.object(
            GitHubPublicClient, "get_branch_commit_sha", new=AsyncMock(return_value="sha1")
        ),
        patch.object(
            GitHubPublicClient,
            "download_and_extract_tarball",
            new=AsyncMock(return_value=tmp_path),
        ) as download,
    ):
        first = await service.run_github_index_job(
            repo_id=repo_id, job_id=job["jobId"], branch="main"
        )
        assert first["reused_files"] == 1
        assert first["embeddings_generated"] == 1
        assert db["code_chunks"].docs[0]["embedding"] is not None

        # Now that the index is complete, the same commit is not downloaded again
        await service.run_github_index_job(repo_id=repo_id, job_id=job["jobId"], branch="main")
        assert download.await_count == 1


async def test_rate_limited_batch_is_retried_and_old_commit_is_removed(tmp_path: Path) -> None:
    """A temporary rate limit loses no vectors, and a superseded commit leaves nothing behind."""
    (tmp_path / "a.py").write_text("def first() -> int:\n    return 1\n", encoding="utf-8")
    db = InMemoryDatabase()
    repo_id = await _create_repo(db)
    embedder = _SwitchableEmbedder()
    service = _service(db, embedder)
    await service.index_directory(
        repo_id=repo_id, job_id=None, root_dir=tmp_path, commit_sha="old"
    )
    (tmp_path / "a.py").write_text("def second() -> int:\n    return 2\n", encoding="utf-8")
    embedder.error = ExternalServiceError("rate limit", status_code=503)

    async def _recover(_seconds: float) -> None:
        embedder.error = None

    with patch("app.services.ingestion_service.asyncio.sleep", new=_recover):
        summary = await service.index_directory(
            repo_id=repo_id,
            job_id=None,
            root_dir=tmp_path,
            commit_sha="new",
            previous_commit_sha="old",
        )
    assert summary["embeddings_generated"] == summary["chunk_count"] == 1
    assert {d["commitSha"] for d in db["code_chunks"].docs} == {"new"}
    assert {d["commitSha"] for d in db["file_metadata"].docs} == {"new"}


async def test_keyword_search_prefers_rare_words_and_whole_short_words(tmp_path: Path) -> None:
    """`ip` does not match `description`, and word endings do not prevent a match."""
    (tmp_path / "net.py").write_text(
        "def client_ip(request):\n    return request.remote\n\n\n"
        "def describe(item):\n    description = item.description\n    return description\n\n\n"
        "def sign_cookie(value):\n    return value\n",
        encoding="utf-8",
    )
    db = InMemoryDatabase()
    repo_id = await _create_repo(db)
    settings = Settings(openai_api_key=None)
    service = _service(db, _SwitchableEmbedder())
    await service.index_directory(repo_id=repo_id, job_id=None, root_dir=tmp_path, commit_sha="c")

    from app.embeddings.provider import get_embedding_provider

    retriever = HybridRetriever(
        chunk_repo=ChunkRepository(db),  # type: ignore[arg-type]
        embedding_provider=get_embedding_provider(settings),
        settings=settings,
    )
    ip_hits = await retriever.retrieve(repo_id=repo_id, commit_sha="c", query="Where is the ip?")
    assert [c.symbol_name for c in ip_hits if c.source == "keyword"] == ["client_ip"]
    signed = await retriever.retrieve(
        repo_id=repo_id, commit_sha="c", query="How are cookies signed?"
    )
    assert signed[0].symbol_name == "sign_cookie"


async def test_restart_releases_repositories_stuck_in_indexing() -> None:
    """Jobs interrupted by a restart are marked failed, so indexing can be started again."""
    db = InMemoryDatabase()
    repo_id = await _create_repo(db)
    repos = RepoRepository(db)  # type: ignore[arg-type]
    jobs = JobRepository(db)  # type: ignore[arg-type]
    await repos.update_internal(repo_id, {"indexingStatus": "indexing"})
    await jobs.create_job(user_id="owner-1", repo_id=repo_id, job_type="repo_index")

    await repos.fail_interrupted_indexing()
    await jobs.fail_unfinished_jobs("restarted")

    repo = await repos.get_by_id_internal(repo_id)
    job = await jobs.get_latest_for_repo(repo_id, "owner-1")
    assert repo is not None and repo["indexingStatus"] == "failed"
    assert job is not None and (job["status"], job["error"]) == ("failed", "restarted")


async def test_failed_answer_leaves_no_empty_conversation(tmp_path: Path) -> None:
    """A provider error is reported without adding a blank entry to the chat history."""
    (tmp_path / "a.py").write_text("def first() -> int:\n    return 1\n", encoding="utf-8")
    db = InMemoryDatabase()
    repo_id = await _create_repo(db)
    embedder = _SwitchableEmbedder()
    await _service(db, embedder).index_directory(
        repo_id=repo_id, job_id=None, root_dir=tmp_path, commit_sha="c"
    )
    settings = Settings(openai_api_key="sk-test", llm_max_retries=0)
    chunk_repo = ChunkRepository(db)  # type: ignore[arg-type]
    chat = ChatService(
        repo_repo=RepoRepository(db),  # type: ignore[arg-type]
        chunk_repo=chunk_repo,
        conversation_repo=ConversationRepository(db),  # type: ignore[arg-type]
        retriever=HybridRetriever(
            chunk_repo=chunk_repo, embedding_provider=embedder, settings=settings
        ),
        llm_provider=get_llm_provider(settings),
        settings=settings,
    )
    with _mock_http(lambda _request: httpx.Response(500)):
        events = [
            event
            async for event in chat.stream_answer(
                user_id="owner-1", payload=ChatRequest(repo_id=repo_id, message="first?")
            )
        ]
    assert "event: error" in events[-1]
    assert await chat.list_conversations(user_id="owner-1") == []


def _mock_http(
    handler: Callable[[httpx.Request], httpx.Response],
) -> AbstractContextManager[object]:
    real_client = httpx.AsyncClient

    def _client(**kwargs: object) -> httpx.AsyncClient:
        return real_client(transport=httpx.MockTransport(handler))

    return patch("app.core.http_utils.httpx.AsyncClient", side_effect=_client)


async def test_stream_retries_before_the_first_token() -> None:
    """A 503 at the start of a stream is retried and no text is lost or repeated."""
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503)
        body = 'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\ndata: [DONE]\n\n'
        return httpx.Response(200, text=body)

    llm = get_llm_provider(Settings(openai_api_key="sk-test"))
    with (
        _mock_http(handler),
        patch("app.core.http_utils.asyncio.sleep", new=AsyncMock()),
    ):
        parts = [part async for part in llm.stream([LLMMessage(role="user", content="hi")])]
    assert parts == ["Hello"]
    assert calls == 2


@pytest.mark.parametrize(
    ("model", "present", "absent"),
    [
        ("gpt-4o-mini", {"temperature", "max_tokens"}, {"max_completion_tokens"}),
        ("gpt-6-luna", {"reasoning_effort", "max_completion_tokens"}, {"max_tokens"}),
        ("gpt-6.1-sol", {"max_completion_tokens"}, {"temperature", "max_tokens"}),
        ("llama3.3", {"temperature", "max_tokens"}, {"reasoning_effort"}),
    ],
)
def test_openai_payload_matches_model(model: str, present: set[str], absent: set[str]) -> None:
    """Newer models reject parameters that older and self-hosted models need."""
    payload = _openai_payload(
        model,
        [LLMMessage(role="user", content="hi")],
        temperature=0.1,
        max_tokens=100,
        stream=False,
    )
    assert present <= payload.keys()
    assert not absent & payload.keys()


def test_archive_extraction_skips_files_that_are_never_indexed(tmp_path: Path) -> None:
    """Images, vendored folders, and oversized files are not written to disk."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, size in (
            ("repo-sha/app.py", 10),
            ("repo-sha/logo.png", 10),
            ("repo-sha/node_modules/x/index.js", 10),
            ("repo-sha/big.py", 500),
        ):
            info = tarfile.TarInfo(name=name)
            info.size = size
            tar.addfile(info, io.BytesIO(b"x" * size))
    buf.seek(0)
    root = _safe_extract_tarball(buf, tmp_path, max_file_bytes=100)
    assert [p.name for p in root.rglob("*") if p.is_file()] == ["app.py"]
    assert root.name == "repo-sha"
