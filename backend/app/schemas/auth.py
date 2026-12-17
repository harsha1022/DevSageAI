"""Authentication request and response schemas."""

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    """Payload for registering a new developer account."""

    name: str = Field(min_length=2, max_length=80)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    """Payload for authenticating an existing account."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserPublic(BaseModel):
    """Safe public representation of a user (never includes passwordHash)."""

    user_id: str
    name: str
    email: EmailStr
    role: str = "developer"
    created_at: datetime


class TokenResponse(BaseModel):
    """JWT access token response returned on login or registration."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserPublic
