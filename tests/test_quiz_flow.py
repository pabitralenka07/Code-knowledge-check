"""Integration tests for quiz flow, server grading, expiry, and edge cases."""

from __future__ import annotations

from pathlib import Path

from flask import Flask
from flask.testing import FlaskClient

from app import create_app
from tests.conftest import FakeClock, api_post, get_csrf_token, write_sample_quiz


def test_list_quizzes_contains_no_answers(client: FlaskClient) -> None:
    resp = client.get("/api/quizzes")
    assert resp.status_code == 200
    data = resp.get_json()
    assert len(data["quizzes"]) == 4
    raw = resp.get_data(as_text=True)
    assert "correctOptionId" not in raw
    assert "explanation" not in raw


def test_start_and_current_never_leak_correct_answers(client: FlaskClient) -> None:
    start_resp = api_post(client, "/api/quizzes/python/start")
    assert start_resp.status_code == 201
    start_data = start_resp.get_json()
    assert "attemptId" in start_data
    assert len(start_data["question"]["options"]) == 4
    raw_start = start_resp.get_data(as_text=True)
    assert "correctOptionId" not in raw_start
    assert "explanation" not in raw_start

    cur_resp = client.get(f"/api/attempts/{start_data['attemptId']}/current")
    assert cur_resp.status_code == 200
    raw_cur = cur_resp.get_data(as_text=True)
    assert "correctOptionId" not in raw_cur
    assert "explanation" not in raw_cur


def test_unknown_quiz_returns_404(client: FlaskClient) -> None:
    resp = api_post(client, "/api/quizzes/nonexistent/start")
    assert resp.status_code == 404


def test_complete_quiz_flow_server_timing_and_grading(
    tmp_path: Path, fake_clock: FakeClock
) -> None:
    qdir = tmp_path / "quizzes"
    qdir.mkdir()
    write_sample_quiz(qdir, quiz_id="mini", num_questions=3, pass_mark=60, time_limit_sec=120)

    app = create_app(
        {"TESTING": True, "DATABASE": str(tmp_path / "db.sqlite3"), "QUIZZES_DIR": str(qdir)},
        clock=fake_clock,
    )
    client = app.test_client()
    csrf = get_csrf_token(client)

    start_data = api_post(client, "/api/quizzes/mini/start", csrf_token=csrf).get_json()
    attempt_id = start_data["attemptId"]
    q1 = start_data["question"]

    # Client-supplied duration fields are ignored; server clock controls timing.
    fake_clock.advance(25)
    ans1 = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": q1["id"], "option_id": "a", "durationSec": 1},
        csrf_token=csrf,
    )
    assert ans1.status_code == 200
    ans1_data = ans1.get_json()
    assert ans1_data["correct"] is True
    assert ans1_data["correctOptionId"] == "a"
    assert ans1_data["finished"] is False

    # Next question via GET /current
    q2 = client.get(f"/api/attempts/{attempt_id}/current").get_json()["question"]
    fake_clock.advance(15)
    ans2 = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": q2["id"], "option_id": "b"},
        csrf_token=csrf,
    )
    assert ans2.status_code == 200
    assert ans2.get_json()["correct"] is False

    # Final question
    q3 = client.get(f"/api/attempts/{attempt_id}/current").get_json()["question"]
    fake_clock.advance(10)
    ans3 = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": q3["id"], "option_id": "a"},
        csrf_token=csrf,
    )
    assert ans3.status_code == 200
    assert ans3.get_json()["finished"] is True

    # Answering after finish is rejected
    late = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": q3["id"], "option_id": "a"},
        csrf_token=csrf,
    )
    assert late.status_code == 409

    res = client.get(f"/api/attempts/{attempt_id}/result")
    assert res.status_code == 200
    res_data = res.get_json()
    assert res_data["score"] == 2
    assert res_data["total"] == 3
    assert res_data["percentage"] == 66.7
    assert res_data["passed"] is True
    assert res_data["durationSec"] == 50
    assert res_data["durationFormatted"] == "00:50"
    assert res_data["savedToDashboard"] is False


def test_cannot_skip_repeat_change_or_submit_invalid_option(
    tmp_path: Path, fake_clock: FakeClock
) -> None:
    qdir = tmp_path / "quizzes"
    qdir.mkdir()
    write_sample_quiz(qdir, quiz_id="two", num_questions=2)
    app = create_app(
        {"TESTING": True, "DATABASE": str(tmp_path / "db.sqlite3"), "QUIZZES_DIR": str(qdir)},
        clock=fake_clock,
    )
    client = app.test_client()
    csrf = get_csrf_token(client)

    start = api_post(client, "/api/quizzes/two/start", csrf_token=csrf).get_json()
    attempt_id = start["attemptId"]
    q1_id = start["question"]["id"]
    other_q_id = "q-2" if q1_id == "q-1" else "q-1"

    # Cannot get result while unfinished
    assert client.get(f"/api/attempts/{attempt_id}/result").status_code == 409

    # Cannot skip ahead to other question
    skip_resp = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": other_q_id, "option_id": "a"},
        csrf_token=csrf,
    )
    assert skip_resp.status_code == 409

    # Invalid option rejected
    bad_opt = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": q1_id, "option_id": "invalid"},
        csrf_token=csrf,
    )
    assert bad_opt.status_code == 400

    # Valid submission with idempotency key
    ok = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": q1_id, "option_id": "a"},
        csrf_token=csrf,
        extra_headers={"X-Idempotency-Key": "retry-key-1"},
    )
    assert ok.status_code == 200

    # Network-drop retry with same idempotency key safely returns cached 200
    retry_ok = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": q1_id, "option_id": "a"},
        csrf_token=csrf,
        extra_headers={"X-Idempotency-Key": "retry-key-1"},
    )
    assert retry_ok.status_code == 200
    assert retry_ok.get_json() == ok.get_json()

    # Repeating or changing answer without matching idempotency key is rejected
    repeat_bad = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": q1_id, "option_id": "b"},
        csrf_token=csrf,
    )
    assert repeat_bad.status_code == 409


