from datetime import time

import pytest

from logic.gaps import Gap
from logic.scheduling import (
    ActivityGoal,
    default_minimum_minutes,
    fit_activities,
    fit_negotiated,
)


def gap(start: str, end: str) -> Gap:
    h1, m1 = (int(x) for x in start.split(":"))
    h2, m2 = (int(x) for x in end.split(":"))
    return Gap(time(h1, m1), time(h2, m2), (h2 * 60 + m2) - (h1 * 60 + m1))


class TestDefaultMinimum:
    def test_quarter_floor(self):
        assert default_minimum_minutes(240) == 60
        assert default_minimum_minutes(100) == 25
        assert default_minimum_minutes(60) == 15

    def test_never_below_15(self):
        assert default_minimum_minutes(30) == 15
        assert default_minimum_minutes(20) == 15


class TestFitNegotiated:
    def test_identical_to_plain_when_everything_fits(self):
        negotiated = fit_negotiated(
            [gap("09:55", "13:30")],
            [ActivityGoal("DSA", 240, min_minutes=60), ActivityGoal("Japanese", 30, min_minutes=15)],
            last_class_end=time(16, 25),
        )
        plain = fit_activities(
            [gap("09:55", "13:30")],
            [ActivityGoal("DSA", 240), ActivityGoal("Japanese", 30)],
            last_class_end=time(16, 25),
        )
        assert [(s.activity, s.start, s.minutes) for s in negotiated.sessions] == [
            (s.activity, s.start, s.minutes) for s in plain.sessions
        ]
        assert negotiated.unscheduled == ()
        assert negotiated.scaled == ()

    def test_renegotiates_to_minimum_when_full_does_not_fit(self):
        # Only a 60-min gap and no classes after → no evening window.
        plan = fit_negotiated([gap("09:55", "10:55")], [ActivityGoal("DSA", 240, min_minutes=60)])
        assert [s.minutes for s in plan.sessions] == [60]
        assert plan.unscheduled == ()
        assert plan.scaled == (("DSA", 240, 60),)

    def test_plain_fit_still_keeps_partial_and_reports_leftover(self):
        plan = fit_activities([gap("09:55", "10:55")], [ActivityGoal("DSA", 240)])
        assert [s.minutes for s in plan.sessions] == [60]
        assert plan.unscheduled == (("DSA", 180),)

    def test_reports_unscheduled_when_not_even_minimum_fits(self):
        plan = fit_negotiated([gap("09:55", "10:05")], [ActivityGoal("DSA", 240, min_minutes=60)])
        assert plan.sessions == ()
        assert plan.unscheduled == (("DSA", 240),)
        assert plan.scaled == ()

    def test_no_minimum_behaves_like_plain(self):
        plan = fit_negotiated([gap("09:55", "10:55")], [ActivityGoal("DSA", 240, min_minutes=0)])
        assert plan.unscheduled == (("DSA", 180),)
        assert plan.scaled == ()

    def test_busy_day_scale_reduces_target(self):
        plan = fit_negotiated(
            [gap("09:55", "12:55")],
            [ActivityGoal("DSA", 240, min_minutes=60)],
            scale=0.5,
        )
        # target = 120 fits in the 180-min gap → scaled (240 -> 120).
        assert sum(s.minutes for s in plan.sessions) == 120
        assert plan.scaled == (("DSA", 240, 120),)
        assert plan.unscheduled == ()

    def test_scale_never_below_minimum(self):
        plan = fit_negotiated(
            [gap("09:55", "11:55")],
            [ActivityGoal("DSA", 240, min_minutes=60)],
            scale=0.25,
        )
        assert sum(s.minutes for s in plan.sessions) == 60
        assert plan.scaled == (("DSA", 240, 60),)

    def test_invalid_scale_raises(self):
        with pytest.raises(ValueError, match="scale"):
            fit_negotiated([], [ActivityGoal("DSA", 60)], scale=0)
        with pytest.raises(ValueError, match="scale"):
            fit_negotiated([], [ActivityGoal("DSA", 60)], scale=1.5)
