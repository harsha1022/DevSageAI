"""File discovery, secret exclusion, Tree-sitter AST parsing, and chunker tests."""

from pathlib import Path

from app.chunker.code_chunker import build_code_chunks
from app.ingestion.discovery import DiscoveredFile, compute_sha256, discover_source_files
from app.parser.ast_parser import parse_source_file

FIXTURE_REPO = Path(__file__).parent / "fixtures" / "sample_repo"


def test_discover_source_files_filters_ignored_dirs_and_secrets(tmp_path: Path) -> None:
    """Discovery excludes node_modules, credentials.json, private keys, and .env files."""
    files, stats = discover_source_files(FIXTURE_REPO)
    discovered_paths = {f.file_path for f in files}

    assert "python_app/auth.py" in discovered_paths
    assert "tests/test_auth.py" in discovered_paths
    assert "web/client.ts" in discovered_paths
    assert "web/helper.js" in discovered_paths
    assert "java_app/OrderService.java" in discovered_paths

    # Ignored & sensitive files must never enter discovered files
    assert "node_modules/ignored_pkg/index.js" not in discovered_paths
    assert "config/credentials.json" not in discovered_paths
    assert "python_app/leaked_key.py" not in discovered_paths
    assert stats["excluded_sensitive"] >= 2

    # Explicitly verify `.env` and `node_modules/` exclusion in an isolated tmp_path
    (tmp_path / ".env").write_text("JWT_SECRET_KEY=topsecret\n", encoding="utf-8")
    ignored_dir = tmp_path / "node_modules" / "ignored_pkg"
    ignored_dir.mkdir(parents=True)
    (ignored_dir / "index.js").write_text("export const x = 1;\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")
    tmp_files, tmp_stats = discover_source_files(tmp_path)
    assert [f.file_path for f in tmp_files] == ["app.py"]
    assert tmp_stats["excluded_sensitive"] == 1
    assert tmp_stats["ignored_dirs"] == 1


def test_tree_sitter_extracts_python_js_ts_and_java_symbols() -> None:
    """Tree-sitter extracts classes, methods, functions, imports, and accurate line ranges."""
    files, _ = discover_source_files(FIXTURE_REPO)
    by_path = {f.file_path: f for f in files}

    py_parsed = parse_source_file(
        language="python",
        file_path="python_app/auth.py",
        content=by_path["python_app/auth.py"].content,
    )
    assert "import hashlib" in py_parsed.imports
    py_names = {(s.symbol_name, s.symbol_type, s.parent_symbol) for s in py_parsed.symbols}
    assert ("AuthManager", "class", None) in py_names
    assert ("sign_token", "method", "AuthManager") in py_names
    assert ("verify_token", "method", "AuthManager") in py_names
    assert ("create_session", "function", None) in py_names

    ts_parsed = parse_source_file(
        language="typescript",
        file_path="web/client.ts",
        content=by_path["web/client.ts"].content,
    )
    ts_names = {(s.symbol_name, s.symbol_type, s.parent_symbol) for s in ts_parsed.symbols}
    assert ("RepoSummary", "interface", None) in ts_names
    assert ("ApiClient", "class", None) in ts_names
    assert ("fetchSummary", "method", "ApiClient") in ts_names
    assert ("buildAuthHeader", "function", None) in ts_names

    js_parsed = parse_source_file(
        language="javascript",
        file_path="web/helper.js",
        content=by_path["web/helper.js"].content,
    )
    js_names = {(s.symbol_name, s.symbol_type, s.parent_symbol) for s in js_parsed.symbols}
    assert ("QueueWorker", "class", None) in js_names
    assert ("enqueue", "method", "QueueWorker") in js_names
    assert ("formatError", "function", None) in js_names

    java_parsed = parse_source_file(
        language="java",
        file_path="java_app/OrderService.java",
        content=by_path["java_app/OrderService.java"].content,
    )
    java_names = {(s.symbol_name, s.symbol_type, s.parent_symbol) for s in java_parsed.symbols}
    assert ("OrderService", "class", None) in java_names
    assert ("countItems", "method", "OrderService") in java_names


def test_chunker_subchunks_oversized_functions_with_exact_line_bounds() -> None:
    """Oversized functions split into overlapping subchunks preserving 1-indexed line bounds."""
    body_lines = ["def huge_workflow(x: int) -> int:"]
    body_lines.extend([f"    step_{i} = x + {i}" for i in range(1, 50)])
    body_lines.append("    return step_49")
    content = "\n".join(body_lines)

    discovered = DiscoveredFile(
        file_path="big.py",
        language="python",
        content=content,
        content_hash=compute_sha256(content),
        line_count=len(body_lines),
        is_test=False,
    )
    parsed = parse_source_file(language="python", file_path="big.py", content=content)
    chunks = build_code_chunks(
        discovered=discovered,
        parsed=parsed,
        max_chunk_lines=20,
        max_chunk_chars=2000,
        overlap_lines=5,
    )

    assert len(chunks) >= 3
    assert all(chunk.symbol_type == "subchunk" for chunk in chunks)
    assert all(chunk.parent_symbol == "huge_workflow" for chunk in chunks)
    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 20
    assert chunks[1].start_line == 16  # 5-line overlap with chunk 0
    assert chunks[-1].end_line == len(body_lines)


def test_discover_saves_readme_and_manifests_with_secret_filtering(tmp_path: Path) -> None:
    """Discovery saves README and manifest files while excluding ones with leaked secrets."""
    (tmp_path / "README.md").write_text("# Sample App\nExplains the app.\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"name":"demo"}\n', encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("fastapi>=0.115\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (tmp_path / "pom.xml").write_text(
        "<project><modelVersion>4.0.0</modelVersion></project>\n",
        encoding="utf-8",
    )
    (tmp_path / "Dockerfile").write_text("FROM python:3.12-slim\n", encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  api:\n    build: .\n",
        encoding="utf-8",
    )
    # Manifest containing a secret must still be excluded
    sub = tmp_path / "nested"
    sub.mkdir()
    (sub / "docker-compose.yml").write_text(
        "services:\n  db:\n    environment:\n      TOKEN: ghp_1234567890abcdefghij1234\n",
        encoding="utf-8",
    )

    discovered, stats = discover_source_files(tmp_path)
    by_path = {f.file_path: f for f in discovered}

    assert by_path["README.md"].file_kind == "readme"
    for manifest in (
        "package.json",
        "requirements.txt",
        "pyproject.toml",
        "pom.xml",
        "Dockerfile",
        "docker-compose.yml",
    ):
        assert manifest in by_path
        assert by_path[manifest].file_kind == "manifest"

    assert "nested/docker-compose.yml" not in by_path
    assert stats["excluded_sensitive"] >= 1


def test_discover_source_files_includes_data_json_but_skips_lockfiles(tmp_path: Path) -> None:
    """Discovery indexes JSON data files (like db.json) while ignoring lockfiles and credentials."""
    (tmp_path / "db.json").write_text(
        '{"tours": [{"id": 1, "name": "Jaipur"}]}\n', encoding="utf-8"
    )
    (tmp_path / "package-lock.json").write_text(
        '{"name":"demo","lockfileVersion":3}\n', encoding="utf-8"
    )
    (tmp_path / "credentials.json").write_text('{"client_secret":"demo"}\n', encoding="utf-8")

    discovered, _stats = discover_source_files(tmp_path)
    by_path = {f.file_path: f for f in discovered}

    assert "db.json" in by_path
    assert by_path["db.json"].language == "json"
    assert by_path["db.json"].file_kind == "manifest"
    assert "package-lock.json" not in by_path
    assert "credentials.json" not in by_path
