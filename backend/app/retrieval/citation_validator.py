"""Validation of AI-generated source citations against indexed commit metadata."""

import re
from dataclasses import dataclass
from typing import Any

from app.schemas.chat import Citation, RetrievedChunk

# Paths may hold framework characters: `app/[id]/page.tsx`, `(group)/@modal/x.ts`, `$user.tsx`
_PATH_CHAR = r"(?:[A-Za-z0-9_.\-/\\@+$~()]|\[[A-Za-z0-9_.\-]+\])"
_PATH = rf"(?:{_PATH_CHAR}+?\.[A-Za-z0-9]+|(?:{_PATH_CHAR}+/)?(?:Dockerfile|README))"
_LINES = r"L?\d+(?:\s*[-\u2013]\s*L?\d+)?"

_CITATION_RE = re.compile(rf"\[({_PATH}):(\d+)(?:-(\d+))?\]")
# Models also write `[a.py:1-5, b.py:7]`, `[a.py:1-5, 9-12]` and `[a.py:L3-L8]`
_LOOSE_CITATION_RE = re.compile(
    rf"\[({_PATH}:{_LINES}(?:\s*[,;]\s*(?:{_PATH}:)?{_LINES})*)\]"
)
_LOOSE_PART_RE = re.compile(
    rf"(?:({_PATH}):)?L?(\d+)(?:\s*[-\u2013]\s*L?(\d+))?(?:\s*[,;]\s*|$)"
)

_INSUFFICIENT_PHRASES = (
    "insufficient evidence",
    "not enough evidence",
    "could not find",
    "cannot determine from the provided",
    "not present in the retrieved",
)


@dataclass(frozen=True)
class ValidatedAnswer:
    """Grounded answer paired with verified citations and rejected reference count."""

    answer: str
    citations: list[Citation]
    rejected_count: int
    insufficient_evidence: bool


def normalize_citations(answer_text: str) -> str:
    """Rewrite grouped or `L`-prefixed references as separate `[path:start-end]` citations."""

    def _expand(match: re.Match[str]) -> str:
        references: list[str] = []
        path = ""
        for part in _LOOSE_PART_RE.finditer(match.group(1)):
            path = part.group(1) or path
            lines = f"{part.group(2)}-{part.group(3)}" if part.group(3) else part.group(2)
            references.append(f"[{path}:{lines}]")
        return " ".join(references)

    return _LOOSE_CITATION_RE.sub(_expand, answer_text)


def extract_cited_paths(answer_text: str) -> set[str]:
    """Return every file path that an answer cites."""
    return {
        match.group(1).replace("\\", "/")
        for match in _CITATION_RE.finditer(normalize_citations(answer_text))
    }


def validate_citations(
    *,
    answer_text: str,
    file_metadata_map: dict[str, dict[str, Any]],
    retrieved_chunks: list[RetrievedChunk],
) -> ValidatedAnswer:
    """Verify inline `[filePath:start-end]` references against actual indexed files."""
    if not retrieved_chunks:
        return ValidatedAnswer(
            answer=answer_text,
            citations=[],
            rejected_count=0,
            insufficient_evidence=True,
        )

    verified: list[Citation] = []
    seen_keys: set[tuple[str, int, int]] = set()
    rejected_count = 0

    def _replace_or_keep(match: re.Match[str]) -> str:
        nonlocal rejected_count
        raw_path = match.group(1).replace("\\", "/")
        start_line = int(match.group(2))
        end_line = int(match.group(3) or start_line)

        file_doc = file_metadata_map.get(raw_path)
        if file_doc is None:
            rejected_count += 1
            return f"[unverified:{raw_path}]"

        line_count = int(file_doc.get("lineCount", 0))
        if start_line < 1 or end_line < start_line or (line_count > 0 and end_line > line_count):
            rejected_count += 1
            return f"[unverified:{raw_path}:{start_line}-{end_line}]"

        key = (raw_path, start_line, end_line)
        if key not in seen_keys:
            seen_keys.add(key)
            symbol_name = _find_overlapping_symbol(
                file_path=raw_path,
                start_line=start_line,
                end_line=end_line,
                file_doc=file_doc,
                retrieved_chunks=retrieved_chunks,
            )
            snippet = _extract_snippet(
                file_path=raw_path,
                start_line=start_line,
                end_line=end_line,
                file_doc=file_doc,
                retrieved_chunks=retrieved_chunks,
            )
            verified.append(
                Citation(
                    file_path=raw_path,
                    start_line=start_line,
                    end_line=end_line,
                    symbol_name=symbol_name,
                    snippet=snippet,
                    verified=True,
                )
            )
        return match.group(0)

    cleaned_answer = _CITATION_RE.sub(_replace_or_keep, normalize_citations(answer_text))
    lowered = cleaned_answer.lower()
    explicit_insufficient = any(phrase in lowered for phrase in _INSUFFICIENT_PHRASES)
    insufficient = explicit_insufficient or (len(verified) == 0 and rejected_count > 0)

    return ValidatedAnswer(
        answer=cleaned_answer,
        citations=verified,
        rejected_count=rejected_count,
        insufficient_evidence=insufficient,
    )


def _find_overlapping_symbol(
    *,
    file_path: str,
    start_line: int,
    end_line: int,
    file_doc: dict[str, Any],
    retrieved_chunks: list[RetrievedChunk],
) -> str | None:
    best_name: str | None = None
    best_span = 10**9

    for chunk in retrieved_chunks:
        if chunk.file_path == file_path and not (
            chunk.end_line < start_line or chunk.start_line > end_line
        ):
            span = chunk.end_line - chunk.start_line
            if span < best_span:
                best_span = span
                best_name = (
                    f"{chunk.parent_symbol}.{chunk.symbol_name}"
                    if chunk.parent_symbol
                    else chunk.symbol_name
                )

    if best_name:
        return best_name

    for sym in file_doc.get("symbols", []):
        s_start = int(sym.get("startLine", 0))
        s_end = int(sym.get("endLine", 0))
        if not (s_end < start_line or s_start > end_line):
            span = s_end - s_start
            if span < best_span:
                best_span = span
                parent = sym.get("parentSymbol")
                name = str(sym.get("name", ""))
                best_name = f"{parent}.{name}" if parent else name
    return best_name


def _extract_snippet(
    *,
    file_path: str,
    start_line: int,
    end_line: int,
    file_doc: dict[str, Any],
    retrieved_chunks: list[RetrievedChunk],
) -> str | None:
    full_content = file_doc.get("content")
    if isinstance(full_content, str) and full_content:
        lines = full_content.splitlines()
        excerpt = lines[start_line - 1 : min(end_line, start_line + 7)]
        if excerpt:
            return "\n".join(excerpt)

    for chunk in retrieved_chunks:
        if chunk.file_path == file_path and chunk.start_line <= start_line <= chunk.end_line:
            lines = chunk.content.splitlines()
            rel_start = start_line - chunk.start_line
            excerpt = lines[rel_start : rel_start + 8]
            if excerpt:
                return "\n".join(excerpt)
    return None
