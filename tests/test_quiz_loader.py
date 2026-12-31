"""Unit tests for JSON quiz bank loader and validator (100% coverage target)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.config import MAX_QUESTION_TEXT_LEN
from app.quiz_loader import QuizValidationError, load_quiz_file, load_quizzes
from tests.conftest import write_sample_quiz


def _base_quiz_dict() -> dict[str, Any]:
    return {
        "id": "demo",
        "title": "Demo Quiz",
        "description": "Demo description",
        "questions": [
            {
                "id": "q1",
                "text": "What is 1 + 1?",
                "code": "1 + 1",
                "options": [
                    {"id": "a", "text": "1"},
                    {"id": "b", "text": "2"},
                    {"id": "c", "text": "3"},
                    {"id": "d", "text": "4"},
                ],
                "correctOptionId": "b",
                "explanation": "1 + 1 equals 2.",
            }
        ],
    }


def test_shipped_question_banks_all_validate() -> None:
    quizzes_dir = Path(__file__).resolve().parent.parent / "app" / "data" / "quizzes"
    quizzes = load_quizzes(quizzes_dir)
    assert set(quizzes.keys()) == {"html", "css", "javascript", "python"}
    for quiz in quizzes.values():
        assert len(quiz.questions) >= 10
        assert quiz.question_map()[quiz.questions[0].id] == quiz.questions[0]


def test_load_valid_quiz_with_defaults(tmp_path: Path) -> None:
    path = write_sample_quiz(tmp_path, pass_mark=None, time_limit_sec=None)
    quiz = load_quiz_file(path)
    assert quiz.pass_mark == 70.0
    assert quiz.time_limit_sec is None
    assert len(quiz.questions) == 2
    assert quiz.questions[0].code == "x = 0"
    assert quiz.questions[1].code is None


def test_load_quizzes_directory_errors(tmp_path: Path) -> None:
    with pytest.raises(QuizValidationError, match="does not exist"):
        load_quizzes(tmp_path / "missing")

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(QuizValidationError, match="No quiz JSON files"):
        load_quizzes(empty_dir)


def test_duplicate_quiz_ids_across_files_fail(tmp_path: Path) -> None:
    p1 = write_sample_quiz(tmp_path, quiz_id="dup")
    p2 = tmp_path / "second.json"
    p2.write_text(p1.read_text(encoding="utf-8"), encoding="utf-8")

    with pytest.raises(QuizValidationError, match="Duplicate quiz id 'dup'"):
        load_quizzes(tmp_path)


def test_malformed_json_and_non_object_root_fail(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(QuizValidationError, match="invalid JSON"):
        load_quiz_file(bad)

    arr = tmp_path / "arr.json"
    arr.write_text("[]", encoding="utf-8")
    with pytest.raises(QuizValidationError, match="root JSON value must be an object"):
        load_quiz_file(arr)


@pytest.mark.parametrize(
    ("mutator", "expected_msg"),
    [
        (lambda d: d.update({"title": "   "}), "must not be empty"),
        (lambda d: d.update({"title": 123}), "must be a string"),
        (lambda d: d.update({"passMark": True}), "'passMark' must be a number"),
        (lambda d: d.update({"passMark": 105}), "'passMark' must be between 1 and 100"),
        (lambda d: d.update({"timeLimitSec": False}), "'timeLimitSec' must be an integer"),
        (lambda d: d.update({"timeLimitSec": 0}), "'timeLimitSec' must be between 1"),
        (lambda d: d.update({"questions": []}), "must be a non-empty list"),
        (lambda d: d.update({"questions": ["bad"]}), "question must be an object"),
        (
            lambda d: d["questions"][0].update({"text": "x" * (MAX_QUESTION_TEXT_LEN + 1)}),
            "exceeds max length",
        ),
        (
            lambda d: d["questions"][0].update(
                {"options": d["questions"][0]["options"][:3]}
            ),
            "exactly 4 options",
        ),
        (
            lambda d: d["questions"][0].update({"options": ["bad", "b", "c", "d"]}),
            "option must be an object",
        ),
        (
            lambda d: d["questions"][0]["options"][1].update({"id": "a"}),
            "duplicate option id 'a'",
        ),
        (
            lambda d: d["questions"][0].update({"correctOptionId": "z"}),
            "does not match any option",
        ),
        (
            lambda d: d["questions"].append(dict(d["questions"][0])),
            "duplicate question id 'q1'",
        ),
    ],
)
def test_validation_rejects_invalid_schemas(
    tmp_path: Path, mutator: Any, expected_msg: str
) -> None:
    data = _base_quiz_dict()
    mutator(data)
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(QuizValidationError, match=expected_msg):
        load_quiz_file(path)