def test_expiry_rejects_late_answer_and_finishes_attempt(
    tmp_path: Path, fake_clock: FakeClock
) -> None:
    qdir = tmp_path / "quizzes"
    qdir.mkdir()
    write_sample_quiz(qdir, quiz_id="timed", num_questions=2, time_limit_sec=30)
    app = create_app(
        {"TESTING": True, "DATABASE": str(tmp_path / "db.sqlite3"), "QUIZZES_DIR": str(qdir)},
        clock=fake_clock,
    )
    client = app.test_client()
    csrf = get_csrf_token(client)

    start = api_post(client, "/api/quizzes/timed/start", csrf_token=csrf).get_json()
    attempt_id = start["attemptId"]
    q1_id = start["question"]["id"]

    # Exactly at time limit (30s) is still accepted
    fake_clock.advance(30)
    ans1 = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": q1_id, "option_id": "a"},
        csrf_token=csrf,
    )
    assert ans1.status_code == 200

    # Advancing past time limit expires the attempt on next answer
    q2_id = client.get(f"/api/attempts/{attempt_id}/current").get_json()["question"]["id"]
    fake_clock.advance(1)
    ans2 = api_post(
        client,
        f"/api/attempts/{attempt_id}/answer",
        {"question_id": q2_id, "option_id": "a"},
        csrf_token=csrf,
    )
    assert ans2.status_code == 410
    assert ans2.get_json()["expired"] is True

    res = client.get(f"/api/attempts/{attempt_id}/result").get_json()
    assert res["status"] == "expired"
    assert res["score"] == 1
    assert res["total"] == 2
    assert res["durationSec"] == 30


def test_attempt_isolation_returns_404_for_other_session(app: Flask) -> None:
    c1 = app.test_client()
    c2 = app.test_client()

    start = api_post(c1, "/api/quizzes/html/start").get_json()
    attempt_id = start["attemptId"]

    assert c2.get(f"/api/attempts/{attempt_id}/current").status_code == 404
    assert c2.get(f"/api/attempts/{attempt_id}/result").status_code == 404
    assert (
        api_post(
            c2,
            f"/api/attempts/{attempt_id}/answer",
            {"question_id": start["question"]["id"], "option_id": "a"},
        ).status_code
        == 404
    )


def test_shuffles_differ_across_attempts_and_stay_consistent_on_reload(
    client: FlaskClient,
) -> None:
    csrf = get_csrf_token(client)
    first_questions = []
    for _ in range(6):
        s = api_post(client, "/api/quizzes/html/start", csrf_token=csrf).get_json()
        opts = [o["id"] for o in s["question"]["options"]]
        first_questions.append((s["attemptId"], s["question"]["id"], opts))

    # Across 6 starts of 11 questions, at least two starts should differ in order
    signatures = {(q_id, tuple(opts)) for _, q_id, opts in first_questions}
    assert len(signatures) > 1

    # Reloading the same attempt returns the exact same question and option order
    attempt_id, expected_q_id, expected_opts = first_questions[0]
    reloaded = client.get(f"/api/attempts/{attempt_id}/current").get_json()
    assert reloaded["question"]["id"] == expected_q_id
    assert [o["id"] for o in reloaded["question"]["options"]] == expected_opts


def test_single_question_quiz_edge_case(tmp_path: Path, fake_clock: FakeClock) -> None:
    qdir = tmp_path / "quizzes"
    qdir.mkdir()
    write_sample_quiz(qdir, quiz_id="one", num_questions=1, pass_mark=100, time_limit_sec=None)
    app = create_app(
        {"TESTING": True, "DATABASE": str(tmp_path / "db.sqlite3"), "QUIZZES_DIR": str(qdir)},
        clock=fake_clock,
    )
    client = app.test_client()
    csrf = get_csrf_token(client)

    start = api_post(client, "/api/quizzes/one/start", csrf_token=csrf).get_json()
    ans = api_post(
        client,
        f"/api/attempts/{start['attemptId']}/answer",
        {"question_id": start["question"]["id"], "option_id": "a"},
        csrf_token=csrf,
    )
    assert ans.status_code == 200
    assert ans.get_json()["finished"] is True
    res = client.get(f"/api/attempts/{start['attemptId']}/result").get_json()
    assert res["passed"] is True
    assert res["percentage"] == 100.0
