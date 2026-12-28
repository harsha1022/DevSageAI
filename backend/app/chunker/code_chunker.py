"""AST-aware logical code chunking with structured sub-chunking for oversized symbols."""

import re
from dataclasses import dataclass, replace
from uuid import uuid4

from app.ingestion.discovery import DiscoveredFile, compute_sha256
from app.parser.ast_parser import ExtractedSymbol, ParsedFile

_COMMENT_PREFIXES = ("#", "//", "/*", "*")
_IMPORT_LINE_RE = re.compile(r"^(?:import\b|from\s+\S+\s+import\b|package\s)")
_MIN_MODULE_CHARS = 12


@dataclass(frozen=True)
class CodeChunkData:
    """Logical code chunk prepared for MongoDB persistence."""

    chunk_id: str
    file_path: str
    language: str
    symbol_name: str
    symbol_type: str
    parent_symbol: str | None
    start_line: int
    end_line: int
    content: str
    imports: list[str]
    content_hash: str
    is_test: bool


def build_code_chunks(
    *,
    discovered: DiscoveredFile,
    parsed: ParsedFile,
    max_chunk_lines: int = 120,
    max_chunk_chars: int = 4000,
    overlap_lines: int = 15,
) -> list[CodeChunkData]:
    """Generate logical function/class chunks and sub-chunks for oversized blocks."""
    chunks: list[CodeChunkData] = []
    source_lines = discovered.content.splitlines()

    if not parsed.symbols:
        if not source_lines:
            return []
        module_symbol = ExtractedSymbol(
            symbol_name=discovered.file_path.rsplit("/", 1)[-1],
            symbol_type="module",
            parent_symbol=None,
            start_line=1,
            end_line=len(source_lines),
            content=discovered.content,
        )
        chunks.extend(
            _chunk_symbol(
                discovered=discovered,
                imports=parsed.imports,
                symbol=module_symbol,
                max_chunk_lines=max_chunk_lines,
                max_chunk_chars=max_chunk_chars,
                overlap_lines=overlap_lines,
            )
        )
        return chunks

    top_level = [s for s in parsed.symbols if s.parent_symbol is None]
    pieces: list[ExtractedSymbol] = []
    for symbol in parsed.symbols:
        if symbol.parent_symbol is None:
            symbol = _with_leading_comment(symbol, source_lines)
        members = [
            s
            for s in parsed.symbols
            if s is not symbol
            and s.parent_symbol == symbol.symbol_name
            and symbol.start_line <= s.start_line
            and s.end_line <= symbol.end_line
        ]
        if members and _is_oversized(symbol, max_chunk_lines, max_chunk_chars):
            # Methods have their own chunks, so a large class only adds what they do not cover
            pieces.extend(_uncovered_pieces(symbol, members, source_lines))
        else:
            pieces.append(symbol)

    # Routes, constants, configuration and scripts live outside functions and classes
    module = ExtractedSymbol(
        symbol_name=discovered.file_path.rsplit("/", 1)[-1],
        symbol_type="module",
        parent_symbol=None,
        start_line=1,
        end_line=len(source_lines),
        content=discovered.content,
    )
    covered = [_with_leading_comment(s, source_lines) for s in top_level]
    pieces.extend(_uncovered_pieces(module, covered, source_lines))

    for piece in pieces:
        chunks.extend(
            _chunk_symbol(
                discovered=discovered,
                imports=parsed.imports,
                symbol=piece,
                max_chunk_lines=max_chunk_lines,
                max_chunk_chars=max_chunk_chars,
                overlap_lines=overlap_lines,
            )
        )
    return chunks


def _is_oversized(symbol: ExtractedSymbol, max_lines: int, max_chars: int) -> bool:
    return len(symbol.content.splitlines()) > max_lines or len(symbol.content) > max_chars


def _with_leading_comment(symbol: ExtractedSymbol, lines: list[str]) -> ExtractedSymbol:
    """Extend a symbol upwards over the comment block directly above it."""
    start = symbol.start_line
    while start > 1 and lines[start - 2].strip().startswith(_COMMENT_PREFIXES):
        start -= 1
    if start == symbol.start_line:
        return symbol
    return replace(
        symbol,
        start_line=start,
        content="\n".join(lines[start - 1 : symbol.end_line]),
    )


