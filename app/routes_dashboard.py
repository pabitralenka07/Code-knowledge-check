"""Dashboard route returning paginated attempt history and per-quiz best scores."""

from __future__ import annotations

import math
from typing import Any

from flask import Blueprint, Response, jsonify, request

from app.auth import get_current_user_id, require_auth
from app.config import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from app.db import (
    count_user_attempts,
    get_db,
    get_user_attempts_paginated,
    get_user_best_scores,
    get_user_chart_series,
)
from app.scoring import format_duration

bp = Blueprint("dashboard", __name__, url_prefix="/api")


def _parse_positive_int(raw: str | None, default: int) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value >= 1 else default


@bp.get("/dashboard")
@require_auth
def get_dashboard() -> tuple[Response, int]:
    """Return paginated attempt history, best scores, and chart series for current user."""
    user_id = get_current_user_id()
    assert user_id is not None

    page = _parse_positive_int(request.args.get("page"), 1)
    per_page = min(
        _parse_positive_int(request.args.get("per_page"), DEFAULT_PAGE_SIZE),
        MAX_PAGE_SIZE,
    )

    db = get_db()
    total_attempts = count_user_attempts(db, user_id)
    total_pages = max(1, math.ceil(total_attempts / per_page))
    page = min(page, total_pages)
    offset = (page - 1) * per_page

    attempt_rows = get_user_attempts_paginated(db, user_id, limit=per_page, offset=offset)
    best_rows = get_user_best_scores(db, user_id)
    chart_rows = get_user_chart_series(db, user_id)

    attempts: list[dict[str, Any]] = []
    for row in attempt_rows:
        duration_sec = int(row["duration_sec"] or 0)
        attempts.append(
            {
                "attemptId": str(row["id"]),
                "quizId": str(row["quiz_id"]),
                "quizTitle": str(row["quiz_title"]),
                "score": int(row["score"] or 0),
                "total": int(row["total_questions"]),
                "percentage": float(row["percentage"] or 0.0),
                "passMark": float(row["pass_mark"]),
                "passed": bool(row["passed"]),
                "durationSec": duration_sec,
                "durationFormatted": format_duration(duration_sec),
                "status": str(row["status"]),
                "finishedAt": float(row["finished_at"] or 0.0),
            }
        )

    best_scores = [
        {
            "quizId": str(row["quiz_id"]),
            "quizTitle": str(row["quiz_title"]),
            "bestPercentage": float(row["best_percentage"] or 0.0),
            "bestScore": int(row["best_score"] or 0),
            "total": int(row["total_questions"]),
            "attemptCount": int(row["attempt_count"]),
        }
        for row in best_rows
    ]

    chart_by_quiz: dict[str, dict[str, Any]] = {}
    for row in chart_rows:
        qid = str(row["quiz_id"])
        entry = chart_by_quiz.setdefault(
            qid,
            {
                "quizId": qid,
                "quizTitle": str(row["quiz_title"]),
                "points": [],
            },
        )
        entry["points"].append(
            {
                "percentage": float(row["percentage"] or 0.0),
                "finishedAt": float(row["finished_at"] or 0.0),
            }
        )

    return (
        jsonify(
            {
                "attempts": attempts,
                "bestScores": best_scores,
                "chartSeries": list(chart_by_quiz.values()),
                "totalAttempts": total_attempts,
                "page": page,
                "perPage": per_page,
                "totalPages": total_pages,
            }
        ),
        200,
    )
