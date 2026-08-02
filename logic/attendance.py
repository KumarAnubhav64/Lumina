"""Deterministic attendance math for Lumina.

Pure functions only — no database access, no I/O, no time dependence.

These are the source of truth for attendance numbers. The reasoning agent
(Groq) explains these outputs; it never computes them (see design.md §11, §17.4).

Formulas
--------
percentage            : present / total * 100
bunk allowance        : largest k such that present / (total + k) >= target
                        => k = floor(present * 100 / target - total), clamped at 0
must-attend recovery  : smallest x such that (present + x) / (total + x) >= target
                        => x = ceil((target * total - present * 100) / (100 - target))
                        (0 when already at/above target)
recovery if skip next : same recovery formula with total + 1 — the "recovery
                        cliff" insight (design.md §17.2)

The floor/ceil math uses exact rational arithmetic (Fraction) so results are
never off-by-one due to floating-point rounding.
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass
from fractions import Fraction

DEFAULT_TARGET_PERCENTAGE = 75.0
DEFAULT_WARNING_MARGIN = 5.0


class RiskTier(str, enum.Enum):
    SAFE = "SAFE"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


def _validate_counts(present: int, total: int) -> None:
    if present < 0:
        raise ValueError(f"present must be >= 0, got {present}")
    if total <= 0:
        raise ValueError(f"total must be > 0, got {total}")
    if present > total:
        raise ValueError(f"present ({present}) cannot exceed total ({total})")


def _validate_target(target: float) -> None:
    if not 0 < target < 100:
        raise ValueError(f"target must be in (0, 100), got {target}")


def _validate_margin(margin: float) -> None:
    if margin < 0:
        raise ValueError(f"margin must be >= 0, got {margin}")


def attendance_percentage(present: int, total: int) -> float:
    """Exact attendance percentage (0-100) for the given counts."""
    _validate_counts(present, total)
    return present / total * 100.0


def bunk_allowance(
    present: int, total: int, target: float = DEFAULT_TARGET_PERCENTAGE
) -> int:
    """Maximum number of classes that can be skipped while keeping attendance >= target."""
    _validate_counts(present, total)
    _validate_target(target)
    target_fraction = Fraction(target)
    max_skippable = Fraction(present) * 100 / target_fraction - Fraction(total)
    return max(math.floor(max_skippable), 0)


def must_attend_recovery(
    present: int, total: int, target: float = DEFAULT_TARGET_PERCENTAGE
) -> int:
    """Consecutive classes that must be attended to climb back to target (0 if at/above)."""
    _validate_counts(present, total)
    _validate_target(target)
    target_fraction = Fraction(target)
    if Fraction(present) * 100 >= target_fraction * Fraction(total):
        return 0
    needed = (
        target_fraction * Fraction(total) - Fraction(present) * 100
    ) / (100 - target_fraction)
    return math.ceil(needed)


def recovery_if_skip_next(
    present: int, total: int, target: float = DEFAULT_TARGET_PERCENTAGE
) -> int:
    """Recovery classes required if the next class is skipped — the recovery cliff (§17.2)."""
    return must_attend_recovery(present, total + 1, target)


def risk_tier(
    present: int,
    total: int,
    target: float = DEFAULT_TARGET_PERCENTAGE,
    margin: float = DEFAULT_WARNING_MARGIN,
) -> RiskTier:
    """Classify attendance risk.

    SAFE     percentage >= target + margin
    WARNING  target <= percentage < target + margin
    CRITICAL percentage < target

    Comparisons use exact rational arithmetic, consistent with the other
    functions in this module.
    """
    _validate_counts(present, total)
    _validate_target(target)
    _validate_margin(margin)
    pct_scaled = Fraction(present) * 100  # present / total * 100, scaled by total
    total_fraction = Fraction(total)
    if pct_scaled >= (Fraction(target) + Fraction(margin)) * total_fraction:
        return RiskTier.SAFE
    if pct_scaled >= Fraction(target) * total_fraction:
        return RiskTier.WARNING
    return RiskTier.CRITICAL


@dataclass(frozen=True)
class AttendanceSnapshot:
    """One subject's attendance situation at a point in time."""

    present: int
    total: int
    target: float
    percentage: float  # rounded to 2 decimals for display
    tier: RiskTier
    bunk_allowance: int
    recovery_classes: int
    recovery_if_skip_next: int


def attendance_snapshot(
    present: int,
    total: int,
    target: float = DEFAULT_TARGET_PERCENTAGE,
    margin: float = DEFAULT_WARNING_MARGIN,
) -> AttendanceSnapshot:
    """Compute the full attendance picture for one subject in one call."""
    _validate_counts(present, total)
    _validate_target(target)
    return AttendanceSnapshot(
        present=present,
        total=total,
        target=target,
        percentage=round(attendance_percentage(present, total), 2),
        tier=risk_tier(present, total, target, margin),
        bunk_allowance=bunk_allowance(present, total, target),
        recovery_classes=must_attend_recovery(present, total, target),
        recovery_if_skip_next=recovery_if_skip_next(present, total, target),
    )
