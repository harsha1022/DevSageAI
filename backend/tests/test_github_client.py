"""GitHub URL validation and archive safety tests."""

import io
import tarfile
from pathlib import Path

import pytest
from app.core.exceptions import ValidationError
from app.github.client import _safe_extract_tarball, parse_github_repo_url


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
