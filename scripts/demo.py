"""Lumina demo CLI — attendance risk report + a day's gaps.

Run: uv run python scripts/demo.py [--date YYYY-MM-DD]
"""

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.orm import Session

from app.db import SessionLocal
from logic.attendance import RiskTier
from logic.gaps import current_class, current_gap, find_gaps, next_class
from services.attendance_service import risk_report
from services.timetable_service import entries_for_date, slots_for_entries

TIER_ICON = {
    RiskTier.SAFE: "🟢",
    RiskTier.WARNING: "🟡",
    RiskTier.CRITICAL: "🔴",
}


def print_report(db: Session) -> None:
    subjects = risk_report(db)
    print("Lumina — attendance risk report (per subject target)")
    print("=" * 82)
    print(f"{'SUBJECT':<11}{'HELD':>5}{'PRESENT':>8}{'PCT':>8}  {'TIER':<13}{'BUNK':>5}{'RECOVER':>8}  CLIFF")
    print("-" * 82)
    for entry in subjects:
        snap = entry.snapshot
        tier = f"{TIER_ICON[snap.tier]} {snap.tier.value}"
        print(
            f"{entry.name:<11}{snap.total:>5}{snap.present:>8}{snap.percentage:>7.1f}%  "
            f"{tier:<13}{snap.bunk_allowance:>5}{snap.recovery_classes:>8}  "
            f"skip 1 -> {snap.recovery_if_skip_next}"
        )
    print()


def print_day(db: Session, day: date) -> None:
    entries = entries_for_date(db, day)
    slots = slots_for_entries(entries)
    now = datetime.now().time()

    print(f"Day: {day.strftime('%A %Y-%m-%d')}   now: {now.strftime('%H:%M')}")

    if entries:
        print("Slots:")
        for e in entries:
            room = f" @ {e.room}" if e.room else ""
            print(f"  {e.start.strftime('%H:%M')}-{e.end.strftime('%H:%M')}  {e.subject}{room}")
    else:
        print("No classes today.")

    gaps = find_gaps(slots)
    print("\nGaps (>= 30 min):")
    if gaps:
        for gap in gaps:
            following = next((e for e in entries if e.start == gap.end), None)
            label = f" before {following.subject}" if following else ""
            print(f"  {gap.start.strftime('%H:%M')}-{gap.end.strftime('%H:%M')}  ({gap.duration_minutes} min){label}")
    else:
        print("  none")

    print("\nRight now:")
    cls = current_class(slots, now)
    gap = current_gap(slots, now)
    nxt = next_class(slots, now)
    if cls:
        print(f"  In class: {cls.start.strftime('%H:%M')}-{cls.end.strftime('%H:%M')}")
    elif gap:
        print(f"  Free for {gap.duration_minutes} min until {gap.end.strftime('%H:%M')}")
    elif nxt:
        print(f"  Free until next class at {nxt.start.strftime('%H:%M')}")
    elif entries:
        print("  No classes left today.")
    else:
        print("  No classes today.")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Lumina demo: attendance risk + a day's gaps")
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        default=None,
        help="day to inspect, YYYY-MM-DD (default: today)",
    )
    args = parser.parse_args()
    day = args.date or date.today()
    with SessionLocal() as db:
        print_report(db)
        print_day(db, day)


if __name__ == "__main__":
    main()
