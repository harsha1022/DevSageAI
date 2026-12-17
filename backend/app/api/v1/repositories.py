"""Repository management, indexing, and explorer API routes."""

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from pymongo.asynchronous.database import AsyncDatabase

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_database
from app.github.client import GitHubPublicClient
from app.repositories.chunk_repository import ChunkRepository
from app.repositories.explanation_repository import ExplanationRepository
from app.repositories.job_repository import JobRepository
from app.repositories.repo_repository import RepoRepository
from app.schemas.auth import UserPublic
from app.schemas.explanation import ExplainRequest, RepositoryExplanationResponse
from app.schemas.repository import (
    BranchInfo,
    ConnectRepositoryRequest,
    FileContentResponse,
    FileMetadataResponse,
    IndexRepositoryRequest,
    JobStatusResponse,
    RepositoryListResponse,
    RepositoryResponse,
    RepositoryStatusResponse,
    UpdateBranchRequest,
)
from app.services.explain_service import ExplainService
from app.services.ingestion_service import IngestionService
from app.services.llm_provider import get_llm_provider
from app.services.repository_service import RepositoryService, to_job_response

router = APIRouter(prefix="/repositories", tags=["repositories"])


def _get_repo_service(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
    settings: Settings = Depends(get_settings),
) -> RepositoryService:
    return RepositoryService(
        repo_repo=RepoRepository(db),
        chunk_repo=ChunkRepository(db),
        job_repo=JobRepository(db),
        github_client=GitHubPublicClient(settings),
        settings=settings,
    )


def _get_ingestion_service(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
    settings: Settings = Depends(get_settings),
) -> IngestionService:
    return IngestionService(
        repo_repo=RepoRepository(db),
        chunk_repo=ChunkRepository(db),
        job_repo=JobRepository(db),
        github_client=GitHubPublicClient(settings),
        settings=settings,
    )


def _get_explain_service(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
    settings: Settings = Depends(get_settings),
) -> ExplainService:
    return ExplainService(
        repo_repo=RepoRepository(db),
        chunk_repo=ChunkRepository(db),
        explanation_repo=ExplanationRepository(db),
        llm_provider=get_llm_provider(settings),
        settings=settings,
    )


@router.post(
    "/connect",
    response_model=RepositoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Connect a public GitHub repository",
)
async def connect_repository(
    payload: ConnectRepositoryRequest,
    current_user: UserPublic = Depends(get_current_user),
    service: RepositoryService = Depends(_get_repo_service),
) -> RepositoryResponse:
    """Validate and connect a public GitHub repository for the current user."""
    return await service.connect_repository(owner_id=current_user.user_id, payload=payload)


@router.get("", response_model=RepositoryListResponse, summary="List connected repositories")
async def list_repositories(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: UserPublic = Depends(get_current_user),
    service: RepositoryService = Depends(_get_repo_service),
) -> RepositoryListResponse:
    """List repositories owned by the authenticated developer."""
    return await service.list_repositories(
        owner_id=current_user.user_id,
        page=page,
        page_size=page_size,
    )


@router.get("/{repo_id}", response_model=RepositoryResponse, summary="Get repository metadata")
async def get_repository(
    repo_id: str,
    current_user: UserPublic = Depends(get_current_user),
    service: RepositoryService = Depends(_get_repo_service),
) -> RepositoryResponse:
    """Get a single owned repository by ID."""
    return await service.get_repository(repo_id=repo_id, owner_id=current_user.user_id)


@router.get(
    "/{repo_id}/branches",
    response_model=list[BranchInfo],
    summary="List repository branches",
)
async def list_branches(
    repo_id: str,
    current_user: UserPublic = Depends(get_current_user),
    service: RepositoryService = Depends(_get_repo_service),
) -> list[BranchInfo]:
    """Fetch GitHub branches for an owned repository."""
    return await service.list_branches(repo_id=repo_id, owner_id=current_user.user_id)


