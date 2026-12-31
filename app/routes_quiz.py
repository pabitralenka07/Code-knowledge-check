"""Quiz routes: listing quizzes, starting attempts, answering questions, and results."""

from __future__ import annotations

import json
import random
import secrets
import sqlite3
from typing import Any

from flask import Blueprint, Response, current_app, jsonify, request

from app.auth import get_now, get_owner_identity, require_json_and_csrf
from app.config import DEFAULT_ATTEMPT_EXPIRY_SEC, ERR_ATTEMPT_NOT_FOUND
from app.db import (
    create_attempt,
    finalize_attempt,
    get_answered_flags,
    get_attempt_for_owner,
    get_db,
    record_answer_and_advance,
)
from app.quiz_loader import Question, Quiz
from app.scoring import compute_duration_sec, evaluate_attempt, format_duration

bp = Blueprint("quiz", __name__, url_prefix="/api")


def _get_quizzes() -> dict[str, Quiz]:
    quizzes = current_app.config["QUIZZES"]
    assert isinstance(quizzes, dict)
    return quizzes


def _serialize_question_for_client(
    question: Question,
    option_order: list[str],
    index: int,
) -> dict[str, Any]:
    """Serialize a question without leaking correctOptionId or explanation."""
    opt_map = question.option_map()
    return {
        "index": index,
        "id": question.id,
        "text": question.text,
        "code": question.code,
        "options": [
            {"id": opt_id, "text": opt_map[opt_id].text}
            for opt_id in option_order
            if opt_id in opt_map
        ],
    }


def _expiry_limit_sec(attempt: sqlite3.Row) -> int:
    limit = attempt["time_limit_sec"]
    if isinstance(limit, int) and not isinstance(limit, bool):
        return limit
    default_expiry = current_app.config["DEFAULT_ATTEMPT_EXPIRY_SEC"]
    return int(default_expiry) if isinstance(default_expiry, int) else DEFAULT_ATTEMPT_EXPIRY_SEC


def _finalize_if_expired(
    db: sqlite3.Connection,
    attempt: sqlite3.Row,
    now: float,
) -> sqlite3.Row:
    """If an active attempt exceeded its server deadline, finalize it as expired."""
    if attempt["status"] != "active":
        return attempt

    started_at = float(attempt["started_at"])
    expiry_limit = _expiry_limit_sec(attempt)
    if (now - started_at) <= expiry_limit:
        return attempt

    flags = get_answered_flags(db, str(attempt["id"]))
    finished_at = started_at + float(expiry_limit)
    evaluation = evaluate_attempt(
        results=flags,
        total_questions=int(attempt["total_questions"]),
        started_at=started_at,
        finished_at=finished_at,
        pass_mark=float(attempt["pass_mark"]),
    )
    finalize_attempt(
        db,
        attempt_id=str(attempt["id"]),
        status="expired",
        score=evaluation.score,
        percentage=evaluation.percentage,
        passed=evaluation.passed,
        finished_at=finished_at,
        duration_sec=evaluation.duration_sec,
    )
    user_id, owner_token = get_owner_identity()
    refreshed = get_attempt_for_owner(db, str(attempt["id"]), user_id, owner_token)
    assert refreshed is not None
    return refreshed


@bp.get("/quizzes")
def list_quizzes() -> tuple[Response, int]:
    """Return available quizzes without any answer or explanation data."""
    quizzes = _get_quizzes()
    payload = [
        {
            "id": q.id,
            "title": q.title,
            "description": q.description,
            "questionCount": len(q.questions),
            "passMark": q.pass_mark,
            "timeLimitSec": q.time_limit_sec,
        }
        for q in sorted(quizzes.values(), key=lambda item: item.title.lower())
    ]
    return jsonify({"quizzes": payload}), 200


