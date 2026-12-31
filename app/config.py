"""Central configuration constants, limits, and standard messages."""

from __future__ import annotations

import re

# Scoring and quiz lifecycle defaults
DEFAULT_PASS_MARK: float = 70.0
DEFAULT_ATTEMPT_EXPIRY_SEC: int = 3600  # 1 hour for untimed quizzes
MAX_QUIZ_TIME_LIMIT_SEC: int = 86400  # 24 hours sanity cap

# Session and security settings
SESSION_LIFETIME_SEC: int = 7200  # 2 hours
DEV_SECRET_KEY: str = "dev-only-insecure-secret-change-me"

# Account validation limits
MIN_USERNAME_LEN: int = 3
MAX_USERNAME_LEN: int = 30
USERNAME_PATTERN: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_]{3,30}$")
MIN_PASSWORD_LEN: int = 10
MAX_PASSWORD_LEN: int = 128

# Rate limiting (per IP and per username)
RATE_LIMIT_MAX_ATTEMPTS: int = 5
RATE_LIMIT_WINDOW_SEC: int = 60

# Question bank validation limits
REQUIRED_OPTION_COUNT: int = 4
MAX_QUIZ_ID_LEN: int = 64
MAX_QUIZ_TITLE_LEN: int = 120
MAX_QUIZ_DESC_LEN: int = 300
MAX_QUESTION_ID_LEN: int = 64
MAX_QUESTION_TEXT_LEN: int = 500
MAX_CODE_LEN: int = 2000
MAX_OPTION_ID_LEN: int = 32
MAX_OPTION_TEXT_LEN: int = 300
MAX_EXPLANATION_LEN: int = 500

# Dashboard pagination
DEFAULT_PAGE_SIZE: int = 10
MAX_PAGE_SIZE: int = 50

# Standard messages
ERR_INVALID_CREDENTIALS: str = "Invalid username or password."
ERR_AUTH_REQUIRED: str = "Authentication required."
ERR_CSRF_INVALID: str = "Missing or invalid CSRF token."
ERR_JSON_REQUIRED: str = "Content-Type must be application/json."
ERR_ATTEMPT_NOT_FOUND: str = "Quiz attempt not found."
