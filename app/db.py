"""SQLite connection management, schema initialization, and parameterized queries."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from flask import current_app, g

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS attempts (
    id TEXT PRIMARY KEY,
    user_id INTEGER NULL REFERENCES users(id) ON DELETE CASCADE,
    owner_token TEXT NOT NULL,
    quiz_id TEXT NOT NULL,
    quiz_title TEXT NOT NULL,
    question_order_json TEXT NOT NULL,
    option_orders_json TEXT NOT NULL,
    current_index INTEGER NOT NULL DEFAULT 0,
    total_questions INTEGER NOT NULL,
    pass_mark REAL NOT NULL,
    time_limit_sec INTEGER NULL,
    status TEXT NOT NULL,
    score INTEGER NULL,
    percentage REAL NULL,
    passed INTEGER NULL,
    started_at REAL NOT NULL,
    finished_at REAL NULL,
    duration_sec INTEGER NULL,
    last_idempotency_key TEXT NULL,
    last_answer_response_json TEXT NULL
);

CREATE TABLE IF NOT EXISTS attempt_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id TEXT NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
    question_id TEXT NOT NULL,
    selected_option_id TEXT NOT NULL,
    is_correct INTEGER NOT NULL,
    answered_at REAL NOT NULL,
    UNIQUE(attempt_id, question_id)
);

CREATE INDEX IF NOT EXISTS idx_attempts_user_finished
    ON attempts(user_id, finished_at DESC);

CREATE INDEX IF NOT EXISTS idx_attempts_owner_token
    ON attempts(owner_token);

CREATE INDEX IF NOT EXISTS idx_attempt_answers_attempt_id
    ON attempt_answers(attempt_id);
"""


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str) -> None:
    """Create database schema if it does not already exist."""
    conn = _connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()


def get_db() -> sqlite3.Connection:
    """Return the per-request SQLite connection."""
    db = g.get("db")
    if db is None:
        db = _connect(str(current_app.config["DATABASE"]))
        g.db = db
    assert isinstance(db, sqlite3.Connection)
    return db


def close_db(_error: BaseException | None = None) -> None:
    """Close the per-request SQLite connection on teardown."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


# ---------------------------------------------------------------------------
# User queries
# ---------------------------------------------------------------------------


def create_user(
    db: sqlite3.Connection,
    username: str,
    password_hash: str,
    created_at: float,
) -> int:
    """Insert a new user and return their primary key."""
    cursor = db.execute(
        "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
        (username, password_hash, created_at),
    )
    db.commit()
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def get_user_by_username(db: sqlite3.Connection, username: str) -> sqlite3.Row | None:
    """Fetch a user row by username (case-insensitive via COLLATE NOCASE)."""
    row = db.execute(
        "SELECT id, username, password_hash, created_at FROM users WHERE username = ?",
        (username,),
    ).fetchone()
    return row if isinstance(row, sqlite3.Row) else None


def get_user_by_id(db: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    """Fetch a user row by primary key."""
    row = db.execute(
        "SELECT id, username, created_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    return row if isinstance(row, sqlite3.Row) else None


def delete_user_and_attempts(db: sqlite3.Connection, user_id: int) -> None:
    """Delete a user and all associated quiz attempts."""
    # Foreign keys with ON DELETE CASCADE also clean up attempts & answers,
    # and explicit cleanup guarantees deletion even on older SQLite setups.
    db.execute("DELETE FROM attempts WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    db.commit()


# ---------------------------------------------------------------------------
# Attempt & answer queries
# ---------------------------------------------------------------------------


def create_attempt(
    db: sqlite3.Connection,
    *,
    attempt_id: str,
    user_id: int | None,
    owner_token: str,
    quiz_id: str,
    quiz_title: str,
    question_order: list[str],
    option_orders: dict[str, list[str]],
    total_questions: int,
    pass_mark: float,
    time_limit_sec: int | None,
    started_at: float,
) -> None:
    """Persist a newly started quiz attempt."""
    db.execute(
        """
        INSERT INTO attempts (
            id, user_id, owner_token, quiz_id, quiz_title,
            question_order_json, option_orders_json, current_index,
            total_questions, pass_mark, time_limit_sec, status, started_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, 'active', ?)
        """,
        (
            attempt_id,
            user_id,
            owner_token,
            quiz_id,
            quiz_title,
            json.dumps(question_order),
            json.dumps(option_orders),
            total_questions,
            pass_mark,
            time_limit_sec,
            started_at,
        ),
    )
    db.commit()


def get_attempt_for_owner(
    db: sqlite3.Connection,
    attempt_id: str,
    user_id: int | None,
    owner_token: str,
) -> sqlite3.Row | None:
    """Fetch an attempt only if owned by the current logged-in user or guest session."""
    if user_id is not None:
        row = db.execute(
            """
            SELECT * FROM attempts
            WHERE id = ? AND (user_id = ? OR (user_id IS NULL AND owner_token = ?))
            """,
            (attempt_id, user_id, owner_token),
        ).fetchone()
    else:
        row = db.execute(
            "SELECT * FROM attempts WHERE id = ? AND user_id IS NULL AND owner_token = ?",
            (attempt_id, owner_token),
        ).fetchone()
    return row if isinstance(row, sqlite3.Row) else None


def claim_guest_attempts(
    db: sqlite3.Connection,
    user_id: int,
    old_owner_token: str,
    new_owner_token: str,
) -> int:
    """Attach unowned attempts from a pre-login session to the authenticated user."""
    cursor = db.execute(
        """
        UPDATE attempts
        SET user_id = ?, owner_token = ?
        WHERE user_id IS NULL AND owner_token = ?
        """,
        (user_id, new_owner_token, old_owner_token),
    )
    db.commit()
    return int(cursor.rowcount)


def record_answer_and_advance(
    db: sqlite3.Connection,
    *,
    attempt_id: str,
    question_id: str,
    selected_option_id: str,
    is_correct: bool,
    answered_at: float,
    new_index: int,
    idempotency_key: str | None,
    response_payload: dict[str, Any],
) -> None:
    """Insert an answer row and update attempt progress atomically."""
    db.execute(
        """
        INSERT INTO attempt_answers (
            attempt_id, question_id, selected_option_id, is_correct, answered_at
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (attempt_id, question_id, selected_option_id, int(is_correct), answered_at),
    )
    db.execute(
        """
        UPDATE attempts
        SET current_index = ?,
            last_idempotency_key = ?,
            last_answer_response_json = ?
        WHERE id = ?
        """,
        (new_index, idempotency_key, json.dumps(response_payload), attempt_id),
    )
    db.commit()


