"""Request and response schemas for repository 6-section explanations."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.chat import Citation

SectionKey = Literal[
    "overview",
    "tech_stack",
    "architecture",
    "workflows",
    "apis",
    "main_functions",
]


class ExplainRequest(BaseModel):
    """Optional parameters when generating a repository explanation."""

    force: bool = False


class ExplanationSection(BaseModel):
    """One grounded explanation section with validated file/line citations."""

    key: SectionKey
    title: str
    content: str
    mermaid_diagram: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    rejected_citations_count: int = 0


class RepositoryExplanationResponse(BaseModel):
    """Complete 6-section explanation saved per repository commit."""

    explanation_id: str
    repo_id: str
    repo_full_name: str
    commit_sha: str
    sections: list[ExplanationSection]
    model: str
    provider: str
    created_at: datetime
