"""Configuration and secret redaction tests."""

from pathlib import Path

from app.core.config import Settings
from app.core.logging import redact_secrets, sanitize_log_context


def test_settings_parses_comma_separated_cors_origins(tmp_path: Path) -> None:
    """Comma-separated CORS strings parse cleanly both directly and from a .env file."""
    settings = Settings(cors_origins="http://localhost:5173, https://app.devsage.local")
    assert settings.cors_origins == ["http://localhost:5173", "https://app.devsage.local"]

    env_file = tmp_path / ".env"
    env_file.write_text(
        'CORS_ORIGINS="http://localhost:5173,http://127.0.0.1:5173"\n',
        encoding="utf-8",
    )
    loaded = Settings(_env_file=env_file)
    assert loaded.cors_origins == ["http://localhost:5173", "http://127.0.0.1:5173"]


def test_redact_secrets_masks_tokens_and_mongodb_credentials() -> None:
    """Common API keys, bearer tokens, and MongoDB passwords are redacted."""
    raw = (
        "Authorization: Bearer abcdef123456 "
        "openai=sk-test1234567890 "
        "mongo=mongodb+srv://devuser:supersecret@cluster0.mongodb.net/devsage"
    )
    redacted = redact_secrets(raw)
    assert "abcdef123456" not in redacted
    assert "sk-test1234567890" not in redacted
    assert "supersecret" not in redacted
    assert "mongodb+srv://devuser:***@cluster0.mongodb.net/devsage" in redacted


def test_sanitize_log_context_masks_sensitive_keys() -> None:
    """Sensitive keys in structured log dictionaries are masked."""
    sanitized = sanitize_log_context(
        {"user": "alice", "api_key": "secret-value", "mongodb_uri": "mongodb://u:p@host"}
    )
    assert sanitized["user"] == "alice"
    assert sanitized["api_key"] == "***"
    assert sanitized["mongodb_uri"] == "***"
