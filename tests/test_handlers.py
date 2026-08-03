from datetime import date, time

from bot.handlers import _parse_clock, _parse_date_arg, _parse_day, _parse_duration, _parse_time_range
from models.academic import DayOfWeek


class TestParseDuration:
    def test_hours(self):
        assert _parse_duration("4h") == 240
        assert _parse_duration("1hr") == 60
        assert _parse_duration("2hrs") == 120

    def test_minutes(self):
        assert _parse_duration("30min") == 30
        assert _parse_duration("30m") == 30
        assert _parse_duration("90") == 90

    def test_case_insensitive(self):
        assert _parse_duration("4H") == 240
        assert _parse_duration("30MIN") == 30

    def test_garbage(self):
        assert _parse_duration("4.5h") is None
        assert _parse_duration("abc") is None
        assert _parse_duration("") is None
        assert _parse_duration("-30") is None


class TestEditParsers:
    def test_parse_day(self):
        assert _parse_day("mon") is DayOfWeek.MONDAY
        assert _parse_day("MONDAY") is DayOfWeek.MONDAY
        assert _parse_day("tue") is DayOfWeek.TUESDAY
        assert _parse_day("thurs") is DayOfWeek.THURSDAY
        assert _parse_day("sun") is DayOfWeek.SUNDAY
        assert _parse_day("xday") is None

    def test_parse_time_range(self):
        assert _parse_time_range("09:00-09:55") == (time(9, 0), time(9, 55))
        assert _parse_time_range("9:00-10:00") == (time(9, 0), time(10, 0))
        assert _parse_time_range("10:00-09:00") is None  # start >= end
        assert _parse_time_range("25:00-26:00") is None
        assert _parse_time_range("nope") is None
        assert _parse_time_range("09:00") is None

    def test_parse_clock(self):
        assert _parse_clock("09:00") == time(9, 0)
        assert _parse_clock("25:00") is None
        assert _parse_clock("abc") is None

    def test_parse_date_arg(self):
        assert _parse_date_arg("2026-08-15") == date(2026, 8, 15)
        assert _parse_date_arg("15/08/2026") is None
        assert _parse_date_arg("garbage") is None
