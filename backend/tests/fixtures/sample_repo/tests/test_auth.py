"""Sample pytest file verifying test-file detection."""

from python_app.auth import AuthManager, create_session


def test_create_session_generates_valid_token() -> None:
    manager = AuthManager("unit-test-secret")
    session = create_session(manager, "user-42")
    assert manager.verify_token(session["token"]) is True
