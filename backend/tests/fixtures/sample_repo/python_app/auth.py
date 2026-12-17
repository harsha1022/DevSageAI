"""Sample Python authentication module for parser and ingestion tests."""

import hashlib
import hmac
from datetime import UTC, datetime


class AuthManager:
    """Manages session tokens for sample repository tests."""

    def __init__(self, secret: str) -> None:
        self._secret = secret.encode("utf-8")

    def sign_token(self, user_id: str) -> str:
        """Create an HMAC-SHA256 signature for a user ID."""
        timestamp = int(datetime.now(UTC).timestamp())
        payload = f"{user_id}:{timestamp}"
        sig = hmac.new(self._secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}:{sig}"

    def verify_token(self, token: str) -> bool:
        """Verify a signed token."""
        parts = token.split(":")
        if len(parts) != 3:
            return False
        payload = f"{parts[0]}:{parts[1]}"
        expected = hmac.new(self._secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, parts[2])


def create_session(manager: AuthManager, user_id: str) -> dict[str, str]:
    """Create a session dictionary."""
    return {"user_id": user_id, "token": manager.sign_token(user_id)}
