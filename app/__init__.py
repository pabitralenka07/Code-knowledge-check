"""Flask application factory for the Quiz App."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

from flask import Flask, Response, render_template

from app.auth import RateLimiter, ensure_session_tokens
from app.config import (
    DEFAULT_ATTEMPT_EXPIRY_SEC,
    DEV_SECRET_KEY,
    RATE_LIMIT_MAX_ATTEMPTS,
    RATE_LIMIT_WINDOW_SEC,
    SESSION_LIFETIME_SEC,
)
from app.db import close_db, init_db
from app.quiz_loader import load_quizzes
from app.routes_auth import bp as auth_bp
from app.routes_dashboard import bp as dashboard_bp
from app.routes_quiz import bp as quiz_bp

_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def create_app(
    test_config: Mapping[str, Any] | None = None,
    *,
    clock: Callable[[], float] | None = None,
) -> Flask:
    """Create and configure the Flask application instance."""
    app = Flask(__name__, instance_relative_config=True)

    is_testing = bool(test_config.get("TESTING")) if test_config else False
    is_debug = bool(
        test_config.get("DEBUG")
        if test_config and "DEBUG" in test_config
        else os.environ.get("FLASK_DEBUG") in {"1", "true", "True"}
    )

    secret_key = (
        str(test_config["SECRET_KEY"])
        if test_config and "SECRET_KEY" in test_config
        else os.environ.get("SECRET_KEY", "")
    )
    if not secret_key:
        if is_debug or is_testing or app.debug or app.testing:
            secret_key = DEV_SECRET_KEY
        else:
            raise RuntimeError(
                "SECRET_KEY environment variable is required when running in production."
            )

    default_db_path = str(Path(app.instance_path) / "quiz_app.sqlite3")
    quizzes_dir = Path(__file__).resolve().parent / "data" / "quizzes"
    app_clock: Callable[[], float] = clock if clock is not None else time.time

    app.config.from_mapping(
        SECRET_KEY=secret_key,
        DATABASE=default_db_path,
        QUIZZES_DIR=str(quizzes_dir),
        DEFAULT_ATTEMPT_EXPIRY_SEC=DEFAULT_ATTEMPT_EXPIRY_SEC,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=not (is_debug or is_testing),
        PERMANENT_SESSION_LIFETIME=timedelta(seconds=SESSION_LIFETIME_SEC),
        CLOCK=app_clock,
    )

    if test_config is not None:
        app.config.from_mapping(test_config)

    # Ensure instance directory exists for SQLite file storage
    db_path = str(app.config["DATABASE"])
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    # Fail fast if question bank JSON files are invalid
    app.config["QUIZZES"] = load_quizzes(Path(str(app.config["QUIZZES_DIR"])))

    # Configure in-memory rate limiter with the app's clock
    app.config["RATE_LIMITER"] = RateLimiter(
        max_attempts=RATE_LIMIT_MAX_ATTEMPTS,
        window_sec=RATE_LIMIT_WINDOW_SEC,
        clock=app.config["CLOCK"],
    )

    init_db(db_path)
    app.teardown_appcontext(close_db)

    app.register_blueprint(quiz_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)

    @app.after_request
    def apply_security_headers(response: Response) -> Response:
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = _CSP_POLICY
        return response

    @app.get("/")
    def index() -> str:
        ensure_session_tokens()
        return render_template("index.html")

    return app
