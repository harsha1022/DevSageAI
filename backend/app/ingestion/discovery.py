"""Secure repository file discovery, ignore rules, and secret exclusion."""

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.core.logging import get_logger

logger = get_logger(__name__)

IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "env",
        ".tox",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        "target",
        "out",
        ".next",
        ".nuxt",
        "coverage",
        ".idea",
        ".vscode",
    }
)

EXTENSION_TO_LANGUAGE: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
}

MANIFEST_FILENAMES: dict[str, str] = {
    "package.json": "json",
    "requirements.txt": "text",
    "pyproject.toml": "toml",
    "pom.xml": "xml",
    "dockerfile": "dockerfile",
    "docker-compose.yml": "yaml",
    "docker-compose.yaml": "yaml",
}

_README_EXTENSIONS: frozenset[str] = frozenset({"", ".md", ".markdown", ".rst", ".txt"})

_SENSITIVE_FILENAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\.env(?:\..+)?$", re.IGNORECASE),
    re.compile(r"^id_(?:rsa|ed25519|ecdsa|dsa)(?:\.pub)?$", re.IGNORECASE),
    re.compile(
        r".*(?:credentials|secrets?|keystore).*\.(?:json|yaml|yml|toml|ini)$",
        re.IGNORECASE,
    ),
    re.compile(r".*\.(?:pem|key|p12|pfx|crt|cer|der)$", re.IGNORECASE),
)

_GENERATED_OR_MINIFIED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r".*\.min\.(?:js|css)$", re.IGNORECASE),
    re.compile(r".*\.bundle\.js$", re.IGNORECASE),
    re.compile(r".*\.generated\.(?:ts|js|py|java)$", re.IGNORECASE),
    re.compile(
        r"^(?:package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml)$",
        re.IGNORECASE,
    ),
)

_SECRET_CONTENT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"),
    re.compile(r"mongodb(?:\+srv)?://[^:\s'\"]+:[^@\s'\"]+@"),
)


@dataclass(frozen=True)
class DiscoveredFile:
    """A validated, non-secret repository file ready for storage and optional AST parsing."""

    file_path: str
    language: str
    content: str
    content_hash: str
    line_count: int
    is_test: bool
    file_kind: Literal["source", "readme", "manifest"] = "source"


def classify_supported_file(
    filename: str,
) -> tuple[str, Literal["source", "readme", "manifest"]] | None:
    """Return `(language, file_kind)` for supported source, README, or manifest files."""
    lower = filename.lower()
    if lower in MANIFEST_FILENAMES:
        return MANIFEST_FILENAMES[lower], "manifest"

    stem, ext = os.path.splitext(lower)
    if ext == ".json":
        return "json", "manifest"
    if stem == "readme" and ext in _README_EXTENSIONS:
        doc_lang = "markdown" if ext in {".md", ".markdown"} else "text"
        return doc_lang, "readme"

    ext_lang = EXTENSION_TO_LANGUAGE.get(ext)
    if ext_lang is not None:
        return ext_lang, "source"
    return None


def is_sensitive_filename(filename: str) -> bool:
    """Return True if a filename matches `.env`, private key, or credential patterns."""
    return any(pattern.match(filename) for pattern in _SENSITIVE_FILENAME_PATTERNS)


def is_generated_filename(filename: str) -> bool:
    """Return True if a filename looks minified or machine-generated."""
    return any(pattern.match(filename) for pattern in _GENERATED_OR_MINIFIED_PATTERNS)


def contains_secret(content: str) -> bool:
    """Detect high-risk credentials or private keys inside source file contents."""
    return any(pattern.search(content) for pattern in _SECRET_CONTENT_PATTERNS)


def is_test_file(rel_path: str) -> bool:
    """Identify whether a repository-relative path represents a test file."""
    lower = rel_path.lower()
    parts = lower.split("/")
    filename = parts[-1]
    if any(part in {"test", "tests", "__tests__", "spec"} for part in parts[:-1]):
        return True
    return (
        filename.startswith("test_")
        or filename.endswith("_test.py")
        or ".test." in filename
        or ".spec." in filename
        or filename.endswith("test.java")
        or filename.endswith("tests.java")
    )


def compute_sha256(text: str) -> str:
    """Compute hex SHA-256 digest of UTF-8 source text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def discover_source_files(
    root_dir: Path,
    *,
    max_file_bytes: int = 512 * 1024,
) -> tuple[list[DiscoveredFile], dict[str, int]]:
    """Walk `root_dir`, applying ignore rules, secret exclusion, and language detection."""
    resolved_root = root_dir.resolve()
    discovered: list[DiscoveredFile] = []
    stats: dict[str, int] = {
        "ignored_dirs": 0,
        "excluded_sensitive": 0,
        "excluded_unsupported": 0,
        "excluded_oversized": 0,
        "excluded_binary": 0,
    }

    for current_root, dirs, files in os.walk(resolved_root, followlinks=False):
        kept_dirs: list[str] = []
        for dirname in sorted(dirs):
            if dirname in IGNORED_DIRS or dirname.startswith(".git"):
                stats["ignored_dirs"] += 1
            else:
                kept_dirs.append(dirname)
        dirs[:] = kept_dirs

        for filename in sorted(files):
            full_path = (Path(current_root) / filename).resolve()
            if resolved_root not in full_path.parents:
                continue

            if is_sensitive_filename(filename):
                stats["excluded_sensitive"] += 1
                continue

            if is_generated_filename(filename):
                stats["excluded_unsupported"] += 1
                continue

            classified = classify_supported_file(filename)
            if classified is None:
                stats["excluded_unsupported"] += 1
                continue
            language, file_kind = classified

            try:
                file_size = full_path.stat().st_size
            except OSError:
                continue

            if file_size > max_file_bytes:
                stats["excluded_oversized"] += 1
                continue

            try:
                raw_bytes = full_path.read_bytes()
            except OSError:
                continue

            if b"\x00" in raw_bytes:
                stats["excluded_binary"] += 1
                continue

            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                stats["excluded_binary"] += 1
                continue

            rel_path = full_path.relative_to(resolved_root).as_posix()
            if contains_secret(text):
                stats["excluded_sensitive"] += 1
                logger.warning("Excluded file containing detected secret pattern: %s", rel_path)
                continue

            line_count = len(text.splitlines())
            discovered.append(
                DiscoveredFile(
                    file_path=rel_path,
                    language=language,
                    content=text,
                    content_hash=compute_sha256(text),
                    line_count=line_count,
                    is_test=file_kind == "source" and is_test_file(rel_path),
                    file_kind=file_kind,
                )
            )

    return discovered, stats
