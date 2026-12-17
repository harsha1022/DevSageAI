"""Repository, indexing job, file metadata, and code chunk schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

IndexingStatus = Literal["pending", "indexing", "ready", "failed"]
JobStatus = Literal["queued", "running", "completed", "failed"]


class ConnectRepositoryRequest(BaseModel):
    """Request payload to connect a public GitHub repository."""

    repo_url: str = Field(min_length=3, max_length=300)
    branch: str | None = Field(default=None, max_length=120)


class UpdateBranchRequest(BaseModel):
    """Request payload to change the active branch of a repository."""

    branch: str = Field(min_length=1, max_length=120)


class IndexRepositoryRequest(BaseModel):
    """Optional overrides when triggering repository indexing."""

    branch: str | None = Field(default=None, max_length=120)
    force: bool = False


class BranchInfo(BaseModel):
    """GitHub branch summary."""

    name: str
    protected: bool = False


class RepositoryResponse(BaseModel):
    """Repository metadata returned to the owning developer."""

    repo_id: str
    owner_id: str
    repo_name: str
    full_name: str
    description: str | None = None
    provider: Literal["github_public", "github_app"] = "github_public"
    default_branch: str
    selected_branch: str
    current_commit_sha: str | None = None
    indexing_status: IndexingStatus
    languages: dict[str, int] = Field(default_factory=dict)
    file_count: int = 0
    chunk_count: int = 0
    last_indexed_at: datetime | None = None
    created_at: datetime


class RepositoryListResponse(BaseModel):
    """Paginated list of repositories."""

    items: list[RepositoryResponse]
    total: int
    page: int
    page_size: int


class JobStatusResponse(BaseModel):
    """Background job state."""

    job_id: str
    repo_id: str
    job_type: str
    status: JobStatus
    progress: int
    message: str
    error: str | None = None
    created_at: datetime
    updated_at: datetime


class RepositoryStatusResponse(BaseModel):
    """Combined repository indexing status and latest job info."""

    repo_id: str
    indexing_status: IndexingStatus
    current_commit_sha: str | None = None
    selected_branch: str
    last_indexed_at: datetime | None = None
    latest_job: JobStatusResponse | None = None


class FileSymbolSummary(BaseModel):
    """AST symbol metadata extracted from a source file."""

    name: str
    symbol_type: str
    parent_symbol: str | None = None
    start_line: int
    end_line: int


class FileMetadataResponse(BaseModel):
    """Indexed source file metadata."""

    file_path: str
    language: str
    line_count: int
    content_hash: str
    imports: list[str] = Field(default_factory=list)
    symbols: list[FileSymbolSummary] = Field(default_factory=list)
    file_kind: str = "source"
    is_test: bool = False
    last_indexed: datetime


class CodeChunkResponse(BaseModel):
    """Logical AST code chunk stored for a repository commit."""

    chunk_id: str
    repo_id: str
    commit_sha: str
    file_path: str
    language: str
    symbol_name: str
    symbol_type: str
    parent_symbol: str | None = None
    start_line: int
    end_line: int
    content: str
    imports: list[str] = Field(default_factory=list)
    content_hash: str
    is_test: bool = False


class FileContentResponse(BaseModel):
    """Source file contents, symbols, and chunks for Explorer inspection."""

    repo_id: str
    commit_sha: str
    file_path: str
    language: str
    line_count: int
    content: str
    imports: list[str] = Field(default_factory=list)
    symbols: list[FileSymbolSummary] = Field(default_factory=list)
    chunks: list[CodeChunkResponse] = Field(default_factory=list)
