"""Shared FastAPI dependencies for auth and database repositories."""

from typing import Any

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pymongo.asynchronous.database import AsyncDatabase

from app.core.config import Settings, get_settings
from app.core.database import get_database
from app.core.exceptions import AuthenticationError
from app.core.security import decode_access_token
from app.repositories.user_repository import UserRepository
from app.schemas.auth import UserPublic
from app.services.auth_service import to_user_public

_bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
    settings: Settings = Depends(get_settings),
) -> UserPublic:
    """Validate the Bearer JWT and load the authenticated user."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Missing bearer authentication token")

    claims = decode_access_token(credentials.credentials, settings)
    user_repo = UserRepository(db)
    user_doc = await user_repo.get_by_id(str(claims["sub"]))
    if user_doc is None:
        raise AuthenticationError("User account no longer exists")
    return to_user_public(user_doc)
