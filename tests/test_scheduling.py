from datetime import time

from logic.gaps import Gap
from logic.scheduling import (
    ActivityGoal,
    fit_activities,
    format_minutes,
)


def gap(start: str, end: str) -> Gap:
    h1, m1 = (int(x) for x in start.split(":"))
    h2, m2 = (int(x) for x in end.split(":"))
    return Gap(time(h1, m1), time(h2, m2), (h2 * 60 + m2) - (h1 * 60 + m1))


class TestFormatMinutes:
    def test_hours_only(self):
        assert format_minutes(240) == "4h"

    def test_hours_and_minutes(self):
        assert format_minutes(90) == "1h 30m"

    def test_minutes_only(self):
        assert format_minutes(30) == "30m"


class TestFitActivities:
    def test_between_class_gaps_fill_before_evening_overflow(self):
        # Monday-ish: between-class gap 09:55-13:30 (215 min) is filled
        # BEFORE the bigger evening window 16:25-22:00 (335 min) — gaps are
        # where nudges fire. DSA 240 fills the gap (215) and spills 25 into
        # the evening; Japanese then takes the remaining evening time.
        plan = fit_activities(
            [gap("09:55", "13:30")],
            [ActivityGoal("DSA", 240), ActivityGoal("Japanese", 30)],
            last_class_end=time(16, 25),
        )
        by_activity: dict[str, list] = {}
        for s in plan.sessions:
            by_activity.setdefault(s.activity, []).append(s)
        assert [(s.start, s.minutes) for s in by_activity["DSA"]] == [
            (time(9, 55), 215),
            (time(16, 25), 25),
        ]
        assert by_activity["Japanese"][0].start == time(16, 50)
        assert by_activity["Japanese"][0].minutes == 30
        assert plan.unscheduled == ()

    def test_splits_activity_when_window_smaller(self):
        plan = fit_activities([gap("09:55", "11:55")], [ActivityGoal("DSA", 150)])
        assert [s.minutes for s in plan.sessions] == [120]
        assert plan.unscheduled == (("DSA", 30),)

    def test_reports_unscheduled_without_enough_time(self):
        # Only a 60-min gap and no classes afterwards → no end-of-day window.
        plan = fit_activities([gap("09:55", "10:55")], [ActivityGoal("DSA", 240)])
        assert [s.minutes for s in plan.sessions] == [60]
        assert plan.unscheduled == (("DSA", 180),)

    def test_no_classes_uses_whole_day_window(self):
        plan = fit_activities([], [ActivityGoal("Japanese", 30)])
        assert len(plan.sessions) == 1
        assert plan.sessions[0].start == time(9, 0)
        assert plan.sessions[0].minutes == 30
        assert plan.unscheduled == ()

    def test_sessions_sorted_by_start(self):
        plan = fit_activities(
            [gap("09:55", "11:55"), gap("12:55", "14:55")],
            [ActivityGoal("DSA", 90), ActivityGoal("Japanese", 30)],
        )
        starts = [s.start for s in plan.sessions]
        assert starts == sorted(starts)
        assert starts[0] == time(9, 55)

    def test_ignores_gaps_below_min_session(self):
        plan = fit_activities([gap("09:55", "10:00")], [ActivityGoal("DSA", 60)])
        assert plan.sessions == ()
        assert plan.unscheduled == (("DSA", 60),)

    def test_session_ends_exactly_at_day_end_boundary(self):
        # Last class ends 21:40; a 20-min goal fills to exactly 22:00.
        plan = fit_activities(
            [], [ActivityGoal("DSA", 20)], last_class_end=time(21, 40), day_end=time(22, 0)
        )
        assert len(plan.sessions) == 1
        assert plan.sessions[0].start == time(21, 40)
        assert plan.sessions[0].end == time(22, 0)
        assert plan.unscheduled == ()

    def test_unscheduled_reports_exact_leftover(self):
        plan = fit_activities(
            [gap("09:55", "12:55")], [ActivityGoal("DSA", 200)], last_class_end=time(13, 30)
        )
        # 09:55-12:55 (180) + evening 13:30-22:00 → DSA fits fully; assert no leftover.
        assert plan.unscheduled == ()
        minutes = sum(s.minutes for s in plan.sessions)
        assert minutes == 200
