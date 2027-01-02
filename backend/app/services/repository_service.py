"""Business logic for connecting, browsing, and indexing GitHub repositories."""

from typing import Any

from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.github.client import GitHubPublicClient, parse_github_repo_url
from app.repositories.chunk_repository import ChunkRepository
from app.repositories.job_repository import JobRepository
from app.repositories.repo_repository import RepoRepository
from app.schemas.repository import (
    BranchInfo,
    CodeChunkResponse,
    ConnectRepositoryRequest,
    FileContentResponse,
    FileMetadataResponse,
    FileSymbolSummary,
    JobStatusResponse,
    RepositoryListResponse,
    RepositoryResponse,
    RepositoryStatusResponse,
)


def to_repository_response(doc: dict[str, Any]) -> RepositoryResponse:
    """Map a MongoDB repository document into a response schema."""
    return RepositoryResponse(
        repo_id=str(doc["repoId"]),
        owner_id=str(doc["ownerId"]),
        repo_name=str(doc["repoName"]),
        full_name=str(doc["fullName"]),
        description=doc.get("description"),
        provider=doc.get("provider", "github_public"),
        default_branch=str(doc["defaultBranch"]),
        selected_branch=str(doc["selectedBranch"]),
        current_commit_sha=doc.get("currentCommitSha"),
        indexing_status=doc["indexingStatus"],
        languages=dict(doc.get("languages", {})),
        file_count=int(doc.get("fileCount", 0)),
        chunk_count=int(doc.get("chunkCount", 0)),
        last_indexed_at=doc.get("lastIndexedAt"),
        created_at=doc["createdAt"],
    )


def to_job_response(doc: dict[str, Any]) -> JobStatusResponse:
    """Map a MongoDB job document into a response schema."""
    return JobStatusResponse(
        job_id=str(doc["jobId"]),
        repo_id=str(doc["repoId"]),
        job_type=str(doc["jobType"]),
        status=doc["status"],
        progress=int(doc.get("progress", 0)),
        message=str(doc.get("message", "")),
        error=doc.get("error"),
        created_at=doc["createdAt"],
        updated_at=doc["updatedAt"],
    )


def _to_symbol_summary(raw: dict[str, Any]) -> FileSymbolSummary:
    return FileSymbolSummary(
        name=str(raw["name"]),
        symbol_type=str(raw["symbolType"]),
        parent_symbol=raw.get("parentSymbol"),
        start_line=int(raw["startLine"]),
        end_line=int(raw["endLine"]),
    )


def _to_chunk_response(doc: dict[str, Any]) -> CodeChunkResponse:
    return CodeChunkResponse(
        chunk_id=str(doc["chunkId"]),
        repo_id=str(doc["repoId"]),
        commit_sha=str(doc["commitSha"]),
        file_path=str(doc["filePath"]),
        language=str(doc["language"]),
        symbol_name=str(doc["symbolName"]),
        symbol_type=str(doc["symbolType"]),
        parent_symbol=doc.get("parentSymbol"),
        start_line=int(doc["startLine"]),
        end_line=int(doc["endLine"]),
        content=str(doc["content"]),
        imports=list(doc.get("imports", [])),
        content_hash=str(doc["contentHash"]),
        is_test=bool(doc.get("isTest", False)),
    )