@bp.post("/quizzes/<quiz_id>/start")
@require_json_and_csrf
def start_quiz(quiz_id: str) -> tuple[Response, int]:
    """Start a new quiz attempt with server-side shuffled questions and options."""
    quizzes = _get_quizzes()
    quiz = quizzes.get(quiz_id)
    if quiz is None:
        return jsonify({"error": "Quiz not found."}), 404

    question_order = [q.id for q in quiz.questions]
    random.shuffle(question_order)

    option_orders: dict[str, list[str]] = {}
    for q in quiz.questions:
        opt_ids = [opt.id for opt in q.options]
        random.shuffle(opt_ids)
        option_orders[q.id] = opt_ids

    user_id, owner_token = get_owner_identity()
    attempt_id = secrets.token_urlsafe(24)
    now = get_now()

    db = get_db()
    create_attempt(
        db,
        attempt_id=attempt_id,
        user_id=user_id,
        owner_token=owner_token,
        quiz_id=quiz.id,
        quiz_title=quiz.title,
        question_order=question_order,
        option_orders=option_orders,
        total_questions=len(quiz.questions),
        pass_mark=quiz.pass_mark,
        time_limit_sec=quiz.time_limit_sec,
        started_at=now,
    )

    first_q_id = question_order[0]
    first_q = quiz.question_map()[first_q_id]
    return (
        jsonify(
            {
                "attemptId": attempt_id,
                "quizId": quiz.id,
                "title": quiz.title,
                "total": len(quiz.questions),
                "passMark": quiz.pass_mark,
                "timeLimitSec": quiz.time_limit_sec,
                "startedAt": now,
                "elapsedSec": 0,
                "question": _serialize_question_for_client(
                    first_q, option_orders[first_q_id], index=0
                ),
            }
        ),
        201,
    )


@bp.get("/attempts/<attempt_id>/current")
def get_current_question(attempt_id: str) -> tuple[Response, int]:
    """Return the current unanswered question (used for Next and mid-quiz reload)."""
    user_id, owner_token = get_owner_identity()
    db = get_db()
    attempt = get_attempt_for_owner(db, attempt_id, user_id, owner_token)
    if attempt is None:
        return jsonify({"error": ERR_ATTEMPT_NOT_FOUND}), 404

    now = get_now()
    attempt = _finalize_if_expired(db, attempt, now)

    if attempt["status"] != "active":
        return (
            jsonify(
                {
                    "attemptId": attempt_id,
                    "quizId": attempt["quiz_id"],
                    "title": attempt["quiz_title"],
                    "status": attempt["status"],
                    "finished": True,
                    "total": int(attempt["total_questions"]),
                    "answeredCount": int(attempt["current_index"]),
                    "elapsedSec": int(attempt["duration_sec"] or 0),
                    "timeLimitSec": attempt["time_limit_sec"],
                }
            ),
            200,
        )

    quiz = _get_quizzes().get(str(attempt["quiz_id"]))
    if quiz is None:
        return jsonify({"error": "Quiz definition is no longer loaded."}), 404

    question_order: list[str] = json.loads(str(attempt["question_order_json"]))
    option_orders: dict[str, list[str]] = json.loads(str(attempt["option_orders_json"]))
    idx = int(attempt["current_index"])
    current_q_id = question_order[idx]
    question = quiz.question_map()[current_q_id]
    elapsed_sec = compute_duration_sec(float(attempt["started_at"]), now)

    return (
        jsonify(
            {
                "attemptId": attempt_id,
                "quizId": attempt["quiz_id"],
                "title": attempt["quiz_title"],
                "status": "active",
                "finished": False,
                "index": idx,
                "total": int(attempt["total_questions"]),
                "passMark": float(attempt["pass_mark"]),
                "timeLimitSec": attempt["time_limit_sec"],
                "elapsedSec": elapsed_sec,
                "question": _serialize_question_for_client(
                    question, option_orders[current_q_id], index=idx
                ),
            }
        ),
        200,
    )