@router.patch(
    "/{repo_id}/branch",
    response_model=RepositoryResponse,
    summary="Select active branch",
)
async def update_branch(
    repo_id: str,
    payload: UpdateBranchRequest,
    current_user: UserPublic = Depends(get_current_user),
    service: RepositoryService = Depends(_get_repo_service),
) -> RepositoryResponse:
    """Select the active branch for future indexing and exploration."""
    return await service.update_branch(
        repo_id=repo_id,
        owner_id=current_user.user_id,
        branch=payload.branch,
    )


@router.post(
    "/{repo_id}/index",
    response_model=JobStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Trigger repository AST indexing",
)
async def index_repository(
    repo_id: str,
    background_tasks: BackgroundTasks,
    payload: IndexRepositoryRequest | None = None,
    current_user: UserPublic = Depends(get_current_user),
    service: RepositoryService = Depends(_get_repo_service),
    ingestion_service: IngestionService = Depends(_get_ingestion_service),
) -> JobStatusResponse:
    """Queue asynchronous indexing of the repository branch via FastAPI BackgroundTasks."""
    req = payload or IndexRepositoryRequest()
    updated_repo, job_doc = await service.prepare_index_job(
        repo_id=repo_id,
        owner_id=current_user.user_id,
        branch=req.branch,
    )
    target_branch = str(updated_repo["selectedBranch"])
    job_id = str(job_doc["jobId"])

    background_tasks.add_task(
        ingestion_service.run_github_index_job,
        repo_id=repo_id,
        job_id=job_id,
        branch=target_branch,
        force=req.force,
    )

    return to_job_response(job_doc)


@router.get(
    "/{repo_id}/status",
    response_model=RepositoryStatusResponse,
    summary="Get repository indexing status",
)
async def get_repository_status(
    repo_id: str,
    current_user: UserPublic = Depends(get_current_user),
    service: RepositoryService = Depends(_get_repo_service),
) -> RepositoryStatusResponse:
    """Return indexing status and latest job progress for an owned repository."""
    return await service.get_status(repo_id=repo_id, owner_id=current_user.user_id)


@router.get(
    "/{repo_id}/files",
    response_model=list[FileMetadataResponse],
    summary="List indexed source files",
)
async def list_indexed_files(
    repo_id: str,
    language: str | None = Query(default=None),
    current_user: UserPublic = Depends(get_current_user),
    service: RepositoryService = Depends(_get_repo_service),
) -> list[FileMetadataResponse]:
    """List indexed source files and symbol summaries for the active commit."""
    return await service.list_files(
        repo_id=repo_id,
        owner_id=current_user.user_id,
        language=language,
    )


@router.get(
    "/{repo_id}/files/content",
    response_model=FileContentResponse,
    summary="Get indexed file content and AST chunks",
)
async def get_indexed_file_content(
    repo_id: str,
    path: str = Query(min_length=1),
    current_user: UserPublic = Depends(get_current_user),
    service: RepositoryService = Depends(_get_repo_service),
) -> FileContentResponse:
    """Retrieve source code, extracted symbols, and logical chunks for one indexed file."""
    return await service.get_file_content(
        repo_id=repo_id,
        owner_id=current_user.user_id,
        file_path=path,
    )


@router.post(
    "/{repo_id}/explain",
    response_model=RepositoryExplanationResponse,
    summary="Generate 6-section repository explanation",
)
async def explain_repository(
    repo_id: str,
    payload: ExplainRequest | None = None,
    current_user: UserPublic = Depends(get_current_user),
    service: ExplainService = Depends(_get_explain_service),
) -> RepositoryExplanationResponse:
    """Generate and save a 6-section grounded explanation for the active indexed commit."""
    req = payload or ExplainRequest()
    return await service.generate_explanation(
        repo_id=repo_id,
        owner_id=current_user.user_id,
        force=req.force,
    )


@router.get(
    "/{repo_id}/explanation",
    response_model=RepositoryExplanationResponse,
    summary="Get saved repository explanation",
)
async def get_repository_explanation(
    repo_id: str,
    current_user: UserPublic = Depends(get_current_user),
    service: ExplainService = Depends(_get_explain_service),
) -> RepositoryExplanationResponse:
    """Fetch the cached explanation for the repository's current indexed commit."""
    return await service.get_explanation(
        repo_id=repo_id,
        owner_id=current_user.user_id,
    )
