"""Schemas for RAG retrieval, verified citations, conversations, and chat responses."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class RetrievalFilters(BaseModel):
    """Metadata filters applied to vector and keyword retrieval."""

    language: str | None = Field(default=None, max_length=40)
    symbol_type: str | None = Field(default=None, max_length=40)
    file_path_prefix: str | None = Field(default=None, max_length=200)
    include_tests: bool = True


class RetrievedChunk(BaseModel):
    """Retrieved code evidence chunk returned to the UI context panel."""

    chunk_id: str
    file_path: str
    language: str
    symbol_name: str
    symbol_type: str
    parent_symbol: str | None = None
    start_line: int
    end_line: int
    content: str
    imports: list[str] = Field(default_factory=list)
    is_test: bool = False
    score: float
    source: Literal["vector", "keyword", "hybrid", "expanded"]
    relation: str | None = None


class Citation(BaseModel):
    """Source file and line-range reference validated against indexed commit metadata."""

    file_path: str
    start_line: int
    end_line: int
    symbol_name: str | None = None
    snippet: str | None = None
    verified: bool = True


class ChatRequest(BaseModel):
    """Developer question request payload."""

    repo_id: str = Field(min_length=1)
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = None
    filters: RetrievalFilters = Field(default_factory=RetrievalFilters)
    stream: bool = True


class ConversationMessageSchema(BaseModel):
    """Single persisted turn inside a codebase chat conversation."""

    message_id: str
    role: Literal["user", "assistant"]
    content: str
    citations: list[Citation] = Field(default_factory=list)
    retrieved_chunks: list[RetrievedChunk] = Field(default_factory=list)
    insufficient_evidence: bool = False
    created_at: datetime


class ConversationSummaryResponse(BaseModel):
    """Conversation list item for sidebar history."""

    conversation_id: str
    repo_id: str
    commit_sha: str
    title: str
    message_count: int
    created_at: datetime
    updated_at: datetime


class ConversationDetailResponse(BaseModel):
    """Full conversation history with messages and citations."""

    conversation_id: str
    user_id: str
    repo_id: str
    commit_sha: str
    title: str
    messages: list[ConversationMessageSchema]
    created_at: datetime
    updated_at: datetime


class ChatResponse(BaseModel):
    """Non-streaming chat response payload."""

    conversation_id: str
    message_id: str
    commit_sha: str
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    retrieved_chunks: list[RetrievedChunk] = Field(default_factory=list)
    insufficient_evidence: bool = False
    model: str
    provider: str
