"""Repository ingestion pipeline orchestrating discovery, AST parsing, chunking, and storage."""

import asyncio
import tempfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.chunker.code_chunker import build_code_chunks
from app.core.config import Settings
from app.core.exceptions import DevSageError, ExternalServiceError
from app.core.logging import get_logger
from app.embeddings.provider import EmbeddingProvider, get_embedding_provider
from app.github.client import GitHubPublicClient, parse_github_repo_url
from app.ingestion.discovery import DiscoveredFile, discover_source_files
from app.parser.ast_parser import ParsedFile, parse_source_file
from app.repositories.chunk_repository import ChunkRepository
from app.repositories.job_repository import JobRepository
from app.repositories.repo_repository import RepoRepository

logger = get_logger(__name__)


class IngestionService:
    """Executes repository source download, incremental AST indexing, and MongoDB storage."""

    def __init__(
        self,
        *,
        repo_repo: RepoRepository,
        chunk_repo: ChunkRepository,
        job_repo: JobRepository,
        github_client: GitHubPublicClient,
        settings: Settings,
        embedding_provider: EmbeddingProvider | None = None,
    ) -> None:
        self._repo_repo = repo_repo
        self._chunk_repo = chunk_repo
        self._job_repo = job_repo
        self._github = github_client
        self._settings = settings
        self._embedder = embedding_provider or get_embedding_provider(settings)

    async def run_github_index_job(
        self,
        *,
        repo_id: str,
        job_id: str,
        branch: str,
        force: bool = False,
    ) -> dict[str, Any]:
        """Download a GitHub branch archive and run incremental indexing."""
        repo_doc = await self._repo_repo.get_by_id_internal(repo_id)
        if repo_doc is None:
            await self._job_repo.update_job(
                job_id,
                status="failed",
                progress=100,
                message="Repository not found",
                error="Repository no longer exists",
            )
            return {"status": "failed"}

        try:
            await self._repo_repo.update_internal(repo_id, {"indexingStatus": "indexing"})
            await self._job_repo.update_job(
                job_id,
                status="running",
                progress=10,
                message=f"Resolving commit SHA for branch '{branch}'",
            )

            owner, repo_name = parse_github_repo_url(str(repo_doc["fullName"]))
            commit_sha = await self._github.get_branch_commit_sha(owner, repo_name, branch)

            prev_sha = repo_doc.get("currentCommitSha")
            if (
                not force
                and prev_sha == commit_sha
                and repo_doc.get("indexingStatus") == "ready"
            ):
                existing_files = await self._chunk_repo.get_file_metadata_map(repo_id, commit_sha)
                if existing_files:
                    await self._repo_repo.update_internal(repo_id, {"indexingStatus": "ready"})
                    await self._job_repo.update_job(
                        job_id,
                        status="completed",
                        progress=100,
                        message=f"Already indexed at commit {commit_sha[:7]}",
                    )
                    return {
                        "status": "completed",
                        "commit_sha": commit_sha,
                        "reused": len(existing_files),
                    }

            await self._job_repo.update_job(
                job_id,
                status="running",
                progress=25,
                message=f"Downloading archive for {owner}/{repo_name}@{commit_sha[:7]}",
            )

            with tempfile.TemporaryDirectory(prefix="devsage_repo_") as tmp_dir:
                extracted_root = await self._github.download_and_extract_tarball(
                    owner,
                    repo_name,
                    commit_sha,
                    Path(tmp_dir),
                )
                return await self.index_directory(
                    repo_id=repo_id,
                    job_id=job_id,
                    root_dir=extracted_root,
                    commit_sha=commit_sha,
                    previous_commit_sha=prev_sha if isinstance(prev_sha, str) else None,
                    force=force,
                )
        except DevSageError as exc:
            logger.warning("Indexing failed for repo=%s: %s", repo_id, exc.message)
            await self._repo_repo.update_internal(repo_id, {"indexingStatus": "failed"})
            await self._job_repo.update_job(
                job_id,
                status="failed",
                progress=100,
                message="Indexing failed",
                error=exc.message,
            )
            return {"status": "failed", "error": exc.message}
        except Exception as exc:
            logger.exception("Unexpected indexing failure for repo=%s", repo_id)
            err_msg = f"Unexpected indexing error: {type(exc).__name__}"
            await self._repo_repo.update_internal(repo_id, {"indexingStatus": "failed"})
            await self._job_repo.update_job(
                job_id,
                status="failed",
                progress=100,
                message="Indexing failed",
                error=err_msg,
            )
            return {"status": "failed", "error": err_msg}

    async def index_directory(
        self,
        *,
        repo_id: str,
        job_id: str | None,
        root_dir: Path,
        commit_sha: str,
        previous_commit_sha: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Run file discovery, incremental AST parsing, chunking, and MongoDB persistence."""
        if job_id:
            await self._job_repo.update_job(
                job_id,
                status="running",
                progress=45,
                message="Discovering source files and scanning for excluded secrets",
            )

        discovered_files, discovery_stats = discover_source_files(
            root_dir,
            max_file_bytes=self._settings.max_file_bytes,
        )

        prev_files: dict[str, dict[str, Any]] = {}
        prev_chunks_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if not force and previous_commit_sha:
            prev_files = await self._chunk_repo.get_file_metadata_map(repo_id, previous_commit_sha)
            if prev_files:
                existing_chunks = await self._chunk_repo.get_chunks_by_commit(
                    repo_id,
                    previous_commit_sha,
                )
                for chunk in existing_chunks:
                    prev_chunks_by_file[str(chunk["filePath"])].append(chunk)

        if job_id:
            await self._job_repo.update_job(
                job_id,
                status="running",
                progress=65,
                message=f"Parsing {len(discovered_files)} supported source files with Tree-sitter",
            )

        now = datetime.now(UTC)
        file_docs: list[dict[str, Any]] = []
        chunk_docs: list[dict[str, Any]] = []
        newly_parsed_docs: list[dict[str, Any]] = []
        language_counts: Counter[str] = Counter()
        parsed_count = 0
        reused_count = 0

        for item in discovered_files:
            if item.file_kind == "source":
                language_counts[item.language] += 1
            prev_file = prev_files.get(item.file_path)

            if (
                not force
                and prev_file is not None
                and prev_file.get("contentHash") == item.content_hash
                and item.file_path in prev_chunks_by_file
            ):
                reused_count += 1
                file_docs.append(
                    _build_file_doc(
                        repo_id=repo_id,
                        commit_sha=commit_sha,
                        item=item,
                        imports=list(prev_file.get("imports", [])),
                        symbols=list(prev_file.get("symbols", [])),
                        indexed_at=now,
                    )
                )
                for prev_chunk in prev_chunks_by_file[item.file_path]:
                    cloned = dict(prev_chunk)
                    cloned.pop("_id", None)
                    cloned["chunkId"] = str(uuid4())
                    cloned["commitSha"] = commit_sha
                    cloned["createdAt"] = now
                    chunk_docs.append(cloned)
                continue

            parsed_count += 1
            if item.file_kind == "source":
                parsed = parse_source_file(
                    language=item.language,
                    file_path=item.file_path,
                    content=item.content,
                )
            else:
                parsed = ParsedFile(imports=[], symbols=[])
            chunks = build_code_chunks(
                discovered=item,
                parsed=parsed,
                max_chunk_lines=self._settings.max_chunk_lines,
                max_chunk_chars=self._settings.max_chunk_chars,
                overlap_lines=self._settings.chunk_overlap_lines,
            )
            symbol_summaries = [
                {
                    "name": sym.symbol_name,
                    "symbolType": sym.symbol_type,
                    "parentSymbol": sym.parent_symbol,
                    "startLine": sym.start_line,
                    "endLine": sym.end_line,
                }
                for sym in parsed.symbols
            ]
            file_docs.append(
                _build_file_doc(
                    repo_id=repo_id,
                    commit_sha=commit_sha,
                    item=item,
                    imports=parsed.imports,
                    symbols=symbol_summaries,
                    indexed_at=now,
                )
            )
            for parsed_chunk in chunks:
                doc: dict[str, Any] = {
                    "chunkId": parsed_chunk.chunk_id,
                    "repoId": repo_id,
                    "commitSha": commit_sha,
                    "filePath": parsed_chunk.file_path,
                    "language": parsed_chunk.language,
                    "symbolName": parsed_chunk.symbol_name,
                    "symbolType": parsed_chunk.symbol_type,
                    "parentSymbol": parsed_chunk.parent_symbol,
                    "startLine": parsed_chunk.start_line,
                    "endLine": parsed_chunk.end_line,
                    "content": parsed_chunk.content,
                    "imports": parsed_chunk.imports,
                    "embedding": None,
                    "contentHash": parsed_chunk.content_hash,
                    "isTest": parsed_chunk.is_test,
                    "createdAt": now,
                }
                newly_parsed_docs.append(doc)
                chunk_docs.append(doc)

        embeddings_generated = 0
        embedding_warning: str | None = None
        if newly_parsed_docs and self._embedder.is_configured:
            if job_id:
                await self._job_repo.update_job(
                    job_id,
                    status="running",
                    progress=78,
                    message=f"Generating embeddings for {len(newly_parsed_docs)} chunks",
                )
            batch_size = max(1, self._settings.embedding_batch_size)
            for start in range(0, len(newly_parsed_docs), batch_size):
                batch_docs = newly_parsed_docs[start : start + batch_size]
                embed_inputs = [
                    f"{d['filePath']} | {d['symbolType']} {d['symbolName']}\n{d['content']}"
                    for d in batch_docs
                ]
                try:
                    vectors = await self._embedder.embed_texts(embed_inputs)
                except ExternalServiceError as exc:
                    embedding_warning = exc.message
                    logger.warning(
                        "Embeddings skipped/stopped for repo=%s after %d/%d chunks (%s); "
                        "saving parsed files and chunks for keyword search",
                        repo_id,
                        embeddings_generated,
                        len(newly_parsed_docs),
                        exc.message,
                    )
                    break
                for doc, vector in zip(batch_docs, vectors, strict=True):
                    doc["embedding"] = vector
                embeddings_generated += len(vectors)
                if start + batch_size < len(newly_parsed_docs):
                    await asyncio.sleep(1.0)

        if job_id:
            await self._job_repo.update_job(
                job_id,
                status="running",
                progress=88,
                message=f"Storing {len(chunk_docs)} code chunks in MongoDB",
            )

        await self._chunk_repo.replace_commit_index(
            repo_id=repo_id,
            commit_sha=commit_sha,
            file_docs=file_docs,
            chunk_docs=chunk_docs,
        )

        await self._repo_repo.update_internal(
            repo_id,
            {
                "currentCommitSha": commit_sha,
                "indexingStatus": "ready",
                "languages": dict(language_counts),
                "fileCount": len(file_docs),
                "chunkCount": len(chunk_docs),
                "lastIndexedAt": now,
            },
        )

        summary = (
            f"Indexed {len(file_docs)} files ({parsed_count} parsed, {reused_count} reused) "
            f"into {len(chunk_docs)} chunks"
        )
        if embedding_warning:
            summary += (
                f" ({embeddings_generated} embedded; remaining use keyword search — "
                f"{embedding_warning})"
            )
        if job_id:
            await self._job_repo.update_job(
                job_id,
                status="completed",
                progress=100,
                message=summary,
            )

        logger.info(
            "Repo %s indexed at %s: files=%d chunks=%d excluded=%s",
            repo_id,
            commit_sha[:7],
            len(file_docs),
            len(chunk_docs),
            discovery_stats,
        )
        return {
            "status": "completed",
            "commit_sha": commit_sha,
            "file_count": len(file_docs),
            "chunk_count": len(chunk_docs),
            "parsed_files": parsed_count,
            "reused_files": reused_count,
            "embeddings_generated": embeddings_generated,
            "excluded": discovery_stats,
        }


def _build_file_doc(
    *,
    repo_id: str,
    commit_sha: str,
    item: DiscoveredFile,
    imports: list[str],
    symbols: list[dict[str, Any]],
    indexed_at: datetime,
) -> dict[str, Any]:
    return {
        "repoId": repo_id,
        "commitSha": commit_sha,
        "filePath": item.file_path,
        "language": item.language,
        "lineCount": item.line_count,
        "contentHash": item.content_hash,
        "imports": imports,
        "symbols": symbols,
        "content": item.content,
        "fileKind": item.file_kind,
        "isTest": item.is_test,
        "lastIndexed": indexed_at,
    }