@bp.post("/attempts/<attempt_id>/answer")
@require_json_and_csrf
def submit_answer(attempt_id: str) -> tuple[Response, int]:
    """Validate and grade a single answer for the current question."""
    user_id, owner_token = get_owner_identity()
    db = get_db()
    attempt = get_attempt_for_owner(db, attempt_id, user_id, owner_token)
    if attempt is None:
        return jsonify({"error": ERR_ATTEMPT_NOT_FOUND}), 404

    idempotency_key = request.headers.get("X-Idempotency-Key")
    if (
        isinstance(idempotency_key, str)
        and idempotency_key
        and attempt["last_idempotency_key"] == idempotency_key
        and attempt["last_answer_response_json"]
    ):
        cached = json.loads(str(attempt["last_answer_response_json"]))
        return jsonify(cached), 200

    now = get_now()
    attempt = _finalize_if_expired(db, attempt, now)

    if attempt["status"] == "expired":
        return jsonify({"error": "Quiz time limit expired.", "expired": True}), 410
    if attempt["status"] != "active":
        return jsonify({"error": "Quiz attempt is already finished."}), 409

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    question_id = data.get("question_id")
    option_id = data.get("option_id")
    if not isinstance(question_id, str) or not question_id:
        return jsonify({"error": "question_id is required."}), 400
    if not isinstance(option_id, str) or not option_id:
        return jsonify({"error": "option_id is required."}), 400

    quiz = _get_quizzes().get(str(attempt["quiz_id"]))
    if quiz is None:
        return jsonify({"error": "Quiz definition is no longer loaded."}), 404

    question_order: list[str] = json.loads(str(attempt["question_order_json"]))
    option_orders: dict[str, list[str]] = json.loads(str(attempt["option_orders_json"]))
    idx = int(attempt["current_index"])
    expected_q_id = question_order[idx]

    if question_id != expected_q_id:
        return (
            jsonify({"error": "Submitted question does not match the current active question."}),
            409,
        )

    valid_options = option_orders.get(question_id, [])
    if option_id not in valid_options:
        return jsonify({"error": "Invalid option_id for this question."}), 400

    question = quiz.question_map()[question_id]
    is_correct = option_id == question.correct_option_id
    new_index = idx + 1
    total_questions = int(attempt["total_questions"])
    finished = new_index >= total_questions

    response_payload: dict[str, Any] = {
        "correct": is_correct,
        "correctOptionId": question.correct_option_id,
        "explanation": question.explanation,
        "finished": finished,
        "answeredCount": new_index,
        "total": total_questions,
    }

    clean_idem_key = (
        idempotency_key if isinstance(idempotency_key, str) and idempotency_key else None
    )
    record_answer_and_advance(
        db,
        attempt_id=attempt_id,
        question_id=question_id,
        selected_option_id=option_id,
        is_correct=is_correct,
        answered_at=now,
        new_index=new_index,
        idempotency_key=clean_idem_key,
        response_payload=response_payload,
    )

    if finished:
        flags = get_answered_flags(db, attempt_id)
        evaluation = evaluate_attempt(
            results=flags,
            total_questions=total_questions,
            started_at=float(attempt["started_at"]),
            finished_at=now,
            pass_mark=float(attempt["pass_mark"]),
        )
        finalize_attempt(
            db,
            attempt_id=attempt_id,
            status="completed",
            score=evaluation.score,
            percentage=evaluation.percentage,
            passed=evaluation.passed,
            finished_at=now,
            duration_sec=evaluation.duration_sec,
        )

    return jsonify(response_payload), 200


@bp.get("/attempts/<attempt_id>/result")
def get_attempt_result(attempt_id: str) -> tuple[Response, int]:
    """Return final server-computed results for a completed or expired attempt."""
    user_id, owner_token = get_owner_identity()
    db = get_db()
    attempt = get_attempt_for_owner(db, attempt_id, user_id, owner_token)
    if attempt is None:
        return jsonify({"error": ERR_ATTEMPT_NOT_FOUND}), 404

    now = get_now()
    attempt = _finalize_if_expired(db, attempt, now)

    if attempt["status"] == "active":
        return jsonify({"error": "Quiz attempt is not finished yet."}), 409

    duration_sec = int(attempt["duration_sec"] or 0)
    return (
        jsonify(
            {
                "attemptId": str(attempt["id"]),
                "quizId": str(attempt["quiz_id"]),
                "quizTitle": str(attempt["quiz_title"]),
                "score": int(attempt["score"] or 0),
                "total": int(attempt["total_questions"]),
                "percentage": float(attempt["percentage"] or 0.0),
                "passMark": float(attempt["pass_mark"]),
                "passed": bool(attempt["passed"]),
                "durationSec": duration_sec,
                "durationFormatted": format_duration(duration_sec),
                "status": str(attempt["status"]),
                "savedToDashboard": attempt["user_id"] is not None,
                "finishedAt": float(attempt["finished_at"] or 0.0),
            }
        ),
        200,
    )
