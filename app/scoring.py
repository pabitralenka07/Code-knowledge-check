"""Pure, Flask-free scoring, pass/fail evaluation, and duration formatting."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.config import DEFAULT_PASS_MARK


@dataclass(frozen=True, slots=True)
class AttemptEvaluation:
    """Immutable result of evaluating a completed or expired quiz attempt."""

    score: int
    total: int
    percentage: float
    pass_mark: float
    passed: bool
    duration_sec: int
    duration_formatted: str


def grade(results: Sequence[bool]) -> int:
    """Return the count of correct answers."""
    return sum(1 for item in results if item)


def percentage(correct: int, total: int) -> float:
    """Compute score percentage rounded to one decimal place.

    Returns 0.0 when total is zero or negative, and clamps negative correct counts to 0.
    """
    if total <= 0:
        return 0.0
    clamped_correct = max(0, min(correct, total))
    return round((clamped_correct / total) * 100.0, 1)


def passed(pct: float, pass_mark: float = DEFAULT_PASS_MARK) -> bool:
    """Return True when percentage meets or exceeds the pass mark."""
    return pct >= pass_mark


def compute_duration_sec(started_at: float, finished_at: float) -> int:
    """Compute elapsed whole seconds from server timestamps, clamped to >= 0."""
    return max(0, int(round(finished_at - started_at)))


def format_duration(seconds: int) -> str:
    """Format a duration in seconds as mm:ss (clamping negative values to 00:00)."""
    clamped = max(0, int(seconds))
    minutes, rem_seconds = divmod(clamped, 60)
    return f"{minutes:02d}:{rem_seconds:02d}"


def evaluate_attempt(
    results: Sequence[bool],
    total_questions: int,
    started_at: float,
    finished_at: float,
    pass_mark: float = DEFAULT_PASS_MARK,
) -> AttemptEvaluation:
    """Evaluate all quiz metrics from recorded correctness flags and timestamps."""
    score = grade(results)
    pct = percentage(score, total_questions)
    is_passed = passed(pct, pass_mark)
    duration_sec = compute_duration_sec(started_at, finished_at)
    return AttemptEvaluation(
        score=score,
        total=total_questions,
        percentage=pct,
        pass_mark=pass_mark,
        passed=is_passed,
        duration_sec=duration_sec,
        duration_formatted=format_duration(duration_sec),
    )
