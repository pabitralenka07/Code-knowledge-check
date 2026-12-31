"""Integration tests for authentication, CSRF, rate limiting, dashboard, and security."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient

from app import create_app
from app.config import ERR_INVALID_CREDENTIALS
from tests.conftest import FakeClock, api_post, get_csrf_token, register_user


def _complete_quiz(
    client: FlaskClient, quiz_id: str, csrf: str, fake_clock: FakeClock, *, correct: bool = True
) -> str:
    start = api_post(client, f"/api/quizzes/{quiz_id}/start", csrf_token=csrf).get_json()
    attempt_id = start["attemptId"]
    total = start["total"]

    for idx in range(total):
        if idx == 0:
            q = start["question"]
        else:
            q = client.get(f"/api/attempts/{attempt_id}/current").get_json()["question"]
        fake_clock.advance(2)
        chosen = "a" if correct else "b"
        resp = api_post(
            client,
            f"/api/attempts/{attempt_id}/answer",
            {"question_id": q["id"], "option_id": chosen},
            csrf_token=csrf,
        )
        assert resp.status_code == 200
    return str(attempt_id)


def test_register_validation_and_duplicate_username(client: FlaskClient) -> None:
    csrf = get_csrf_token(client)

    for bad_user in ["ab", "a" * 31, "alice!", "alíce", "alice; DROP TABLE users;--"]:
        resp = api_post(
            client,
            "/api/auth/register",
            {"username": bad_user, "password": "ValidPassword123"},
            csrf_token=csrf,
        )
        assert resp.status_code == 400

    for bad_pw in ["short", "x" * 129]:
        resp = api_post(
            client,
            "/api/auth/register",
            {"username": "valid_user", "password": bad_pw},
            csrf_token=csrf,
        )
        assert resp.status_code == 400

    register_user(client, "Alice_One", "StrongPass123!")

    # Case-insensitive duplicate username rejected cleanly
    c2 = client.application.test_client()
    dup = api_post(
        c2,
        "/api/auth/register",
        {"username": "alice_one", "password": "AnotherStrongPass1!"},
    )
    assert dup.status_code == 409


def test_password_hash_not_plaintext_and_login_messages_identical(
    app: Flask, client: FlaskClient
) -> None:
    raw_password = "SuperSecretPassword123!"
    register_user(client, "bob_builder", raw_password)

    conn = sqlite3.connect(str(app.config["DATABASE"]))
    row = conn.execute(
        "SELECT password_hash FROM users WHERE username = ?", ("bob_builder",)
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[0] != raw_password
    assert raw_password not in row[0]

    c2 = app.test_client()
    csrf2 = get_csrf_token(c2)
    unknown_resp = api_post(
        c2,
        "/api/auth/login",
        {"username": "no_such_user", "password": raw_password},
        csrf_token=csrf2,
    )
    wrong_pw_resp = api_post(
        c2,
        "/api/auth/login",
        {"username": "bob_builder", "password": "WrongPassword123!"},
        csrf_token=csrf2,
    )
    assert unknown_resp.status_code == 401
    assert wrong_pw_resp.status_code == 401
    assert unknown_resp.get_json()["error"] == ERR_INVALID_CREDENTIALS
    assert wrong_pw_resp.get_json()["error"] == ERR_INVALID_CREDENTIALS


def test_rate_limit_and_reset_with_fake_clock(
    app: Flask, client: FlaskClient, fake_clock: FakeClock
) -> None:
    register_user(client, "rate_user", "CorrectPass123!")
    c2 = app.test_client()
    csrf2 = get_csrf_token(c2)

    for _ in range(5):
        resp = api_post(
            c2,
            "/api/auth/login",
            {"username": "rate_user", "password": "WrongPassword123!"},
            csrf_token=csrf2,
        )
        assert resp.status_code == 401

    blocked = api_post(
        c2,
        "/api/auth/login",
        {"username": "rate_user", "password": "CorrectPass123!"},
        csrf_token=csrf2,
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1

    # Advance past 60s window
    fake_clock.advance(61)
    ok = api_post(
        c2,
        "/api/auth/login",
        {"username": "rate_user", "password": "CorrectPass123!"},
        csrf_token=csrf2,
    )
    assert ok.status_code == 200


def test_csrf_and_content_type_enforced(client: FlaskClient) -> None:
    # Missing CSRF token
    resp = client.post("/api/quizzes/html/start", json={})
    assert resp.status_code == 403

    # Invalid CSRF token
    bad = client.post(
        "/api/quizzes/html/start",
        json={},
        headers={"X-CSRF-Token": "wrong-token"},
    )
    assert bad.status_code == 403

    # Non-JSON Content-Type rejected
    csrf = get_csrf_token(client)
    non_json = client.post(
        "/api/quizzes/html/start",
        data="{}",
        content_type="text/plain",
        headers={"X-CSRF-Token": csrf},
    )
    assert non_json.status_code == 415


def test_production_secret_key_required_and_cookie_flags(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app({"TESTING": False, "DEBUG": False, "DATABASE": str(tmp_path / "prod.db")})

    prod_app = create_app(
        {
            "TESTING": False,
            "DEBUG": False,
            "SECRET_KEY": "prod-secret-value",
            "DATABASE": str(tmp_path / "prod_ok.db"),
        }
    )
    assert prod_app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert prod_app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert prod_app.config["SESSION_COOKIE_SECURE"] is True


def test_dashboard_auth_pagination_best_scores_and_account_deletion(
    tmp_path: Path, fake_clock: FakeClock
) -> None:
    qdir = tmp_path / "quizzes"
    qdir.mkdir()
    from tests.conftest import write_sample_quiz

    write_sample_quiz(qdir, quiz_id="alpha", num_questions=1, pass_mark=70, time_limit_sec=60)
    write_sample_quiz(qdir, quiz_id="beta", num_questions=1, pass_mark=70, time_limit_sec=60)

    app = create_app(
        {"TESTING": True, "DATABASE": str(tmp_path / "dash.db"), "QUIZZES_DIR": str(qdir)},
        clock=fake_clock,
    )
    client = app.test_client()

    # Guest gets 401 on dashboard
    assert client.get("/api/dashboard").status_code == 401

    # Guest takes a quiz, then registers -> attempt is claimed onto dashboard
    guest_csrf = get_csrf_token(client)
    guest_attempt_id = _complete_quiz(client, "alpha", guest_csrf, fake_clock, correct=False)

    _, csrf = register_user(client, "dash_user", "DashPassword123!")

    # Take 3 more attempts (total 4 across two quizzes)
    _complete_quiz(client, "alpha", csrf, fake_clock, correct=True)
    _complete_quiz(client, "beta", csrf, fake_clock, correct=False)
    _complete_quiz(client, "beta", csrf, fake_clock, correct=True)

    page1 = client.get("/api/dashboard?page=1&per_page=2").get_json()
    assert page1["totalAttempts"] == 4
    assert page1["totalPages"] == 2
    assert len(page1["attempts"]) == 2
    assert page1["attempts"][0]["quizId"] == "beta"

    page2 = client.get("/api/dashboard?page=2&per_page=2").get_json()
    assert len(page2["attempts"]) == 2
    assert page2["attempts"][1]["attemptId"] == guest_attempt_id

    best = {item["quizId"]: item for item in page1["bestScores"]}
    assert best["alpha"]["bestPercentage"] == 100.0
    assert best["alpha"]["attemptCount"] == 2
    assert best["beta"]["bestPercentage"] == 100.0
    assert len(page1["chartSeries"]) == 2

    # Logout clears session
    logout_resp = api_post(client, "/api/auth/logout", csrf_token=csrf)
    assert logout_resp.status_code == 200
    assert client.get("/api/dashboard").status_code == 401

    # Log back in and delete account
    new_csrf = logout_resp.get_json()["csrfToken"]
    login_resp = api_post(
        client,
        "/api/auth/login",
        {"username": "dash_user", "password": "DashPassword123!"},
        csrf_token=new_csrf,
    )
    assert login_resp.status_code == 200
    auth_csrf = login_resp.get_json()["csrfToken"]

    del_resp = client.delete(
        "/api/auth/account",
        json={},
        headers={"X-CSRF-Token": auth_csrf},
    )
    assert del_resp.status_code == 200
    assert client.get("/api/dashboard").status_code == 401

    # Confirm attempts and user were removed from SQLite
    conn = sqlite3.connect(str(app.config["DATABASE"]))
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
    conn.close()


def test_security_headers_and_sql_injection_safety(app: Flask, client: FlaskClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Referrer-Policy"] == "same-origin"
    csp = resp.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp

    # SQL injection attempt on login fails safely without affecting DB
    csrf = get_csrf_token(client)
    sqli = api_post(
        client,
        "/api/auth/login",
        {"username": "' OR '1'='1", "password": "anything-at-all"},
        csrf_token=csrf,
    )
    assert sqli.status_code == 401
    assert sqli.get_json()["error"] == ERR_INVALID_CREDENTIALS