def _uncovered_pieces(
    outer: ExtractedSymbol,
    covered: list[ExtractedSymbol],
    lines: list[str],
) -> list[ExtractedSymbol]:
    """Return the line ranges of `outer` that no symbol in `covered` includes."""
    pieces: list[ExtractedSymbol] = []

    def add(start: int, end: int) -> None:
        # Imports are stored with every chunk of the file already
        while start <= end and (
            not lines[start - 1].strip() or _is_single_line_import(lines[start - 1])
        ):
            start += 1
        while end >= start and not lines[end - 1].strip():
            end -= 1
        if start > end or not _has_meaningful_code(lines[start - 1 : end]):
            return
        pieces.append(
            replace(
                outer,
                start_line=start,
                end_line=end,
                content="\n".join(lines[start - 1 : end]),
            )
        )

    cursor = outer.start_line
    for symbol in sorted(covered, key=lambda s: s.start_line):
        if symbol.start_line > cursor:
            add(cursor, symbol.start_line - 1)
        cursor = max(cursor, symbol.end_line + 1)
    add(cursor, outer.end_line)
    return pieces


def _is_single_line_import(line: str) -> bool:
    return bool(_IMPORT_LINE_RE.match(line)) and not line.rstrip().endswith(("(", "{", "\\"))


def _has_meaningful_code(lines: list[str]) -> bool:
    """Skip leftovers that hold only imports, comments, or closing brackets."""
    size = 0
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(_COMMENT_PREFIXES) or _IMPORT_LINE_RE.match(stripped):
            continue
        size += len(stripped)
    return size >= _MIN_MODULE_CHARS


def _chunk_symbol(
    *,
    discovered: DiscoveredFile,
    imports: list[str],
    symbol: ExtractedSymbol,
    max_chunk_lines: int,
    max_chunk_chars: int,
    overlap_lines: int,
) -> list[CodeChunkData]:
    lines = symbol.content.splitlines()
    line_count = len(lines)
    is_oversized = _is_oversized(symbol, max_chunk_lines, max_chunk_chars)

    if not is_oversized or line_count <= 1:
        return [
            _make_chunk(
                discovered=discovered,
                imports=imports,
                symbol_name=symbol.symbol_name,
                symbol_type=symbol.symbol_type,
                parent_symbol=symbol.parent_symbol,
                start_line=symbol.start_line,
                end_line=symbol.end_line,
                content=symbol.content,
            )
        ]

    # Structured line-window sub-chunking preserving exact 1-indexed line bounds
    sub_chunks: list[CodeChunkData] = []
    step = max(1, max_chunk_lines - min(overlap_lines, max_chunk_lines - 1))
    part_idx = 1
    offset = 0

    while offset < line_count:
        end_offset = min(line_count, offset + max_chunk_lines)
        window_lines = lines[offset:end_offset]

        # Enforce character ceiling by trimming if a single block exceeds max_chunk_chars
        while len(window_lines) > 1 and len("\n".join(window_lines)) > max_chunk_chars:
            window_lines = window_lines[:-1]
            end_offset = offset + len(window_lines)

        sub_content = "\n".join(window_lines)
        sub_start = symbol.start_line + offset
        sub_end = symbol.start_line + end_offset - 1
        parent_name = symbol.parent_symbol or symbol.symbol_name

        sub_chunks.append(
            _make_chunk(
                discovered=discovered,
                imports=imports,
                symbol_name=f"{symbol.symbol_name}#part{part_idx}",
                symbol_type="subchunk",
                parent_symbol=parent_name,
                start_line=sub_start,
                end_line=sub_end,
                content=sub_content,
            )
        )

        if end_offset >= line_count:
            break
        window_size = end_offset - offset
        advance = (
            max(1, window_size - overlap_lines)
            if window_size > overlap_lines
            else max(1, step)
        )
        offset += advance
        part_idx += 1

    return sub_chunks


def _make_chunk(
    *,
    discovered: DiscoveredFile,
    imports: list[str],
    symbol_name: str,
    symbol_type: str,
    parent_symbol: str | None,
    start_line: int,
    end_line: int,
    content: str,
) -> CodeChunkData:
    digest_input = (
        f"{discovered.file_path}:{symbol_type}:{symbol_name}:"
        f"{start_line}:{end_line}:{content}"
    )
    return CodeChunkData(
        chunk_id=str(uuid4()),
        file_path=discovered.file_path,
        language=discovered.language,
        symbol_name=symbol_name,
        symbol_type=symbol_type,
        parent_symbol=parent_symbol,
        start_line=start_line,
        end_line=end_line,
        content=content,
        imports=imports,
        content_hash=compute_sha256(digest_input),
        is_test=discovered.is_test,
    )
