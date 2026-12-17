"""Authentication business logic."""

from typing import Any

from app.core.config import Settings
from app.core.exceptions import AuthenticationError
from app.core.security import create_access_token, hash_password, verify_password
from app.repositories.user_repository import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserPublic


def to_user_public(user_doc: dict[str, Any]) -> UserPublic:
    """Map a MongoDB user document into a safe public schema."""
    return UserPublic(
        user_id=str(user_doc["userId"]),
        name=str(user_doc["name"]),
        email=str(user_doc["email"]),
        role=str(user_doc.get("role", "developer")),
        created_at=user_doc["createdAt"],
    )


class AuthService:
    """Handles user registration, authentication, and token issuance."""

    def __init__(self, user_repo: UserRepository, settings: Settings) -> None:
        self._user_repo = user_repo
        self._settings = settings

    async def register(self, payload: RegisterRequest) -> TokenResponse:
        """Create a new developer account and return an access token."""
        password_hash = hash_password(payload.password)
        user_doc = await self._user_repo.create_user(
            name=payload.name,
            email=str(payload.email),
            password_hash=password_hash,
        )
        token, expires_in = create_access_token(
            user_id=str(user_doc["userId"]),
            email=str(user_doc["email"]),
            settings=self._settings,
        )
        return TokenResponse(
            access_token=token,
            expires_in=expires_in,
            user=to_user_public(user_doc),
        )

    async def login(self, payload: LoginRequest) -> TokenResponse:
        """Verify user credentials and issue a JWT access token."""
        user_doc = await self._user_repo.get_by_email(str(payload.email))
        if not user_doc or not verify_password(payload.password, str(user_doc["passwordHash"])):
            raise AuthenticationError("Invalid email or password")

        token, expires_in = create_access_token(
            user_id=str(user_doc["userId"]),
            email=str(user_doc["email"]),
            settings=self._settings,
        )
        return TokenResponse(
            access_token=token,
            expires_in=expires_in,
            user=to_user_public(user_doc),
        )
