"""Deterministic syllabus-coverage math for Lumina.

Pure functions only — no database access, no I/O. Coverage answers
\"how much of the syllabus is already done?\" so the explainer can reason
about more than attendance: skipping a class you've already covered is
cheaper than skipping one you haven't (§7.1, §9).

Tiers are intentionally coarse and explainable:
    AHEAD   percentage >= 75  (most of the syllabus done)
    ON_TRACK 50 <= percentage < 75
    BEHIND  percentage < 50
"""

from __future__ import annotations

from dataclasses import dataclass

BEHIND_THRESHOLD = 50.0
AHEAD_THRESHOLD = 75.0


def _validate(covered: int, total: int) -> None:
    if total <= 0:
        raise ValueError(f"total topics must be > 0, got {total}")
    if covered < 0:
        raise ValueError(f"covered must be >= 0, got {covered}")
    if covered > total:
        raise ValueError(f"covered ({covered}) cannot exceed total ({total})")


def coverage_percentage(covered: int, total: int) -> float:
    """Percentage of the syllabus covered (0-100), rounded to 2 decimals."""
    _validate(covered, total)
    return round(covered / total * 100.0, 2)


def coverage_status(percentage: float) -> str:
    """Coarse, explainable tier for a coverage percentage."""
    if percentage >= AHEAD_THRESHOLD:
        return "AHEAD"
    if percentage >= BEHIND_THRESHOLD:
        return "ON_TRACK"
    return "BEHIND"


@dataclass(frozen=True)
class CoverageSnapshot:
    covered: int
    total: int
    percentage: float  # rounded to 2 decimals
    status: str  # AHEAD | ON_TRACK | BEHIND


def coverage_snapshot(covered: int, total: int) -> CoverageSnapshot:
    """Full coverage picture for one subject in one call."""
    _validate(covered, total)
    pct = coverage_percentage(covered, total)
    return CoverageSnapshot(covered=covered, total=total, percentage=pct, status=coverage_status(pct))
