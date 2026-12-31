"""Authentication, password hashing, CSRF protection, session helpers, and rate limiting."""

from __future__ import annotations

import hmac
import math
import secrets
import sqlite3
from collections import defaultdict, deque
from collections.abc import Callable
from functools import wraps
from typing import Any, ParamSpec, TypeVar

from flask import Response, current_app, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from app.config import (
    ERR_AUTH_REQUIRED,
    ERR_CSRF_INVALID,
    ERR_JSON_REQUIRED,
    MAX_PASSWORD_LEN,
    MIN_PASSWORD_LEN,
    RATE_LIMIT_MAX_ATTEMPTS,
    RATE_LIMIT_WINDOW_SEC,
    USERNAME_PATTERN,
)

P = ParamSpec("P")
R = TypeVar("R")

# Precomputed dummy hash used when a username does not exist so login timing
# stays close to a real password verification.
_DUMMY_PASSWORD_HASH: str = generate_password_hash("dummy-timing-equalization-password")


class ValidationError(ValueError):
    """Raised when user-supplied registration or login input fails validation."""


class RateLimiter:
    """In-memory sliding-window rate limiter with an injectable clock."""

    def __init__(
        self,
        max_attempts: int = RATE_LIMIT_MAX_ATTEMPTS,
        window_sec: int = RATE_LIMIT_WINDOW_SEC,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_sec = window_sec
        self._clock = clock
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def set_clock(self, clock: Callable[[], float]) -> None:
        """Replace the clock function (used by app factory / tests)."""
        self._clock = clock

    def _now(self) -> float:
        assert self._clock is not None
        return self._clock()

    def _prune(self, key: str, now: float) -> deque[float]:
        bucket = self._buckets[key]
        cutoff = now - self.window_sec
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def retry_after_seconds(self, keys: list[str]) -> int | None:
        """Return seconds until retry if any key is currently rate-limited, else None."""
        now = self._now()
        max_wait = 0
        for key in keys:
            bucket = self._prune(key, now)
            if len(bucket) >= self.max_attempts:
                wait = max(1, math.ceil((bucket[0] + self.window_sec) - now))
                max_wait = max(max_wait, wait)
        return max_wait if max_wait > 0 else None

    def record_failure(self, keys: list[str]) -> None:
        """Record a failed attempt against each rate-limit key."""
        now = self._now()
        for key in keys:
            bucket = self._prune(key, now)
            bucket.append(now)

    def reset(self, keys: list[str]) -> None:
        """Clear recorded failures for keys (e.g. after a successful login)."""
        for key in keys:
            self._buckets.pop(key, None)


def hash_password(password: str) -> str:
    """Hash a plaintext password using Werkzeug's salted strong KDF."""
    return generate_password_hash(password)


def verify_credentials(user_row: sqlite3.Row | None, password: str) -> bool:
    """Verify password against user row, running a dummy check if user is absent."""
    stored_hash = str(user_row["password_hash"]) if user_row is not None else _DUMMY_PASSWORD_HASH
    is_valid = check_password_hash(stored_hash, password)
    return user_row is not None and is_valid


def validate_username(raw_username: Any) -> str:
    """Validate and return an ASCII alphanumeric/underscore username (3-30 chars)."""
    if not isinstance(raw_username, str):
        raise ValidationError("Username must be a string.")
    if not USERNAME_PATTERN.fullmatch(raw_username):
        raise ValidationError(
            "Username must be 3 to 30 characters using only ASCII letters, digits, and '_'."
        )
    return raw_username


def validate_password(raw_password: Any) -> str:
    """Validate password length (10-128 characters)."""
    if not isinstance(raw_password, str):
        raise ValidationError("Password must be a string.")
    if len(raw_password) < MIN_PASSWORD_LEN or len(raw_password) > MAX_PASSWORD_LEN:
        raise ValidationError(
            f"Password must be between {MIN_PASSWORD_LEN} and {MAX_PASSWORD_LEN} characters."
        )
    return raw_password


def ensure_session_tokens() -> tuple[str, str]:
    """Ensure the session has an owner_token and a CSRF token, returning both."""
    owner_token = session.get("owner_token")
    if not isinstance(owner_token, str) or not owner_token:
        owner_token = secrets.token_urlsafe(24)
        session["owner_token"] = owner_token

    csrf_token = session.get("csrf_token")
    if not isinstance(csrf_token, str) or not csrf_token:
        csrf_token = secrets.token_urlsafe(32)
        session["csrf_token"] = csrf_token

    return owner_token, csrf_token


def rotate_session_on_login(user_id: int) -> tuple[str | None, str, str]:
    """Rotate session state on authentication to prevent session fixation.

    Returns (old_owner_token, new_owner_token, new_csrf_token).
    """
    old_owner_token = session.get("owner_token")
    old_token_str = old_owner_token if isinstance(old_owner_token, str) else None

    session.clear()
    session.permanent = True
    new_owner_token = secrets.token_urlsafe(24)
    new_csrf_token = secrets.token_urlsafe(32)
    session["user_id"] = user_id
    session["owner_token"] = new_owner_token
    session["csrf_token"] = new_csrf_token
    return old_token_str, new_owner_token, new_csrf_token


def get_current_user_id() -> int | None:
    """Return authenticated user_id from session or None for guests."""
    uid = session.get("user_id")
    return uid if isinstance(uid, int) and not isinstance(uid, bool) else None


def get_owner_identity() -> tuple[int | None, str]:
    """Return (user_id, owner_token) for scoping quiz attempts."""
    owner_token, _ = ensure_session_tokens()
    return get_current_user_id(), owner_token


def get_client_ip() -> str:
    """Return the client IP address for rate-limiting."""
    return request.remote_addr or "unknown"


def require_json_and_csrf(func: Callable[P, R]) -> Callable[P, R | tuple[Response, int]]:
    """Enforce application/json Content-Type and session-bound X-CSRF-Token header."""

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R | tuple[Response, int]:
        if not request.is_json:
            return jsonify({"error": ERR_JSON_REQUIRED}), 415
        expected_token = session.get("csrf_token")
        provided_token = request.headers.get("X-CSRF-Token")
        if (
            not isinstance(expected_token, str)
            or not expected_token
            or not isinstance(provided_token, str)
            or not hmac.compare_digest(expected_token, provided_token)
        ):
            return jsonify({"error": ERR_CSRF_INVALID}), 403
        return func(*args, **kwargs)

    return wrapper


def require_auth(func: Callable[P, R]) -> Callable[P, R | tuple[Response, int]]:
    """Require an authenticated user session."""

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R | tuple[Response, int]:
        if get_current_user_id() is None:
            return jsonify({"error": ERR_AUTH_REQUIRED}), 401
        return func(*args, **kwargs)

    return wrapper


def get_now() -> float:
    """Return current Unix timestamp from the app's injectable clock."""
    clock = current_app.config["CLOCK"]
    assert callable(clock)
    return float(clock())
