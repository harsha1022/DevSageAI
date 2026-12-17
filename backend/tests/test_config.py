"""Configuration and secret redaction tests."""

from app.core.config import Settings
from app.core.logging import redact_secrets, sanitize_log_context


def test_settings_parses_comma_separated_cors_origins() -> None:
    """Comma-separated CORS strings parse into a clean list of origins."""
    settings = Settings(cors_origins="http://localhost:5173, https://app.devsage.local")
    assert settings.cors_origins == ["http://localhost:5173", "https://app.devsage.local"]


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
