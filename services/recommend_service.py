"""DB bridge for the command recommender (/recommend).

Thin layer: reads the same computed facts /status and the agents use
(attendance risk, today's gaps, exams, ideas, goals, syllabus, calendar,
silent mode) and packs them into the pure `Situation` snapshot that
`logic.recommend` ranks. All ORM rows are read inside the session and only
primitives escape it — the recommender never touches the DB itself.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.time import now as local_now
from app.time import today as local_today
from logic.attendance import RiskTier
from logic.gaps import current_gap, next_class
from logic.recommend import EXAM_WINDOW_DAYS, Situation
from services.activity_service import list_activities, plan_for_day
from services.attendance_service import risk_report
from services.calendar_service import list_events
from services.coverage_service import list_coverage
from services.exam_service import list_exams
from services.idea_service import count_inbox_open, count_open, folder_summary
from services.timetable_edit_service import list_slots
from services.timetable_service import entries_for_date, slots_for_entries


def build_situation(db: Session, chat_id: int, silent: bool) -> Situation:
    """Everything the recommender needs to know right now, as primitives."""
    today = local_today()
    now_time = local_now().time()
    entries = entries_for_date(db, today)
    plan = plan_for_day(db, today)
    exams = list_exams(db)
    risks = risk_report(db)
    coverage_rows = list_coverage(db)
    events = list_events(db)
    slots = slots_for_entries(entries)
    gap = current_gap(slots, now_time)
    nxt = next_class(slots, now_time)
    return Situation(
        now=now_time,
        in_gap=gap is not None,
        gap_minutes=gap.duration_minutes if gap else 0,
        next_class_at=nxt.start if nxt else None,
        classes_today=len(entries),
        critical=tuple(r.name for r in risks if r.snapshot.tier is RiskTier.CRITICAL),
        at_risk=tuple(r.name for r in risks if r.snapshot.tier is RiskTier.WARNING),
        exams_soon=tuple(
            (e.subject_name, e.days_until)
            for e in exams
            if 0 <= e.days_until <= EXAM_WINDOW_DAYS
        ),
        coverage=tuple((s.name, snap.covered, snap.total) for s, snap in coverage_rows),
        open_ideas=count_open(db, chat_id),
        inbox_open=count_inbox_open(db, chat_id),
        filed_folders=len(folder_summary(db, chat_id)),
        goals=len(list_activities(db)),
        unscheduled=tuple(name for name, _ in plan.unscheduled),
        silent=silent,
        has_timetable=bool(list_slots(db)),
        events_today=tuple(e.title for e in events if e.event_date == today),
    )
