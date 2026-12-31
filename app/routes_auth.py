"""Authentication routes: register, login, logout, session info, and account deletion."""

from __future__ import annotations

import sqlite3

from flask import Blueprint, Response, current_app, jsonify, request, session

from app.auth import (
    RateLimiter,
    ValidationError,
    ensure_session_tokens,
    get_client_ip,
    get_current_user_id,
    get_now,
    hash_password,
    require_auth,
    require_json_and_csrf,
    rotate_session_on_login,
    validate_password,
    validate_username,
    verify_credentials,
)
from app.config import ERR_INVALID_CREDENTIALS
from app.db import (
    claim_guest_attempts,
    create_user,
    delete_user_and_attempts,
    get_db,
    get_user_by_id,
    get_user_by_username,
)

bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def _get_rate_limiter() -> RateLimiter:
    limiter = current_app.config["RATE_LIMITER"]
    assert isinstance(limiter, RateLimiter)
    return limiter


@bp.get("/me")
def me() -> tuple[Response, int]:
    """Return current session user (if authenticated) and the session CSRF token."""
    _, csrf_token = ensure_session_tokens()
    user_id = get_current_user_id()
    if user_id is None:
        return jsonify({"authenticated": False, "user": None, "csrfToken": csrf_token}), 200

    db = get_db()
    user_row = get_user_by_id(db, user_id)
    if user_row is None:
        session.clear()
        _, fresh_csrf = ensure_session_tokens()
        return jsonify({"authenticated": False, "user": None, "csrfToken": fresh_csrf}), 200

    return (
        jsonify(
            {
                "authenticated": True,
                "user": {"id": int(user_row["id"]), "username": str(user_row["username"])},
                "csrfToken": csrf_token,
            }
        ),
        200,
    )


@bp.post("/register")
@require_json_and_csrf
def register() -> tuple[Response, int]:
    """Register a new user account, rotate session, and claim any guest attempts."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    try:
        username = validate_username(data.get("username"))
        password = validate_password(data.get("password"))
    except ValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    db = get_db()
    if get_user_by_username(db, username) is not None:
        return jsonify({"error": "That username is already taken."}), 409

    pw_hash = hash_password(password)
    try:
        user_id = create_user(db, username=username, password_hash=pw_hash, created_at=get_now())
    except sqlite3.IntegrityError:
        return jsonify({"error": "That username is already taken."}), 409

    old_owner_token, new_owner_token, new_csrf = rotate_session_on_login(user_id)
    if old_owner_token:
        claim_guest_attempts(db, user_id, old_owner_token, new_owner_token)

    return (
        jsonify(
            {
                "user": {"id": user_id, "username": username},
                "csrfToken": new_csrf,
            }
        ),
        201,
    )


@bp.post("/login")
@require_json_and_csrf
def login() -> tuple[Response, int] | tuple[Response, int, dict[str, str]]:
    """Authenticate an existing user with rate limiting and constant-ish timing."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    raw_username = data.get("username")
    raw_password = data.get("password")
    if not isinstance(raw_username, str) or not isinstance(raw_password, str):
        return jsonify({"error": "Username and password are required."}), 400

    username = raw_username.strip()
    if not username or not raw_password:
        return jsonify({"error": "Username and password are required."}), 400

    ip = get_client_ip()
    keys = [f"ip:{ip}", f"user:{username.lower()}"]
    limiter = _get_rate_limiter()
    retry_after = limiter.retry_after_seconds(keys)
    if retry_after is not None:
        return (
            jsonify(
                {"error": f"Too many login attempts. Please retry in {retry_after} seconds."}
            ),
            429,
            {"Retry-After": str(retry_after)},
        )

    db = get_db()
    user_row = get_user_by_username(db, username)
    if not verify_credentials(user_row, raw_password):
        limiter.record_failure(keys)
        return jsonify({"error": ERR_INVALID_CREDENTIALS}), 401

    assert user_row is not None
    limiter.reset(keys)
    user_id = int(user_row["id"])
    old_owner_token, new_owner_token, new_csrf = rotate_session_on_login(user_id)
    if old_owner_token:
        claim_guest_attempts(db, user_id, old_owner_token, new_owner_token)

    return (
        jsonify(
            {
                "user": {"id": user_id, "username": str(user_row["username"])},
                "csrfToken": new_csrf,
            }
        ),
        200,
    )


@bp.post("/logout")
@require_json_and_csrf
def logout() -> tuple[Response, int]:
    """Clear the authenticated session and issue fresh anonymous session tokens."""
    session.clear()
    _, csrf_token = ensure_session_tokens()
    return jsonify({"ok": True, "csrfToken": csrf_token}), 200


@bp.delete("/account")
@require_json_and_csrf
@require_auth
def delete_account() -> tuple[Response, int]:
    """Permanently delete the authenticated user and all their quiz attempts."""
    user_id = get_current_user_id()
    assert user_id is not None

    db = get_db()
    delete_user_and_attempts(db, user_id)
    session.clear()
    _, csrf_token = ensure_session_tokens()
    return jsonify({"deleted": True, "csrfToken": csrf_token}), 200
