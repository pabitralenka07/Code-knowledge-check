"""Shared pytest fixtures: temporary SQLite DB, fake clock, and helper clients."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient

from app import create_app


class FakeClock:
    """Deterministic controllable clock for tests."""

    def __init__(self, initial: float = 1_700_000_000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def app(tmp_path: Path, fake_clock: FakeClock) -> Flask:
    db_path = tmp_path / "test_quiz.sqlite3"
    return create_app(
        {
            "TESTING": True,
            "DATABASE": str(db_path),
            "SECRET_KEY": "test-secret-key",
        },
        clock=fake_clock,
    )


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    return app.test_client()


def get_csrf_token(client: FlaskClient) -> str:
    resp = client.get("/api/auth/me")
    assert resp.status_code == 200
    data = resp.get_json()
    assert isinstance(data, dict)
    token = data["csrfToken"]
    assert isinstance(token, str) and token
    return token


def api_post(
    client: FlaskClient,
    url: str,
    payload: dict[str, Any] | None = None,
    *,
    csrf_token: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> Any:
    token = csrf_token if csrf_token is not None else get_csrf_token(client)
    headers = {"X-CSRF-Token": token}
    if extra_headers:
        headers.update(extra_headers)
    return client.post(url, json=payload if payload is not None else {}, headers=headers)


def register_user(
    client: FlaskClient,
    username: str = "alice_dev",
    password: str = "CorrectHorse123!",
) -> tuple[dict[str, Any], str]:
    csrf = get_csrf_token(client)
    resp = api_post(
        client,
        "/api/auth/register",
        {"username": username, "password": password},
        csrf_token=csrf,
    )
    assert resp.status_code == 201
    data = resp.get_json()
    assert isinstance(data, dict)
    return data, str(data["csrfToken"])


def write_sample_quiz(
    directory: Path,
    *,
    quiz_id: str = "sample",
    num_questions: int = 2,
    pass_mark: float | None = 70,
    time_limit_sec: int | None = 60,
) -> Path:
    questions = []
    for idx in range(num_questions):
        questions.append(
            {
                "id": f"q-{idx + 1}",
                "text": f"Question {idx + 1}?",
                "code": f"x = {idx}" if idx == 0 else None,
                "options": [
                    {"id": "a", "text": "Option A"},
                    {"id": "b", "text": "Option B"},
                    {"id": "c", "text": "Option C"},
                    {"id": "d", "text": "Option D"},
                ],
                "correctOptionId": "a",
                "explanation": f"Explanation {idx + 1}.",
            }
        )
    quiz_obj: dict[str, Any] = {
        "id": quiz_id,
        "title": f"Title {quiz_id}",
        "description": "Sample description",
        "questions": questions,
    }
    if pass_mark is not None:
        quiz_obj["passMark"] = pass_mark
    if time_limit_sec is not None:
        quiz_obj["timeLimitSec"] = time_limit_sec

    path = directory / f"{quiz_id}.json"
    path.write_text(json.dumps(quiz_obj), encoding="utf-8")
    return path
