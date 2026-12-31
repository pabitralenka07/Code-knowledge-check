"""Startup loader and strict validator for JSON quiz banks."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import (
    DEFAULT_PASS_MARK,
    MAX_CODE_LEN,
    MAX_EXPLANATION_LEN,
    MAX_OPTION_ID_LEN,
    MAX_OPTION_TEXT_LEN,
    MAX_QUESTION_ID_LEN,
    MAX_QUESTION_TEXT_LEN,
    MAX_QUIZ_DESC_LEN,
    MAX_QUIZ_ID_LEN,
    MAX_QUIZ_TIME_LIMIT_SEC,
    MAX_QUIZ_TITLE_LEN,
    REQUIRED_OPTION_COUNT,
)


class QuizValidationError(ValueError):
    """Raised when a quiz JSON file fails schema or integrity validation."""


@dataclass(frozen=True, slots=True)
class Option:
    """A single multiple-choice answer option."""

    id: str
    text: str


@dataclass(frozen=True, slots=True)
class Question:
    """A single quiz question with four options and grading metadata."""

    id: str
    text: str
    code: str | None
    options: tuple[Option, ...]
    correct_option_id: str
    explanation: str

    def option_map(self) -> dict[str, Option]:
        """Return options indexed by option ID."""
        return {opt.id: opt for opt in self.options}


@dataclass(frozen=True, slots=True)
class Quiz:
    """A complete validated quiz definition."""

    id: str
    title: str
    description: str
    pass_mark: float
    time_limit_sec: int | None
    questions: tuple[Question, ...]

    def question_map(self) -> dict[str, Question]:
        """Return questions indexed by question ID."""
        return {q.id: q for q in self.questions}


def _require_non_empty_str(value: Any, field: str, max_len: int, context: str) -> str:
    if not isinstance(value, str):
        raise QuizValidationError(f"{context}: '{field}' must be a string.")
    stripped = value.strip()
    if not stripped:
        raise QuizValidationError(f"{context}: '{field}' must not be empty.")
    if len(value) > max_len:
        raise QuizValidationError(
            f"{context}: '{field}' exceeds max length of {max_len} characters."
        )
    return value


def _validate_pass_mark(value: Any, context: str) -> float:
    if value is None:
        return DEFAULT_PASS_MARK
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise QuizValidationError(f"{context}: 'passMark' must be a number.")
    mark = float(value)
    if mark < 1.0 or mark > 100.0:
        raise QuizValidationError(f"{context}: 'passMark' must be between 1 and 100.")
    return mark


def _validate_time_limit(value: Any, context: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise QuizValidationError(f"{context}: 'timeLimitSec' must be an integer.")
    if value <= 0 or value > MAX_QUIZ_TIME_LIMIT_SEC:
        raise QuizValidationError(
            f"{context}: 'timeLimitSec' must be between 1 and {MAX_QUIZ_TIME_LIMIT_SEC}."
        )
    return int(value)


def _validate_option(raw: Any, context: str) -> Option:
    if not isinstance(raw, dict):
        raise QuizValidationError(f"{context}: option must be an object.")
    opt_id = _require_non_empty_str(raw.get("id"), "id", MAX_OPTION_ID_LEN, context)
    text = _require_non_empty_str(raw.get("text"), "text", MAX_OPTION_TEXT_LEN, context)
    return Option(id=opt_id, text=text)


def _validate_question(raw: Any, quiz_id: str, index: int) -> Question:
    context = f"Quiz '{quiz_id}' question #{index + 1}"
    if not isinstance(raw, dict):
        raise QuizValidationError(f"{context}: question must be an object.")

    q_id = _require_non_empty_str(raw.get("id"), "id", MAX_QUESTION_ID_LEN, context)
    q_context = f"Quiz '{quiz_id}' question '{q_id}'"
    text = _require_non_empty_str(raw.get("text"), "text", MAX_QUESTION_TEXT_LEN, q_context)
    explanation = _require_non_empty_str(
        raw.get("explanation"), "explanation", MAX_EXPLANATION_LEN, q_context
    )

    raw_code = raw.get("code")
    code: str | None = None
    if raw_code is not None:
        code = _require_non_empty_str(raw_code, "code", MAX_CODE_LEN, q_context)

    raw_options = raw.get("options")
    if not isinstance(raw_options, list) or len(raw_options) != REQUIRED_OPTION_COUNT:
        raise QuizValidationError(
            f"{q_context}: must define exactly {REQUIRED_OPTION_COUNT} options."
        )

    options: list[Option] = []
    seen_opt_ids: set[str] = set()
    for opt_idx, raw_opt in enumerate(raw_options):
        opt = _validate_option(raw_opt, f"{q_context} option #{opt_idx + 1}")
        if opt.id in seen_opt_ids:
            raise QuizValidationError(f"{q_context}: duplicate option id '{opt.id}'.")
        seen_opt_ids.add(opt.id)
        options.append(opt)

    correct_id = _require_non_empty_str(
        raw.get("correctOptionId"), "correctOptionId", MAX_OPTION_ID_LEN, q_context
    )
    if correct_id not in seen_opt_ids:
        raise QuizValidationError(
            f"{q_context}: 'correctOptionId' ('{correct_id}') does not match any option."
        )

    return Question(
        id=q_id,
        text=text,
        code=code,
        options=tuple(options),
        correct_option_id=correct_id,
        explanation=explanation,
    )


def load_quiz_file(path: Path) -> Quiz:
    """Load and validate a single quiz JSON file."""
    context = f"File '{path.name}'"
    try:
        raw_text = path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise QuizValidationError(f"{context}: invalid JSON ({exc}).") from exc

    if not isinstance(data, dict):
        raise QuizValidationError(f"{context}: root JSON value must be an object.")

    quiz_id = _require_non_empty_str(data.get("id"), "id", MAX_QUIZ_ID_LEN, context)
    q_context = f"Quiz '{quiz_id}' ({path.name})"
    title = _require_non_empty_str(data.get("title"), "title", MAX_QUIZ_TITLE_LEN, q_context)
    description = _require_non_empty_str(
        data.get("description"), "description", MAX_QUIZ_DESC_LEN, q_context
    )
    pass_mark = _validate_pass_mark(data.get("passMark"), q_context)
    time_limit_sec = _validate_time_limit(data.get("timeLimitSec"), q_context)

    raw_questions = data.get("questions")
    if not isinstance(raw_questions, list) or len(raw_questions) == 0:
        raise QuizValidationError(f"{q_context}: 'questions' must be a non-empty list.")

    questions: list[Question] = []
    seen_q_ids: set[str] = set()
    for idx, raw_q in enumerate(raw_questions):
        question = _validate_question(raw_q, quiz_id, idx)
        if question.id in seen_q_ids:
            raise QuizValidationError(f"{q_context}: duplicate question id '{question.id}'.")
        seen_q_ids.add(question.id)
        questions.append(question)

    return Quiz(
        id=quiz_id,
        title=title,
        description=description,
        pass_mark=pass_mark,
        time_limit_sec=time_limit_sec,
        questions=tuple(questions),
    )


def load_quizzes(quizzes_dir: Path) -> dict[str, Quiz]:
    """Load and validate all quiz JSON files in a directory."""
    if not quizzes_dir.is_dir():
        raise QuizValidationError(f"Quiz directory does not exist: {quizzes_dir}")

    files = sorted(quizzes_dir.glob("*.json"))
    if not files:
        raise QuizValidationError(f"No quiz JSON files found in: {quizzes_dir}")

    quizzes: dict[str, Quiz] = {}
    for file_path in files:
        quiz = load_quiz_file(file_path)
        if quiz.id in quizzes:
            raise QuizValidationError(
                f"Duplicate quiz id '{quiz.id}' found in '{file_path.name}'."
            )
        quizzes[quiz.id] = quiz
    return quizzes
