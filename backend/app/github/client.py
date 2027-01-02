"""Safe public GitHub repository API client and archive fetcher."""

import asyncio
import io
import re
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from app.core.config import Settings
from app.core.exceptions import ExternalServiceError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.ingestion.discovery import (
    IGNORED_DIRS,
    MANIFEST_FILENAMES,
    classify_supported_file,
    is_generated_filename,
    is_sensitive_filename,
)
from app.schemas.repository import BranchInfo

logger = get_logger(__name__)

_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_PR_PATH_RE = re.compile(
    r"^/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})/pull/(\d+)$"
)
_ALLOWED_ARCHIVE_HOSTS = {
    "api.github.com",
    "github.com",
    "codeload.github.com",
    "objects.githubusercontent.com",
}
_ALLOWED_RAW_HOSTS = {"raw.githubusercontent.com"}
_MAX_TREE_FALLBACK_FILES = 400


@dataclass(frozen=True)
class GitHubRepoMetadata:
    """Metadata retrieved from GitHub REST API for a public repository."""

    repo_name: str
    full_name: str
    description: str | None
    default_branch: str
    is_private: bool


def parse_github_repo_url(raw_url: str) -> tuple[str, str]:
    """Validate and extract `(owner, repo)` strictly from a GitHub HTTPS URL or `owner/repo`."""
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        raise ValidationError("Repository URL cannot be empty")

    # Reject local filesystem paths, SSH URLs, or non-HTTPS protocols explicitly
    if cleaned.startswith(("git@", "ssh://", "file://", "http://", "/", "\\")) or ":\\" in cleaned:
        raise ValidationError(
            "Only public https://github.com/<owner>/<repo> URLs or owner/repo slugs are supported"
        )

    if cleaned.startswith("https://"):
        parsed = urlparse(cleaned)
        if parsed.netloc.lower() != "github.com":
            raise ValidationError("Only github.com repositories are supported")
        parts = [p for p in parsed.path.split("/") if p]
    else:
        parts = [p for p in cleaned.split("/") if p]

    if len(parts) != 2:
        raise ValidationError("Expected format: https://github.com/<owner>/<repo>")

    owner, repo = parts[0], parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]

    if not _OWNER_RE.match(owner) or not _REPO_RE.match(repo) or repo in {".", ".."}:
        raise ValidationError("Invalid GitHub owner or repository name")

    return owner, repo


def parse_github_pr_url(raw_url: str) -> tuple[str, str, int]:
    """Validate and extract `(owner, repo, pr_number)` strictly from a GitHub PR URL."""
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned.startswith("https://"):
        raise ValidationError("Pull request URL must start with https://github.com/")

    parsed = urlparse(cleaned)
    if parsed.netloc.lower() != "github.com":
        raise ValidationError("Only github.com pull request URLs are supported")

    match = _PR_PATH_RE.match(parsed.path)
    if not match:
        raise ValidationError("Expected format: https://github.com/<owner>/<repo>/pull/<number>")

    owner, repo, pr_num_str = match.group(1), match.group(2), match.group(3)
    if repo in {".", ".."}:
        raise ValidationError("Invalid repository name in pull request URL")
    return owner, repo, int(pr_num_str)


