"""Deterministic command recommender (Slice K — the agentic /recommend).

Pure functions only — no DB, no I/O. Given a `Situation` (a snapshot of
the computed facts, gathered by `services.recommend_service`), `recommend`
returns the most useful Lumina commands right now, ranked by priority.

The philosophy is the project's own (design.md §3.2, §17.4): the rules
decide what's worth doing — deterministically, testably — and the LLM at
the edge (agents/recommender.py) only phrases the pick into a friendly
message. The bot never acts on these; the user taps the command.

Rule of thumb baked into the priorities: attendance risk and a missing
timetable beat everything; a live free gap and an approaching exam come
next; idea care (chunking, filing) is proactive but low-pressure; the
day-at-a-glance /today is the always-present floor.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time

EXAM_WINDOW_DAYS = 7  # an exam inside this window is 'soon'
EVENING_HOUR = 19  # from 19:00 the evening wrap-up suggestions appear
GAP_SUGGEST_THRESHOLD = 30  # a gap at least this long is worth filling


@dataclass(frozen=True)
class Suggestion:
    """One recommended command and why it's useful right now.

    `priority` is 0 = most important; suggestions are shown sorted by it.
    """

    command: str
    reason: str
    priority: int


@dataclass(frozen=True)
class Situation:
    """A snapshot of everything the recommender is allowed to see (primitives
    only — no ORM rows). Built by services.recommend_service."""

    now: time
    in_gap: bool
    gap_minutes: int
    next_class_at: time | None
    classes_today: int
    critical: tuple[str, ...]  # subject names below the cliff
    at_risk: tuple[str, ...]  # warning tier
    exams_soon: tuple[tuple[str, int], ...]  # (subject, days until)
    coverage: tuple[tuple[str, int, int], ...]  # (subject, covered, total)
    open_ideas: int
    inbox_open: int
    filed_folders: int
    goals: int
    unscheduled: tuple[str, ...]  # goals that didn't fit today
    silent: bool
    has_timetable: bool
    events_today: tuple[str, ...]


def _exam_when(days: int) -> str:
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return f"in {days}d"


def recommend(situation: Situation) -> list[Suggestion]:
    """Ranked suggestions for this situation, sorted by priority (stable —
    equal priorities keep rule order). Never empty: /today is the floor."""
    out: list[Suggestion] = []

    if not situation.has_timetable:
        out.append(
            Suggestion("/timetable scan", "no timetable yet — import it from a photo", 0)
        )

    if situation.critical:
        names = ", ".join(situation.critical)
        out.append(
            Suggestion(
                "/today report", f"{names} — critically at risk, see the recovery plan", 0
            )
        )
    elif situation.at_risk:
        names = ", ".join(situation.at_risk)
        verb = "are slipping" if len(situation.at_risk) > 1 else "is slipping"
        out.append(
            Suggestion(
                "/today report", f"{names} {verb} — check your bunk allowance", 1
            )
        )

    if situation.exams_soon:
        labels = ", ".join(
            f"{name} ({_exam_when(days)})" for name, days in situation.exams_soon
        )
        out.append(
            Suggestion(
                "/academic exam", f"{labels} — countdown and classes left", 1
            )
        )

    # An exam subject whose syllabus coverage isn't done is a concrete,
    # time-boxed task — the most ADHD-friendly kind of suggestion.
    coverage_by = {name: (covered, total) for name, covered, total in situation.coverage}
    for name, _days in situation.exams_soon:
        if name in coverage_by and coverage_by[name][0] < coverage_by[name][1]:
            covered, total = coverage_by[name]
            out.append(
                Suggestion(
                    f"/academic syllabus {name}",
                    f"only {covered}/{total} topics done and the exam is coming",
                    2,
                )
            )

    if situation.in_gap:
        if situation.goals:
            priority = 0 if situation.gap_minutes >= GAP_SUGGEST_THRESHOLD else 2
            out.append(
                Suggestion(
                    "/goal",
                    f"{situation.gap_minutes} free minutes now — see what's scheduled",
                    priority,
                )
            )
        else:
            out.append(
                Suggestion(
                    "/goal <goal> <duration>",
                    "free time — set a daily goal to fill it, e.g. /goal DSA 30min",
                    2,
                )
            )

    free_for_ideas = situation.in_gap or situation.next_class_at is None or situation.classes_today == 0
    if situation.open_ideas and free_for_ideas:
        out.append(
            Suggestion(
                "/inspire",
                f"chunk your {situation.open_ideas} open ideas into 5-minute steps",
                1,
            )
        )

    if situation.unscheduled and not situation.in_gap:
        names = ", ".join(situation.unscheduled[:2])
        out.append(
            Suggestion(
                "/goal", f"{names} didn't fit today — see the plan", 3
            )
        )

    if situation.inbox_open:
        plural = "s" if situation.inbox_open != 1 else ""
        out.append(
            Suggestion(
                "/idea tree inbox", f"file your {situation.inbox_open} unfiled idea{plural}", 4
            )
        )

    if situation.silent:
        out.append(Suggestion("/silent off", "nudges are paused", 5))

    if situation.events_today:
        names = ", ".join(situation.events_today)
        out.append(
            Suggestion("/academic calendar", f"{names} — on the calendar today", 4)
        )

    if situation.open_ideas and situation.now.hour >= EVENING_HOUR:
        out.append(
            Suggestion(
                "/idea docs", "wrap the day — export your brain as a markdown plan", 6
            )
        )

    out.append(Suggestion("/today", "your day at a glance", 9))
    return sorted(out, key=lambda s: s.priority)


def situation_text(situation: Situation) -> str:
    """A compact, deterministic rendering of the situation — what the LLM is
    allowed to see and phrase (never computes, never invents)."""
    lines: list[str] = []
    moment = (
        f"free for {situation.gap_minutes} min"
        if situation.in_gap
        else "in class or between"
    )
    next_class = (
        f" · next class {situation.next_class_at.strftime('%H:%M')}"
        if situation.next_class_at
        else ""
    )
    lines.append(
        f"TIME: {situation.now.strftime('%a %H:%M')} · {moment}{next_class} · "
        f"{situation.classes_today} classes today"
    )
    if situation.critical or situation.at_risk:
        names = ", ".join(list(situation.critical) + list(situation.at_risk))
        lines.append(f"RISK: {names}")
    if situation.exams_soon:
        labels = ", ".join(
            f"{name} ({_exam_when(days)})" for name, days in situation.exams_soon
        )
        lines.append(f"EXAMS: {labels}")
    if situation.coverage:
        labels = ", ".join(f"{n} {c}/{t}" for n, c, t in situation.coverage)
        lines.append(f"SYLLABUS: {labels}")
    if situation.open_ideas or situation.inbox_open or situation.filed_folders:
        lines.append(
            f"IDEAS: {situation.open_ideas} open · {situation.inbox_open} unfiled · "
            f"{situation.filed_folders} folders"
        )
    if situation.goals or situation.unscheduled:
        tail = ""
        if situation.unscheduled:
            tail = " · didn't fit: " + ", ".join(situation.unscheduled[:3])
        lines.append(f"GOALS: {situation.goals} set{tail}")
    if situation.events_today:
        lines.append("CALENDAR: " + ", ".join(situation.events_today))
    lines.append(f"TIMETABLE: {'yes' if situation.has_timetable else 'no'}")
    lines.append(f"SILENT: {'on' if situation.silent else 'off'}")
    return "\n".join(lines)
