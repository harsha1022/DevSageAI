"""AI Codebase Chat and Conversation History API routes."""

from typing import Any

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from pymongo.asynchronous.database import AsyncDatabase

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_database
from app.embeddings.provider import get_embedding_provider
from app.repositories.chunk_repository import ChunkRepository
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.repo_repository import RepoRepository
from app.retrieval.hybrid_retriever import HybridRetriever
from app.schemas.auth import UserPublic
from app.schemas.chat import (
    ChatRequest,
    ChatResponse,
    ConversationDetailResponse,
    ConversationSummaryResponse,
)
from app.services.chat_service import ChatService
from app.services.llm_provider import get_llm_provider

router = APIRouter(tags=["chat"])


def _get_chat_service(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
    settings: Settings = Depends(get_settings),
) -> ChatService:
    chunk_repo = ChunkRepository(db)
    embedding_provider = get_embedding_provider(settings)
    retriever = HybridRetriever(
        chunk_repo=chunk_repo,
        embedding_provider=embedding_provider,
        settings=settings,
    )
    return ChatService(
        repo_repo=RepoRepository(db),
        chunk_repo=chunk_repo,
        conversation_repo=ConversationRepository(db),
        retriever=retriever,
        llm_provider=get_llm_provider(settings),
        settings=settings,
    )


@router.post(
    "/chat",
    response_model=ChatResponse,
    summary="Ask a grounded question about an indexed repository",
)
async def chat_with_codebase(
    payload: ChatRequest,
    current_user: UserPublic = Depends(get_current_user),
    service: ChatService = Depends(_get_chat_service),
) -> StreamingResponse | ChatResponse:
    """Stream an SSE grounded RAG answer (or return JSON when `stream=false`)."""
    if payload.stream:
        # Validate auth, repo ownership, and LLM config before returning 200 EventStream
        prepared = await service.prepare_chat_context(
            user_id=current_user.user_id,
            payload=payload,
        )
        return StreamingResponse(
            service.stream_answer(
                user_id=current_user.user_id,
                payload=payload,
                prepared=prepared,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )
    return await service.answer_sync(user_id=current_user.user_id, payload=payload)


@router.get(
    "/conversations",
    response_model=list[ConversationSummaryResponse],
    summary="List recent codebase conversations",
)
async def list_conversations(
    repo_id: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: UserPublic = Depends(get_current_user),
    service: ChatService = Depends(_get_chat_service),
) -> list[ConversationSummaryResponse]:
    """List conversations belonging to the authenticated developer."""
    return await service.list_conversations(
        user_id=current_user.user_id,
        repo_id=repo_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
    summary="Get conversation history and verified citations",
)
async def get_conversation(
    conversation_id: str,
    current_user: UserPublic = Depends(get_current_user),
    service: ChatService = Depends(_get_chat_service),
) -> ConversationDetailResponse:
    """Fetch a single conversation owned by the authenticated developer."""
    return await service.get_conversation(
        conversation_id=conversation_id,
        user_id=current_user.user_id,
    )


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation",
)
async def delete_conversation(
    conversation_id: str,
    current_user: UserPublic = Depends(get_current_user),
    service: ChatService = Depends(_get_chat_service),
) -> None:
    """Delete a conversation owned by the authenticated developer."""
    await service.delete_conversation(
        conversation_id=conversation_id,
        user_id=current_user.user_id,
    )