class GitHubPublicClient:
    """HTTP client for public GitHub repositories with strict host and size limits."""

    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.github_api_base_url.rstrip("/")
        self._timeout = settings.github_request_timeout_seconds
        self._max_archive_bytes = settings.max_repo_archive_bytes
        self._max_file_bytes = settings.max_file_bytes
        headers: dict[str, str] = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "DevSage-AI/0.1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if settings.github_token:
            headers["Authorization"] = f"Bearer {settings.github_token}"
        self._headers = headers

    async def get_repository(self, owner: str, repo: str) -> GitHubRepoMetadata:
        """Fetch public repository metadata from GitHub."""
        url = f"{self._base_url}/repos/{owner}/{repo}"
        data = await self._get_json(
            url,
            not_found_message=f"GitHub repository '{owner}/{repo}' not found",
        )
        if bool(data.get("private", False)):
            raise ValidationError(
                "Private repositories require the GitHub App extension (planned for Phase 5)"
            )
        return GitHubRepoMetadata(
            repo_name=str(data["name"]),
            full_name=str(data["full_name"]),
            description=data.get("description"),
            default_branch=str(data.get("default_branch", "main")),
            is_private=False,
        )

    async def list_branches(self, owner: str, repo: str) -> list[BranchInfo]:
        """List branches for a public GitHub repository."""
        url = f"{self._base_url}/repos/{owner}/{repo}/branches?per_page=100"
        data = await self._get_json(url, not_found_message=f"Repository '{owner}/{repo}' not found")
        if not isinstance(data, list):
            return []
        return [
            BranchInfo(name=str(item["name"]), protected=bool(item.get("protected", False)))
            for item in data
            if isinstance(item, dict) and "name" in item
        ]

    async def get_branch_commit_sha(self, owner: str, repo: str, branch: str) -> str:
        """Resolve the HEAD commit SHA for a repository branch."""
        url = f"{self._base_url}/repos/{owner}/{repo}/commits/{branch}"
        data = await self._get_json(
            url,
            not_found_message=f"Branch '{branch}' not found in '{owner}/{repo}'",
        )
        sha = data.get("sha")
        if not isinstance(sha, str) or not sha:
            raise ExternalServiceError("GitHub API did not return a commit SHA")
        return sha

    async def get_pull_request_diff(
        self,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> tuple[str, dict[str, Any]]:
        """Fetch PR metadata and unified diff from GitHub REST API."""
        pr_url = f"{self._base_url}/repos/{owner}/{repo}/pulls/{pr_number}"
        pr_meta = await self._get_json(
            pr_url,
            not_found_message=f"Pull request #{pr_number} not found in '{owner}/{repo}'",
        )
        diff_headers = {**self._headers, "Accept": "application/vnd.github.v3.diff"}
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout, read=45.0),
                follow_redirects=True,
                headers=diff_headers,
            ) as client:
                response = await client.get(pr_url)
        except httpx.TimeoutException as exc:
            raise ExternalServiceError(
                "Timed out fetching PR diff from GitHub",
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"GitHub network error: {type(exc).__name__}") from exc

        if response.status_code == 404:
            raise NotFoundError(f"Pull request #{pr_number} diff not found")
        if response.status_code in {403, 429}:
            raise ExternalServiceError(
                "GitHub API rate limit reached; configure GITHUB_TOKEN or retry later",
                status_code=503,
            )
        if response.status_code >= 400:
            raise ExternalServiceError(
                f"GitHub PR diff request failed with status {response.status_code}"
            )
        return response.text, dict(pr_meta)

    async def post_pull_request_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        body: str,
    ) -> dict[str, Any]:
        """Post an issue/PR review summary comment on GitHub (requires GITHUB_TOKEN)."""
        if "Authorization" not in self._headers:
            raise ValidationError("GITHUB_TOKEN is required to post review comments to GitHub")
        url = f"{self._base_url}/repos/{owner}/{repo}/issues/{pr_number}/comments"
        try:
            async with httpx.AsyncClient(timeout=self._timeout, headers=self._headers) as client:
                response = await client.post(url, json={"body": body})
        except httpx.TimeoutException as exc:
            raise ExternalServiceError(
                "Timed out posting comment to GitHub",
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"GitHub network error: {type(exc).__name__}") from exc

        if response.status_code >= 400:
            raise ExternalServiceError(
                f"GitHub PR comment failed with status {response.status_code}"
            )
        data = response.json()
        return dict(data) if isinstance(data, dict) else {"status": "posted"}

    async def download_and_extract_tarball(
        self,
        owner: str,
        repo: str,
        ref: str,
        dest_dir: Path,
    ) -> Path:
        """Download a repository tarball safely and extract source files into `dest_dir`."""
        url = f"{self._base_url}/repos/{owner}/{repo}/tarball/{ref}"
        buffer = io.BytesIO()

        fallback_needed = False
        try:
            async with (
                httpx.AsyncClient(
                    timeout=httpx.Timeout(self._timeout, read=60.0),
                    follow_redirects=True,
                    headers=self._headers,
                ) as client,
                client.stream("GET", url) as response,
            ):
                final_host = (response.url.host or "").lower()
                if final_host not in _ALLOWED_ARCHIVE_HOSTS:
                    raise ExternalServiceError("Blocked unexpected archive redirect host")
                if response.status_code == 404:
                    raise NotFoundError(f"Archive not found for '{owner}/{repo}@{ref}'")
                if response.status_code in {403, 429}:
                    raise ExternalServiceError(
                        "GitHub API rate limit reached; configure GITHUB_TOKEN or retry later",
                        status_code=503,
                    )
                if response.status_code >= 400:
                    raise ExternalServiceError(
                        f"GitHub archive download failed with status {response.status_code}"
                    )

                content_length = response.headers.get("content-length")
                if (
                    content_length
                    and content_length.isdigit()
                    and int(content_length) > self._max_archive_bytes
                ):
                    logger.info(
                        "Archive for %s/%s@%s (%s bytes) exceeds tarball limit; "
                        "using filtered Git tree fallback",
                        owner,
                        repo,
                        ref[:7],
                        content_length,
                    )
                    fallback_needed = True
                else:
                    total_bytes = 0
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        total_bytes += len(chunk)
                        if total_bytes > self._max_archive_bytes:
                            logger.info(
                                "Archive stream for %s/%s@%s exceeded %d bytes; "
                                "using filtered Git tree fallback",
                                owner,
                                repo,
                                ref[:7],
                                self._max_archive_bytes,
                            )
                            fallback_needed = True
                            break
                        buffer.write(chunk)
        except httpx.TimeoutException as exc:
            raise ExternalServiceError(
                "Timed out downloading repository from GitHub",
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"GitHub network error: {type(exc).__name__}") from exc

        if fallback_needed:
            return await self._download_via_git_tree(owner, repo, ref, dest_dir)

        buffer.seek(0)
        # Decompression is CPU-bound; keep it off the event loop so the API stays responsive
        return await asyncio.to_thread(
            _safe_extract_tarball,
            buffer,
            dest_dir,
            max_file_bytes=self._max_file_bytes,
        )

    async def _download_via_git_tree(
        self,
        owner: str,
        repo: str,
        ref: str,
        dest_dir: Path,
    ) -> Path:
        """Fetch only supported, non-ignored files via Git Trees + raw URLs when tarball > limit."""
        tree_url = f"{self._base_url}/repos/{owner}/{repo}/git/trees/{ref}?recursive=1"
        tree_data = await self._get_json(
            tree_url,
            not_found_message=f"Git tree not found for '{owner}/{repo}@{ref}'",
        )
        raw_entries = tree_data.get("tree", []) if isinstance(tree_data, dict) else []
        candidates = _filter_tree_blob_paths(
            raw_entries,
            max_file_bytes=self._max_file_bytes,
            limit=_MAX_TREE_FALLBACK_FILES,
        )

        if not candidates and isinstance(tree_data, dict) and bool(tree_data.get("truncated")):
            raise ValidationError("Repository archive exceeds the maximum allowed size limit")

        dest_root = dest_dir.resolve()
        semaphore = asyncio.Semaphore(8)

        async def _fetch_one(client: httpx.AsyncClient, rel_path: str) -> None:
            encoded = quote(rel_path, safe="/")
            raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{encoded}"
            async with semaphore:
                response = await client.get(raw_url)
            final_host = (response.url.host or "").lower()
            if final_host not in (_ALLOWED_RAW_HOSTS | _ALLOWED_ARCHIVE_HOSTS):
                raise ExternalServiceError("Blocked unexpected raw file redirect host")
            if response.status_code != 200 or len(response.content) > self._max_file_bytes:
                return
            target_path = (dest_root / rel_path).resolve()
            if dest_root != target_path and dest_root not in target_path.parents:
                raise ValidationError("Unsafe path detected in repository tree")
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(response.content)

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout, read=45.0),
                follow_redirects=True,
                headers={"User-Agent": self._headers["User-Agent"]},
            ) as raw_client:
                await asyncio.gather(*(_fetch_one(raw_client, path) for path in candidates))
        except httpx.TimeoutException as exc:
            raise ExternalServiceError(
                "Timed out downloading repository files from GitHub",
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"GitHub network error: {type(exc).__name__}") from exc

        return dest_root

    async def _get_json(self, url: str, *, not_found_message: str) -> Any:
        try:
            # GitHub answers 301 for renamed or transferred repositories
            async with httpx.AsyncClient(
                timeout=self._timeout,
                headers=self._headers,
                follow_redirects=True,
            ) as client:
                response = await client.get(url)
        except httpx.TimeoutException as exc:
            raise ExternalServiceError("GitHub API request timed out", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"GitHub API network error: {type(exc).__name__}") from exc

        if response.status_code == 404:
            raise NotFoundError(not_found_message)
        if response.status_code in {403, 429}:
            raise ExternalServiceError(
                "GitHub API rate limit reached; configure GITHUB_TOKEN or retry later",
                status_code=503,
            )
        if response.status_code >= 400:
            raise ExternalServiceError(f"GitHub API returned status {response.status_code}")

        return response.json()