def get_answered_flags(db: sqlite3.Connection, attempt_id: str) -> list[bool]:
    """Return ordered list of booleans indicating correctness for recorded answers."""
    rows = db.execute(
        "SELECT is_correct FROM attempt_answers WHERE attempt_id = ? ORDER BY id ASC",
        (attempt_id,),
    ).fetchall()
    return [bool(row["is_correct"]) for row in rows]


def finalize_attempt(
    db: sqlite3.Connection,
    *,
    attempt_id: str,
    status: str,
    score: int,
    percentage: float,
    passed: bool,
    finished_at: float,
    duration_sec: int,
) -> None:
    """Mark an attempt completed or expired and persist computed score metrics."""
    db.execute(
        """
        UPDATE attempts
        SET status = ?,
            score = ?,
            percentage = ?,
            passed = ?,
            finished_at = ?,
            duration_sec = ?
        WHERE id = ?
        """,
        (status, score, percentage, int(passed), finished_at, duration_sec, attempt_id),
    )
    db.commit()


# ---------------------------------------------------------------------------
# Dashboard queries
# ---------------------------------------------------------------------------


def count_user_attempts(db: sqlite3.Connection, user_id: int) -> int:
    """Count finished (completed or expired) attempts for a user."""
    row = db.execute(
        """
        SELECT COUNT(*) AS cnt FROM attempts
        WHERE user_id = ? AND status IN ('completed', 'expired')
        """,
        (user_id,),
    ).fetchone()
    return int(row["cnt"]) if row is not None else 0


def get_user_attempts_paginated(
    db: sqlite3.Connection,
    user_id: int,
    limit: int,
    offset: int,
) -> list[sqlite3.Row]:
    """Return newest-first finished attempts for a user."""
    rows = db.execute(
        """
        SELECT id, quiz_id, quiz_title, score, total_questions,
               percentage, pass_mark, passed, duration_sec, status, finished_at
        FROM attempts
        WHERE user_id = ? AND status IN ('completed', 'expired')
        ORDER BY finished_at DESC, rowid DESC
        LIMIT ? OFFSET ?
        """,
        (user_id, limit, offset),
    ).fetchall()
    return [r for r in rows if isinstance(r, sqlite3.Row)]


def get_user_best_scores(db: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    """Return each attempted quiz's best percentage and attempt count for a user."""
    rows = db.execute(
        """
        SELECT quiz_id,
               MAX(quiz_title) AS quiz_title,
               MAX(percentage) AS best_percentage,
               MAX(score) AS best_score,
               MAX(total_questions) AS total_questions,
               COUNT(*) AS attempt_count
        FROM attempts
        WHERE user_id = ? AND status IN ('completed', 'expired')
        GROUP BY quiz_id
        ORDER BY quiz_title ASC
        """,
        (user_id,),
    ).fetchall()
    return [r for r in rows if isinstance(r, sqlite3.Row)]


def get_user_chart_series(db: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    """Return chronological percentage points per quiz for the dashboard SVG chart."""
    rows = db.execute(
        """
        SELECT quiz_id, quiz_title, percentage, finished_at
        FROM attempts
        WHERE user_id = ? AND status IN ('completed', 'expired')
        ORDER BY finished_at ASC, rowid ASC
        """,
        (user_id,),
    ).fetchall()
    return [r for r in rows if isinstance(r, sqlite3.Row)]