class RepositoryService:
    """Owner-authorized repository management and code exploration service."""

    def __init__(
        self,
        *,
        repo_repo: RepoRepository,
        chunk_repo: ChunkRepository,
        job_repo: JobRepository,
        github_client: GitHubPublicClient,
        settings: Settings,
    ) -> None:
        self._repo_repo = repo_repo
        self._chunk_repo = chunk_repo
        self._job_repo = job_repo
        self._github = github_client
        self._settings = settings

    async def connect_repository(
        self,
        *,
        owner_id: str,
        payload: ConnectRepositoryRequest,
    ) -> RepositoryResponse:
        """Validate a public GitHub URL, fetch metadata, and store connection."""
        owner, repo_name = parse_github_repo_url(payload.repo_url)
        meta = await self._github.get_repository(owner, repo_name)
        selected_branch = payload.branch.strip() if payload.branch else meta.default_branch

        if payload.branch:
            # Verify branch exists on GitHub before saving
            await self._github.get_branch_commit_sha(owner, repo_name, selected_branch)

        doc = await self._repo_repo.create_repository(
            owner_id=owner_id,
            repo_name=meta.repo_name,
            full_name=meta.full_name,
            description=meta.description,
            default_branch=meta.default_branch,
            selected_branch=selected_branch,
        )
        return to_repository_response(doc)

    async def list_repositories(
        self,
        *,
        owner_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> RepositoryListResponse:
        """List repositories belonging to `owner_id`."""
        docs, total = await self._repo_repo.list_for_owner(
            owner_id,
            page=page,
            page_size=page_size,
        )
        return RepositoryListResponse(
            items=[to_repository_response(doc) for doc in docs],
            total=total,
            page=page,
            page_size=page_size,
        )

    async def get_repository(self, *, repo_id: str, owner_id: str) -> RepositoryResponse:
        """Return repository details if owned by `owner_id`."""
        doc = await self._require_owned_repo(repo_id=repo_id, owner_id=owner_id)
        return to_repository_response(doc)

    async def list_branches(self, *, repo_id: str, owner_id: str) -> list[BranchInfo]:
        """Fetch live GitHub branches for an owned repository."""
        doc = await self._require_owned_repo(repo_id=repo_id, owner_id=owner_id)
        owner, repo_name = parse_github_repo_url(str(doc["fullName"]))
        return await self._github.list_branches(owner, repo_name)

    async def update_branch(
        self,
        *,
        repo_id: str,
        owner_id: str,
        branch: str,
    ) -> RepositoryResponse:
        """Switch the active branch after verifying it exists on GitHub."""
        doc = await self._require_owned_repo(repo_id=repo_id, owner_id=owner_id)
        owner, repo_name = parse_github_repo_url(str(doc["fullName"]))
        cleaned_branch = branch.strip()
        await self._github.get_branch_commit_sha(owner, repo_name, cleaned_branch)
        updated = await self._repo_repo.update_for_owner(
            repo_id,
            owner_id,
            {"selectedBranch": cleaned_branch},
        )
        if updated is None:
            raise NotFoundError("Repository not found")
        return to_repository_response(updated)

    async def prepare_index_job(
        self,
        *,
        repo_id: str,
        owner_id: str,
        branch: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Atomically acquire indexing lock, mark status `indexing`, and create a job."""
        doc = await self._require_owned_repo(repo_id=repo_id, owner_id=owner_id)
        if doc.get("indexingStatus") == "indexing":
            raise ConflictError("Indexing is already in progress for this repository")
        target_branch = branch.strip() if branch else str(doc["selectedBranch"])

        if branch and target_branch != doc["selectedBranch"]:
            owner, repo_name = parse_github_repo_url(str(doc["fullName"]))
            await self._github.get_branch_commit_sha(owner, repo_name, target_branch)

        locked_repo = await self._repo_repo.acquire_indexing_lock(
            repo_id,
            owner_id,
            target_branch,
        )
        if locked_repo is None:
            raise ConflictError("Indexing is already in progress for this repository")
        job_doc = await self._job_repo.create_job(
            user_id=owner_id,
            repo_id=repo_id,
            job_type="repo_index",
            message=f"Queued indexing for branch '{target_branch}'",
        )
        return locked_repo, job_doc

    async def get_status(self, *, repo_id: str, owner_id: str) -> RepositoryStatusResponse:
        """Return repository indexing status and most recent job progress."""
        doc = await self._require_owned_repo(repo_id=repo_id, owner_id=owner_id)
        latest_job = await self._job_repo.get_latest_for_repo(repo_id, owner_id)
        return RepositoryStatusResponse(
            repo_id=str(doc["repoId"]),
            indexing_status=doc["indexingStatus"],
            current_commit_sha=doc.get("currentCommitSha"),
            selected_branch=str(doc["selectedBranch"]),
            last_indexed_at=doc.get("lastIndexedAt"),
            latest_job=to_job_response(latest_job) if latest_job else None,
        )

    async def list_files(
        self,
        *,
        repo_id: str,
        owner_id: str,
        language: str | None = None,
    ) -> list[FileMetadataResponse]:
        """List indexed files for the repository's active indexed commit."""
        doc = await self._require_owned_repo(repo_id=repo_id, owner_id=owner_id)
        commit_sha = doc.get("currentCommitSha")
        if not isinstance(commit_sha, str) or not commit_sha:
            return []

        file_docs = await self._chunk_repo.list_files(
            repo_id=repo_id,
            commit_sha=commit_sha,
            language=language,
        )
        return [
            FileMetadataResponse(
                file_path=str(item["filePath"]),
                language=str(item["language"]),
                line_count=int(item["lineCount"]),
                content_hash=str(item["contentHash"]),
                imports=list(item.get("imports", [])),
                symbols=[_to_symbol_summary(sym) for sym in item.get("symbols", [])],
                file_kind=str(item.get("fileKind", "source")),
                is_test=bool(item.get("isTest", False)),
                last_indexed=item["lastIndexed"],
            )
            for item in file_docs
        ]

    async def get_file_content(
        self,
        *,
        repo_id: str,
        owner_id: str,
        file_path: str,
    ) -> FileContentResponse:
        """Return indexed source content, symbols, and chunks for a file."""
        doc = await self._require_owned_repo(repo_id=repo_id, owner_id=owner_id)
        commit_sha = doc.get("currentCommitSha")
        if not isinstance(commit_sha, str) or not commit_sha:
            raise NotFoundError("Repository has not been indexed yet")

        file_doc = await self._chunk_repo.get_file(
            repo_id=repo_id,
            commit_sha=commit_sha,
            file_path=file_path,
        )
        if file_doc is None:
            raise NotFoundError(f"Indexed file '{file_path}' not found")

        chunks = await self._chunk_repo.get_chunks_for_file(
            repo_id=repo_id,
            commit_sha=commit_sha,
            file_path=file_path,
        )
        return FileContentResponse(
            repo_id=repo_id,
            commit_sha=commit_sha,
            file_path=str(file_doc["filePath"]),
            language=str(file_doc["language"]),
            line_count=int(file_doc["lineCount"]),
            content=str(file_doc.get("content", "")),
            imports=list(file_doc.get("imports", [])),
            symbols=[_to_symbol_summary(sym) for sym in file_doc.get("symbols", [])],
            chunks=[_to_chunk_response(chunk) for chunk in chunks],
        )

    async def _require_owned_repo(self, *, repo_id: str, owner_id: str) -> dict[str, Any]:
        doc = await self._repo_repo.get_by_id_for_owner(repo_id, owner_id)
        if doc is None:
            raise NotFoundError("Repository not found")
        return doc