def _safe_extract_tarball(
    archive_stream: io.BytesIO,
    dest_dir: Path,
    *,
    max_file_bytes: int | None = None,
) -> Path:
    """Extract indexable files of a GitHub `.tar.gz`, preventing zip-slip and symlink escapes."""
    dest_root = dest_dir.resolve()
    extracted_roots: set[str] = set()

    with tarfile.open(fileobj=archive_stream, mode="r:gz") as tar:
        for member in tar:
            # Skip non-regular files (symlinks, hardlinks, FIFOs, devices)
            if member.issym() or member.islnk() or not (member.isdir() or member.isfile()):
                continue

            member_path = Path(member.name)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise ValidationError("Unsafe path detected in repository archive")

            target_path = (dest_root / member_path).resolve()
            if dest_root != target_path and dest_root not in target_path.parents:
                raise ValidationError("Path traversal detected in repository archive")

            if member_path.parts:
                extracted_roots.add(member_path.parts[0])

            if member.isdir():
                continue
            # Images, vendored folders and data files are never indexed, so do not unpack them
            if any(part in IGNORED_DIRS for part in member_path.parts[1:-1]):
                continue
            if classify_supported_file(member_path.name) is None:
                continue
            if max_file_bytes is not None and member.size > max_file_bytes:
                continue
            if member.isfile():
                target_path.parent.mkdir(parents=True, exist_ok=True)
                source_file = tar.extractfile(member)
                if source_file is not None:
                    with source_file, open(target_path, "wb") as out:
                        out.write(source_file.read())

    if len(extracted_roots) == 1:
        candidate = dest_root / next(iter(extracted_roots))
        if candidate.is_dir():
            return candidate
    return dest_root


