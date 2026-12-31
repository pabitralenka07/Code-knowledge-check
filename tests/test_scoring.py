"""Unit tests for pure scoring logic (100% coverage target)."""

from __future__ import annotations

import pytest

from app.scoring import (
    compute_duration_sec,
    evaluate_attempt,
    format_duration,
    grade,
    passed,
    percentage,
)


def test_grade_counts_true_values() -> None:
    assert grade([]) == 0
    assert grade([True, True, True]) == 3
    assert grade([False, False, False]) == 0
    assert grade([True, False, True, False]) == 2


def test_percentage_calculations_and_edge_cases() -> None:
    assert percentage(0, 0) == 0.0
    assert percentage(5, -2) == 0.0
    assert percentage(0, 10) == 0.0
    assert percentage(10, 10) == 100.0
    assert percentage(7, 10) == 70.0
    assert percentage(699, 1000) == 69.9
    assert percentage(701, 1000) == 70.1
    assert percentage(-3, 10) == 0.0
    assert percentage(15, 10) == 100.0


@pytest.mark.parametrize(
    ("pct", "mark", "expected"),
    [
        (69.9, 70.0, False),
        (70.0, 70.0, True),
        (70.1, 70.0, True),
        (79.9, 80.0, False),
        (80.0, 80.0, True),
    ],
)
def test_passed_boundaries_and_custom_pass_mark(
    pct: float, mark: float, expected: bool
) -> None:
    assert passed(pct, mark) is expected


def test_compute_duration_clamps_negative_clock_skew() -> None:
    assert compute_duration_sec(100.0, 145.4) == 45
    assert compute_duration_sec(100.0, 100.0) == 0
    assert compute_duration_sec(200.0, 195.0) == 0


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (-10, "00:00"),
        (0, "00:00"),
        (59, "00:59"),
        (60, "01:00"),
        (3599, "59:59"),
        (3600, "60:00"),
        (3665, "61:05"),
    ],
)
def test_format_duration(seconds: int, expected: str) -> None:
    assert format_duration(seconds) == expected


def test_evaluate_attempt_end_to_end() -> None:
    res = evaluate_attempt(
        results=[True, True, False, True],
        total_questions=4,
        started_at=1000.0,
        finished_at=1075.0,
        pass_mark=75.0,
    )
    assert res.score == 3
    assert res.total == 4
    assert res.percentage == 75.0
    assert res.pass_mark == 75.0
    assert res.passed is True
    assert res.duration_sec == 75
    assert res.duration_formatted == "01:15"
