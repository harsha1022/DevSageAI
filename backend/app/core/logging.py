"""Structured logging configuration with secret redaction."""

import logging
import re
import sys
from typing import Any

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE),
    re.compile(r"(sk-[A-Za-z0-9]{10,})"),
    re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(gh[pousr]_[A-Za-z0-9]{10,})"),
    re.compile(r"(mongodb(?:\+srv)?://[^:\s]+:)[^@\s]+(@)", re.IGNORECASE),
)


def redact_secrets(text: str) -> str:
    """Mask common credential patterns before writing log output."""
    redacted = text
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 2:
            redacted = pattern.sub(r"\1***\2", redacted)
        else:
            redacted = pattern.sub("***", redacted)
    return redacted


class SecretRedactingFilter(logging.Filter):
    """Logging filter that redacts credentials from log messages and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(arg) if isinstance(arg, str) else arg for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger formatting and secret redaction."""
    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    handler = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    handler.setFormatter(formatter)
    handler.addFilter(SecretRedactingFilter())

    root_logger.handlers.clear()
    root_logger.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    """Return a module-scoped logger."""
    return logging.getLogger(name)


def sanitize_log_context(context: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a dictionary with sensitive keys masked."""
    sensitive_keys = {"password", "token", "secret", "api_key", "authorization", "uri"}
    sanitized: dict[str, Any] = {}
    for key, value in context.items():
        if any(s in key.lower() for s in sensitive_keys):
            sanitized[key] = "***"
        elif isinstance(value, str):
            sanitized[key] = redact_secrets(value)
        else:
            sanitized[key] = value
    return sanitized