def _filter_tree_blob_paths(
    tree_entries: Any,
    *,
    max_file_bytes: int,
    limit: int,
) -> list[str]:
    """Filter Git tree entries to safe, supported, non-ignored files within `max_file_bytes`."""
    if not isinstance(tree_entries, list):
        return []

    prioritized: list[tuple[int, int, str]] = []
    for item in tree_entries:
        if not isinstance(item, dict) or item.get("type") != "blob":
            continue
        rel_path = str(item.get("path", "")).strip("/")
        if not rel_path or "\\" in rel_path:
            continue
        parts = rel_path.split("/")
        if ".." in parts or any(part in IGNORED_DIRS for part in parts[:-1]):
            continue
        filename = parts[-1]
        if is_sensitive_filename(filename) or is_generated_filename(filename):
            continue
        classified = classify_supported_file(filename)
        if classified is None:
            continue
        blob_size = item.get("size")
        if isinstance(blob_size, int) and blob_size > max_file_bytes:
            continue

        _lang, file_kind = classified
        if file_kind == "readme" or filename.lower() in MANIFEST_FILENAMES:
            kind_rank = 0
        elif file_kind == "manifest":
            kind_rank = 1
        else:
            kind_rank = 2
        prioritized.append((kind_rank, len(parts), rel_path))

    prioritized.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    return [entry[2] for entry in prioritized[:limit]]
