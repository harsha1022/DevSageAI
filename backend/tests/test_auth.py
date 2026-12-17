"""Authentication endpoint and JWT security tests."""

from collections.abc import AsyncIterator

import pytest
from app.core.database import get_database
from app.main import create_app
from httpx import ASGITransport, AsyncClient

from tests.in_memory_db import InMemoryDatabase


@pytest.fixture
async def auth_client() -> AsyncIterator[AsyncClient]:
    """Async test client wired to an isolated in-memory database."""
    db = InMemoryDatabase()
    app = create_app()
    app.dependency_overrides[get_database] = lambda: db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


async def test_register_login_and_me_flow(auth_client: AsyncClient) -> None:
    """User can register, inspect profile, and log in without leaking passwordHash."""
    register_resp = await auth_client.post(
        "/api/v1/auth/register",
        json={
            "name": "Ada Lovelace",
            "email": "Ada@Example.com",
            "password": "StrongPassword123!",
        },
    )
    assert register_resp.status_code == 201
    reg_data = register_resp.json()
    assert reg_data["token_type"] == "bearer"
    assert reg_data["user"]["email"] == "ada@example.com"
    assert "passwordHash" not in reg_data["user"]
    assert "password" not in reg_data["user"]

    token = reg_data["access_token"]
    me_resp = await auth_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "ada@example.com"

    login_resp = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": "ada@example.com", "password": "StrongPassword123!"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["user"]["user_id"] == reg_data["user"]["user_id"]


async def test_duplicate_email_returns_conflict(auth_client: AsyncClient) -> None:
    """Registering a duplicate email returns 409 Conflict."""
    payload = {
        "name": "Grace Hopper",
        "email": "grace@example.com",
        "password": "StrongPassword123!",
    }
    first = await auth_client.post("/api/v1/auth/register", json=payload)
    assert first.status_code == 201

    second = await auth_client.post("/api/v1/auth/register", json=payload)
    assert second.status_code == 409


async def test_invalid_login_and_unauthenticated_access_rejected(auth_client: AsyncClient) -> None:
    """Invalid passwords and missing/invalid JWT tokens return 401."""
    await auth_client.post(
        "/api/v1/auth/register",
        json={"name": "Alan", "email": "alan@example.com", "password": "CorrectPassword1!"},
    )

    bad_login = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": "alan@example.com", "password": "WrongPassword"},
    )
    assert bad_login.status_code == 401

    no_token = await auth_client.get("/api/v1/auth/me")
    assert no_token.status_code == 401

    bad_token = await auth_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer not-a-valid-jwt"},
    )
    assert bad_token.status_code == 401
