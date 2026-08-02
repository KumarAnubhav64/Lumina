from datetime import date, time

from logic.gaps import TimeSlot
from models.academic import DayOfWeek
from services.timetable_service import TimetableEntry, slots_for_entries, weekday_for_date


class TestWeekdayForDate:
    def test_monday(self):
        assert weekday_for_date(date(2026, 8, 3)) is DayOfWeek.MONDAY

    def test_sunday(self):
        assert weekday_for_date(date(2026, 8, 2)) is DayOfWeek.SUNDAY

    def test_friday(self):
        assert weekday_for_date(date(2026, 8, 7)) is DayOfWeek.FRIDAY

    def test_weekend_round_trip(self):
        # 2026-08-08 is a Saturday
        assert weekday_for_date(date(2026, 8, 8)) is DayOfWeek.SATURDAY


class TestSlotsForEntries:
    def test_maps_times(self):
        entries = [TimetableEntry(time(9, 0), time(10, 0), "DBMS", "R-101")]
        assert slots_for_entries(entries) == [TimeSlot(time(9, 0), time(10, 0))]

    def test_empty(self):
        assert slots_for_entries([]) == []

    def test_preserves_order(self):
        entries = [
            TimetableEntry(time(11, 0), time(12, 0), "DSA", "R-102"),
            TimetableEntry(time(9, 0), time(10, 0), "DBMS", "R-101"),
        ]
        assert slots_for_entries(entries) == [
            TimeSlot(time(11, 0), time(12, 0)),
            TimeSlot(time(9, 0), time(10, 0)),
        ]
