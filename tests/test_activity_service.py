from datetime import date, time

import pytest

from models.academic import DayOfWeek, Subject, TimetableSlot
from services.activity_service import add_activity, list_activities, plan_for_day, remove_activity


def _add_class(db, code, name, day, start, end):
    subject = Subject(name=name, code=code, target_attendance_percentage=75.0)
    db.add(subject)
    db.flush()
    db.add(
        TimetableSlot(
            subject_id=subject.id,
            day_of_week=day,
            start_time=start,
            end_time=end,
        )
    )
    db.flush()


class TestAddListRemove:
    def test_add_and_list_biggest_first(self, db):
        add_activity(db, "Japanese", 30)
        add_activity(db, "DSA", 240)
        assert [a.name for a in list_activities(db)] == ["DSA", "Japanese"]

    def test_add_duplicate_raises(self, db):
        add_activity(db, "DSA", 240)
        with pytest.raises(ValueError, match="already exists"):
            add_activity(db, "DSA", 60)

    def test_duplicate_is_case_insensitive(self, db):
        add_activity(db, "DSA", 240)
        with pytest.raises(ValueError, match="already exists"):
            add_activity(db, "dsa", 60)

    def test_add_invalid_inputs(self, db):
        with pytest.raises(ValueError):
            add_activity(db, "   ", 60)
        with pytest.raises(ValueError):
            add_activity(db, "DSA", 0)
        with pytest.raises(ValueError):
            add_activity(db, "DSA", -5)

    def test_remove(self, db):
        add_activity(db, "DSA", 240)
        assert remove_activity(db, "DSA") is True
        assert list_activities(db) == []

    def test_remove_missing_returns_false(self, db):
        assert remove_activity(db, "Nope") is False

    def test_remove_is_case_insensitive(self, db):
        add_activity(db, "DSA", 240)
        assert remove_activity(db, "dsa") is True
        assert list_activities(db) == []


class TestPlanForDay:
    def test_plans_into_between_class_gap_and_evening(self, db):
        _add_class(db, "CS-3001", "DBMS", DayOfWeek.MONDAY, time(9, 0), time(9, 55))
        _add_class(db, "CS-3101", "DBMS Lab", DayOfWeek.MONDAY, time(13, 30), time(16, 25))
        add_activity(db, "DSA", 240)
        add_activity(db, "Japanese", 30)
        plan = plan_for_day(db, date(2026, 8, 3))  # Monday
        by_activity: dict[str, list] = {}
        for s in plan.sessions:
            by_activity.setdefault(s.activity, []).append(s)
        # DSA fills the 09:55-13:30 gap first, spills 25 min into the evening.
        assert [(s.start, s.minutes) for s in by_activity["DSA"]] == [
            (time(9, 55), 215),
            (time(16, 25), 25),
        ]
        assert by_activity["Japanese"][0].start == time(16, 50)
        assert plan.unscheduled == ()

    def test_weekend_without_classes_uses_day_window(self, db):
        add_activity(db, "Japanese", 30)
        plan = plan_for_day(db, date(2026, 8, 2))  # Sunday — no timetable slots
        assert len(plan.sessions) == 1
        assert plan.sessions[0].start == time(9, 0)

    def test_empty_plan_without_goals(self, db):
        plan = plan_for_day(db, date(2026, 8, 3))
        assert plan.sessions == ()
        assert plan.unscheduled == ()


class TestNegotiation:
    def test_min_floor_defaults_to_none(self, db):
        activity = add_activity(db, "DSA", 240)
        assert activity.min_minutes_per_day is None

    def test_explicit_min_stored(self, db):
        activity = add_activity(db, "DSA", 240, min_minutes=60)
        assert activity.min_minutes_per_day == 60

    def test_invalid_min_raises(self, db):
        with pytest.raises(ValueError, match="Minimum"):
            add_activity(db, "DSA", 240, min_minutes=300)
        with pytest.raises(ValueError, match="Minimum"):
            add_activity(db, "DSA", 240, min_minutes=0)

    def test_renegotiates_when_full_does_not_fit(self, db):
        # One late class → only the 21:00-22:00 end-of-day window (60 min).
        _add_class(db, "CS-3001", "DBMS", DayOfWeek.MONDAY, time(20, 0), time(21, 0))
        add_activity(db, "DSA", 240, min_minutes=60)
        plan = plan_for_day(db, date(2026, 8, 3))
        assert sum(s.minutes for s in plan.sessions) == 60
        assert plan.scaled == (("DSA", 240, 60),)
        assert plan.unscheduled == ()

    def test_busy_day_scales_goals_to_half(self, db):
        # 5 back-to-back classes 09:00-14:00 → busy day → DSA target 120.
        for i in range(5):
            _add_class(
                db, f"CS-300{i}", f"Subj{i}", DayOfWeek.MONDAY, time(9 + i, 0), time(10 + i, 0)
            )
        add_activity(db, "DSA", 240)  # default floor 60
        plan = plan_for_day(db, date(2026, 8, 3))
        assert sum(s.minutes for s in plan.sessions) == 120
        assert plan.scaled == (("DSA", 240, 120),)
        assert plan.unscheduled == ()
