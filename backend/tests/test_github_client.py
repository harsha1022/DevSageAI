"""GitHub URL validation and archive safety tests."""

import io
import tarfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.github.client import (
    GitHubPublicClient,
    _filter_tree_blob_paths,
    _safe_extract_tarball,
    parse_github_repo_url,
)


@pytest.mark.parametrize(
    ("raw_url", "expected"),
    [
        ("https://github.com/pallets/flask", ("pallets", "flask")),
        ("https://github.com/pallets/flask.git", ("pallets", "flask")),
        ("https://github.com/tiangolo/fastapi/", ("tiangolo", "fastapi")),
        ("octocat/Hello-World", ("octocat", "Hello-World")),
    ],
)
def test_parse_github_repo_url_accepts_valid_public_inputs(
    raw_url: str,
    expected: tuple[str, str],
) -> None:
    """Valid public github.com URLs and owner/repo slugs parse cleanly."""
    assert parse_github_repo_url(raw_url) == expected


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "",
        "/etc/passwd",
        "C:\\Users\\secret\\repo",
        "file:///tmp/repo",
        "git@github.com:pallets/flask.git",
        "ssh://git@github.com/pallets/flask",
        "http://github.com/pallets/flask",
        "https://evil.example.com/pallets/flask",
        "https://github.com/only-owner",
        "https://github.com/owner/..",
    ],
)
def test_parse_github_repo_url_rejects_arbitrary_urls_and_local_paths(unsafe_url: str) -> None:
    """Local filesystem paths, SSH URLs, non-HTTPS, and non-GitHub hosts are rejected."""
    with pytest.raises(ValidationError):
        parse_github_repo_url(unsafe_url)


def test_safe_extract_tarball_blocks_path_traversal(tmp_path: Path) -> None:
    """Archive extraction rejects tar members attempting `..` path traversal."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo(name="../escape.txt")
        data = b"malicious"
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    buf.seek(0)

    with pytest.raises(ValidationError):
        _safe_extract_tarball(buf, tmp_path)


def test_filter_tree_blob_paths_skips_venv_secrets_and_large_datasets() -> None:
    """Tree fallback keeps project source/docs/manifests and drops .venv, CSVs, and secrets."""
    entries = [
        {"path": ".venv/Lib/site-packages/pkg/big.py", "type": "blob", "size": 1024},
        {"path": "node_modules/pkg/index.js", "type": "blob", "size": 500},
        {"path": ".env", "type": "blob", "size": 100},
        {"path": "package-lock.json", "type": "blob", "size": 50_000},
        {"path": "transactions.csv", "type": "blob", "size": 300_000},
        {"path": "huge.py", "type": "blob", "size": 2_000_000},
        {"path": "README.md", "type": "blob", "size": 400},
        {"path": "app.py", "type": "blob", "size": 1200},
        {"path": "model_metadata.json", "type": "blob", "size": 300},
    ]

    kept = _filter_tree_blob_paths(entries, max_file_bytes=512 * 1024, limit=50)
    assert kept == ["README.md", "model_metadata.json", "app.py"]


async def test_oversized_tarball_falls_back_to_filtered_git_tree_download(tmp_path: Path) -> None:
    """Archives exceeding max_repo_archive_bytes switch to filtered Git tree download."""
    settings = Settings(max_repo_archive_bytes=100, max_file_bytes=10_000)
    client = GitHubPublicClient(settings)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/tarball/" in url:
            return httpx.Response(200, content=b"x" * 256)
        if "/git/trees/" in url:
            return httpx.Response(
                200,
                json={
                    "truncated": False,
                    "tree": [
                        {"path": ".venv/ignored.py", "type": "blob", "size": 50},
                        {"path": "data.csv", "type": "blob", "size": 500},
                        {"path": "app.py", "type": "blob", "size": 24},
                        {"path": "README.md", "type": "blob", "size": 12},
                    ],
                },
            )
        if url.startswith("https://raw.githubusercontent.com/") and url.endswith("/app.py"):
            return httpx.Response(200, content=b"def predict():\n    return 1\n")
        if url.startswith("https://raw.githubusercontent.com/") and url.endswith("/README.md"):
            return httpx.Response(200, content=b"# Fraud App\n")
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def _patched_client(**kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(**kwargs)

    with patch("app.github.client.httpx.AsyncClient", side_effect=_patched_client):
        root = await client.download_and_extract_tarball(
            "harsha1022",
            "fraud-transaction-detection",
            "abc1234",
            tmp_path,
        )

    assert (root / "app.py").read_text(encoding="utf-8") == "def predict():\n    return 1\n"
    assert (root / "README.md").read_text(encoding="utf-8") == "# Fraud App\n"
    assert not (root / ".venv").exists()
    assert not (root / "data.csv").exists()
