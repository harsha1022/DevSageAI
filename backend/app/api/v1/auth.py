"""Authentication API endpoints."""

from typing import Any

from fastapi import APIRouter, Depends, status
from pymongo.asynchronous.database import AsyncDatabase

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_database
from app.repositories.user_repository import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserPublic
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


def _get_auth_service(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
    settings: Settings = Depends(get_settings),
) -> AuthService:
    return AuthService(UserRepository(db), settings)


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new developer account",
)
async def register(
    payload: RegisterRequest,
    service: AuthService = Depends(_get_auth_service),
) -> TokenResponse:
    """Register a user and return a JWT bearer token."""
    return await service.register(payload)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate and obtain a JWT token",
)
async def login(
    payload: LoginRequest,
    service: AuthService = Depends(_get_auth_service),
) -> TokenResponse:
    """Authenticate with email and password."""
    return await service.login(payload)


@router.post("/logout", summary="Log out current session")
async def logout(_current_user: UserPublic = Depends(get_current_user)) -> dict[str, str]:
    """Acknowledge client-side JWT token discard."""
    return {"message": "Logged out successfully"}


@router.get("/me", response_model=UserPublic, summary="Get authenticated user profile")
async def get_me(current_user: UserPublic = Depends(get_current_user)) -> UserPublic:
    """Return the authenticated developer's profile."""
    return current_user
