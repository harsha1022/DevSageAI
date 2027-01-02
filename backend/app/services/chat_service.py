"""Orchestration for RAG codebase chat, streaming SSE events, and conversation history."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from app.core.config import Settings
from app.core.exceptions import ConfigurationError, DevSageError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.prompts.rag_prompts import build_rag_messages
from app.repositories.chunk_repository import ChunkRepository, tokenize_code_query
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.repo_repository import RepoRepository
from app.retrieval.citation_validator import (
    ValidatedAnswer,
    extract_cited_paths,
    validate_citations,
)
from app.retrieval.hybrid_retriever import HybridRetriever
from app.schemas.chat import (
    ChatRequest,
    ChatResponse,
    Citation,
    ConversationDetailResponse,
    ConversationMessageSchema,
    ConversationSummaryResponse,
    RetrievalFilters,
    RetrievedChunk,
)
from app.services.llm_provider import LLMProvider

logger = get_logger(__name__)

_SHORT_FOLLOW_UP_TOKENS = 3
# Keep persisted conversation docs comfortably below MongoDB's 16 MB document limit
_MAX_PERSISTED_CHUNK_CHARS = 2000

_NO_EVIDENCE_ANSWER = (
    "I could not find relevant indexed code in this repository commit for your question. "
    "Try specifying a symbol, function, class name, or file path, or relax any active filters."
)


def _retrieval_query(question: str, history: list[dict[str, Any]]) -> str:
    """Add the previous question to a short follow-up such as "how is it tested?"."""
    if len(tokenize_code_query(question)) > _SHORT_FOLLOW_UP_TOKENS:
        return question
    previous = [str(turn["content"]) for turn in history if turn.get("role") == "user"]
    return f"{previous[-1]}\n{question}" if previous else question


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


class ChatService:
    """Runs grounded RAG Q&A with hybrid retrieval, citation validation, and persistence."""

    def __init__(
        self,
        *,
        repo_repo: RepoRepository,
        chunk_repo: ChunkRepository,
        conversation_repo: ConversationRepository,
        retriever: HybridRetriever,
        llm_provider: LLMProvider,
        settings: Settings,
    ) -> None:
        self._repo_repo = repo_repo
        self._chunk_repo = chunk_repo
        self._conv_repo = conversation_repo
        self._retriever = retriever
        self._llm = llm_provider
        self._settings = settings

    async def prepare_chat_context(
        self,
        *,
        user_id: str,
        payload: ChatRequest,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        """Validate ownership, LLM readiness, indexed commit, and load/create conversation."""
        if not self._llm.is_configured:
            raise ConfigurationError(
                f"LLM provider '{self._llm.provider_name}' is not configured. "
                "Set OPENAI_API_KEY or GEMINI_API_KEY in .env."
            )

        repo_doc = await self._repo_repo.get_by_id_for_owner(payload.repo_id, user_id)
        if repo_doc is None:
            raise NotFoundError("Repository not found")

        commit_sha = repo_doc.get("currentCommitSha")
        if not isinstance(commit_sha, str) or not commit_sha:
            raise ValidationError(
                "Repository has not been indexed yet. Run indexing before starting a chat."
            )

        conv_doc: dict[str, Any] | None = None
        if payload.conversation_id:
            conv_doc = await self._conv_repo.get_by_id_for_user(payload.conversation_id, user_id)
            if conv_doc is None or conv_doc.get("repoId") != payload.repo_id:
                raise NotFoundError("Conversation not found")
        else:
            # Saved together with the first answer, so failed requests leave no empty history
            conv_doc = self._conv_repo.new_conversation(
                user_id=user_id,
                repo_id=payload.repo_id,
                commit_sha=commit_sha,
                title=payload.message[:80],
            )

        return repo_doc, conv_doc, commit_sha

    async def answer_sync(
        self,
        *,
        user_id: str,
        payload: ChatRequest,
    ) -> ChatResponse:
        """Execute full RAG pipeline and return a structured JSON response."""
        repo_doc, conv_doc, commit_sha = await self.prepare_chat_context(
            user_id=user_id,
            payload=payload,
        )
        conversation_id = str(conv_doc["conversationId"])

        chunks, filter_note = await self._retrieve_chunks_with_filter_fallback(
            repo_id=payload.repo_id,
            commit_sha=commit_sha,
            question=_retrieval_query(payload.message, conv_doc["messages"]),
            filters=payload.filters,
        )
        if not chunks:
            validated = ValidatedAnswer(
                answer=_NO_EVIDENCE_ANSWER,
                citations=[],
                rejected_count=0,
                insufficient_evidence=True,
            )
        else:
            messages = build_rag_messages(
                repo_full_name=str(repo_doc["fullName"]),
                commit_sha=commit_sha,
                question=payload.message,
                chunks=chunks,
                history=list(conv_doc.get("messages", [])),
                max_context_chars=self._settings.max_context_chars,
            )
            llm_response = await self._llm.generate(messages)
            raw_answer = (
                f"{filter_note}{llm_response.content}"
                if filter_note
                else llm_response.content
            )
            validated = await self._validate(payload.repo_id, commit_sha, raw_answer, chunks)

        assistant_msg_id = await self._persist_turn(
            conversation=conv_doc,
            is_new=payload.conversation_id is None,
            commit_sha=commit_sha,
            question=payload.message,
            validated=validated,
            chunks=chunks,
        )

        return ChatResponse(
            conversation_id=conversation_id,
            message_id=assistant_msg_id,
            commit_sha=commit_sha,
            answer=validated.answer,
            citations=validated.citations,
            retrieved_chunks=chunks,
            insufficient_evidence=validated.insufficient_evidence,
            model=self._llm.model_name,
            provider=self._llm.provider_name,
        )

    async def stream_answer(
        self,
        *,
        user_id: str,
        payload: ChatRequest,
        prepared: tuple[dict[str, Any], dict[str, Any], str] | None = None,
    ) -> AsyncIterator[str]:
        """Execute RAG pipeline and yield Server-Sent Events."""
        repo_doc, conv_doc, commit_sha = prepared or await self.prepare_chat_context(
            user_id=user_id,
            payload=payload,
        )
        conversation_id = str(conv_doc["conversationId"])

        try:
            yield _format_sse("status", {"stage": "retrieving"})
            chunks, filter_note = await self._retrieve_chunks_with_filter_fallback(
                repo_id=payload.repo_id,
                commit_sha=commit_sha,
                question=_retrieval_query(payload.message, conv_doc["messages"]),
                filters=payload.filters,
            )
            yield _format_sse(
                "retrieval",
                {
                    "conversation_id": conversation_id,
                    "commit_sha": commit_sha,
                    "chunks": [c.model_dump() for c in chunks],
                },
            )

            if not chunks:
                yield _format_sse("token", {"delta": _NO_EVIDENCE_ANSWER})
                validated = ValidatedAnswer(
                    answer=_NO_EVIDENCE_ANSWER,
                    citations=[],
                    rejected_count=0,
                    insufficient_evidence=True,
                )
            else:
                yield _format_sse("status", {"stage": "generating"})
                messages = build_rag_messages(
                    repo_full_name=str(repo_doc["fullName"]),
                    commit_sha=commit_sha,
                    question=payload.message,
                    chunks=chunks,
                    history=list(conv_doc.get("messages", [])),
                    max_context_chars=self._settings.max_context_chars,
                )

                raw_parts: list[str] = []
                if filter_note:
                    raw_parts.append(filter_note)
                    yield _format_sse("token", {"delta": filter_note})
                async for delta in self._llm.stream(messages):
                    raw_parts.append(delta)
                    yield _format_sse("token", {"delta": delta})

                yield _format_sse("status", {"stage": "validating"})
                validated = await self._validate(
                    payload.repo_id, commit_sha, "".join(raw_parts), chunks
                )

            yield _format_sse(
                "citations",
                {
                    "citations": [c.model_dump() for c in validated.citations],
                    "insufficient_evidence": validated.insufficient_evidence,
                    "rejected_count": validated.rejected_count,
                    "answer": validated.answer,
                },
            )

            assistant_msg_id = await self._persist_turn(
                conversation=conv_doc,
                is_new=payload.conversation_id is None,
                commit_sha=commit_sha,
                question=payload.message,
                validated=validated,
                chunks=chunks,
            )

            yield _format_sse(
                "done",
                {
                    "conversation_id": conversation_id,
                    "message_id": assistant_msg_id,
                    "commit_sha": commit_sha,
                    "model": self._llm.model_name,
                    "provider": self._llm.provider_name,
                },
            )
        except DevSageError as exc:
            logger.warning("Chat streaming error: %s", exc.message)
            yield _format_sse("error", {"code": exc.code, "message": exc.message})
        except Exception as exc:
            logger.exception("Unexpected error during chat stream")
            yield _format_sse(
                "error",
                {"code": "internal_error", "message": f"Chat failed: {type(exc).__name__}"},
            )

    async def list_conversations(
        self,
        *,
        user_id: str,
        repo_id: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> list[ConversationSummaryResponse]:
        """Return user-scoped conversation summaries."""
        docs = await self._conv_repo.list_for_user(
            user_id,
            repo_id=repo_id,
            page=page,
            page_size=page_size,
        )
        return [
            ConversationSummaryResponse(
                conversation_id=str(doc["conversationId"]),
                repo_id=str(doc["repoId"]),
                commit_sha=str(doc["commitSha"]),
                title=str(doc["title"]),
                message_count=len(doc.get("messages", [])),
                created_at=doc["createdAt"],
                updated_at=doc["updatedAt"],
            )
            for doc in docs
        ]

    async def get_conversation(
        self,
        *,
        conversation_id: str,
        user_id: str,
    ) -> ConversationDetailResponse:
        """Return full conversation messages and citations for the owning user."""
        doc = await self._conv_repo.get_by_id_for_user(conversation_id, user_id)
        if doc is None:
            raise NotFoundError("Conversation not found")

        messages = [
            ConversationMessageSchema(
                message_id=str(m["messageId"]),
                role=m["role"],
                content=str(m["content"]),
                citations=[Citation(**c) for c in m.get("citations", [])],
                retrieved_chunks=[RetrievedChunk(**rc) for rc in m.get("retrievedChunks", [])],
                insufficient_evidence=bool(m.get("insufficientEvidence", False)),
                created_at=m["createdAt"],
            )
            for m in doc.get("messages", [])
        ]
        return ConversationDetailResponse(
            conversation_id=str(doc["conversationId"]),
            user_id=str(doc["userId"]),
            repo_id=str(doc["repoId"]),
            commit_sha=str(doc["commitSha"]),
            title=str(doc["title"]),
            messages=messages,
            created_at=doc["createdAt"],
            updated_at=doc["updatedAt"],
        )

    async def delete_conversation(self, *, conversation_id: str, user_id: str) -> None:
        """Delete an owned conversation."""
        deleted = await self._conv_repo.delete_for_user(conversation_id, user_id)
        if not deleted:
            raise NotFoundError("Conversation not found")

    async def _retrieve_chunks_with_filter_fallback(
        self,
        *,
        repo_id: str,
        commit_sha: str,
        question: str,
        filters: RetrievalFilters,
    ) -> tuple[list[RetrievedChunk], str | None]:
        """Retrieve chunks for active filters, broadening only when filters yield zero hits."""
        chunks = await self._retriever.retrieve(
            repo_id=repo_id,
            commit_sha=commit_sha,
            query=question,
            filters=filters,
        )
        if chunks:
            return chunks, None

        has_filters = bool(filters.language or filters.symbol_type or not filters.include_tests)
        if not has_filters:
            return [], None

        if filters.language and (filters.symbol_type or not filters.include_tests):
            lang_only = RetrievalFilters(language=filters.language, include_tests=True)
            chunks = await self._retriever.retrieve(
                repo_id=repo_id,
                commit_sha=commit_sha,
                query=question,
                filters=lang_only,
            )
            if chunks:
                return (
                    chunks,
                    f"No chunks matched Language={filters.language} with the selected "
                    "symbol/test filters, so I searched all indexed files for that language.\n\n",
                )

        broad_chunks = await self._retriever.retrieve(
            repo_id=repo_id,
            commit_sha=commit_sha,
            query=question,
            filters=RetrievalFilters(),
        )
        if broad_chunks:
            return (
                broad_chunks,
                "No chunks matched the active filters, so I searched across all indexed "
                "files in this repository commit.\n\n",
            )

        return [], None

    async def _validate(
        self,
        repo_id: str,
        commit_sha: str,
        answer_text: str,
        chunks: list[RetrievedChunk],
    ) -> ValidatedAnswer:
        """Check citations, loading only the files that the answer mentions."""
        file_map = await self._chunk_repo.get_file_metadata_map(
            repo_id,
            commit_sha,
            paths=extract_cited_paths(answer_text),
        )
        return validate_citations(
            answer_text=answer_text,
            file_metadata_map=file_map,
            retrieved_chunks=chunks,
        )

    async def _persist_turn(
        self,
        *,
        conversation: dict[str, Any],
        is_new: bool,
        commit_sha: str,
        question: str,
        validated: ValidatedAnswer,
        chunks: list[RetrievedChunk],
    ) -> str:
        now = datetime.now(UTC)
        assistant_msg_id = str(uuid4())
        user_msg = {
            "messageId": str(uuid4()),
            "role": "user",
            "content": question,
            "citations": [],
            "retrievedChunks": [],
            "insufficientEvidence": False,
            "createdAt": now,
        }
        persisted_chunks = [
            rc.model_copy(update={"content": rc.content[:_MAX_PERSISTED_CHUNK_CHARS]}).model_dump()
            for rc in chunks
        ]
        assistant_msg = {
            "messageId": assistant_msg_id,
            "role": "assistant",
            "content": validated.answer,
            "citations": [c.model_dump() for c in validated.citations],
            "retrievedChunks": persisted_chunks,
            "insufficientEvidence": validated.insufficient_evidence,
            "createdAt": now,
        }
        await self._conv_repo.append_messages(
            conversation=conversation,
            is_new=is_new,
            new_messages=[user_msg, assistant_msg],
            commit_sha=commit_sha,
        )
        return assistant_msg_id
