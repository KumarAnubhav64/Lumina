from datetime import date

import pytest

from logic.calendar_scan import (
    KIND_EXAM,
    KIND_HOLIDAY,
    KIND_OTHER,
    ParsedCalendarEvent,
    classify_kind,
    parse_calendar_json,
)
from services.calendar_service import add_event, apply_parsed_events, is_holiday, list_events, remove_event


class TestParseCalendarJson:
    def test_parses_events(self):
        raw = (
            '{"events": ['
            '{"date": "2026-08-15", "title": "Independence Day", "kind": "HOLIDAY"},'
            '{"date": "15/08/2026", "title": "Other"}'
            "]}"
        )
        assert len(parse_calendar_json(raw)) == 2

    def test_normalizes_dmy_and_guesses_kind(self):
        events = parse_calendar_json('[{"date": "15/08/2026", "title": "Independence Day"}]')
        assert events[0].event_date == date(2026, 8, 15)
        assert events[0].kind == KIND_HOLIDAY

    def test_bare_array_accepted(self):
        events = parse_calendar_json('[{"date": "2026-09-01", "title": "Midterm 1"}]')
        assert events[0].kind == KIND_EXAM

    def test_dedupes_same_date_title_case_insensitive(self):
        raw = (
            '{"events": ['
            '{"date": "2026-08-15", "title": "Independence Day"},'
            '{"date": "2026-08-15", "title": "independence day"}'
            "]}"
        )
        assert len(parse_calendar_json(raw)) == 1

    def test_sorted_by_date(self):
        raw = (
            '{"events": ['
            '{"date": "2026-12-01", "title": "Endsem"},'
            '{"date": "2026-09-01", "title": "Midterm"}'
            "]}"
        )
        events = parse_calendar_json(raw)
        assert [e.event_date for e in events] == [date(2026, 9, 1), date(2026, 12, 1)]

    def test_rejects_garbage(self):
        with pytest.raises(ValueError):
            parse_calendar_json("not json at all")
        with pytest.raises(ValueError, match="no events"):
            parse_calendar_json('{"events": []}')
        with pytest.raises(ValueError, match="date"):
            parse_calendar_json('[{"title": "No date here"}]')
        with pytest.raises(ValueError, match="title"):
            parse_calendar_json('[{"date": "2026-08-15"}]')

    def test_classify_kind(self):
        assert classify_kind("Independence Day") == KIND_HOLIDAY
        assert classify_kind("Winter vacation") == KIND_HOLIDAY
        assert classify_kind("Republic Day") == KIND_HOLIDAY
        assert classify_kind("Midterm 1") == KIND_EXAM
        assert classify_kind("End-semester exam") == KIND_EXAM
        assert classify_kind("Sports Day") == KIND_HOLIDAY  # special day → free day
        assert classify_kind("Workshop on Python") == KIND_OTHER


class TestCalendarService:
    def test_add_list_remove_and_holiday(self, db):
        add_event(db, date(2026, 8, 15), "Independence Day", kind="AUTO")
        events = list_events(db, include_past=True)
        assert len(events) == 1
        assert events[0].kind == KIND_HOLIDAY
        assert is_holiday(db, date(2026, 8, 15)) is True
        assert is_holiday(db, date(2026, 8, 16)) is False
        assert remove_event(db, date(2026, 8, 15)) is True
        assert list_events(db, include_past=True) == []

    def test_duplicate_raises(self, db):
        add_event(db, date(2026, 8, 15), "Independence Day")
        with pytest.raises(ValueError, match="already on the calendar"):
            add_event(db, date(2026, 8, 15), "Independence Day")

    def test_empty_title_raises(self, db):
        with pytest.raises(ValueError, match="cannot be empty"):
            add_event(db, date(2026, 8, 15), "   ")

    def test_apply_parsed_skips_duplicates(self, db):
        add_event(db, date(2026, 8, 15), "Independence Day")
        events = (
            ParsedCalendarEvent(date(2026, 8, 15), "Independence Day", KIND_HOLIDAY),
            ParsedCalendarEvent(date(2026, 9, 1), "Midterm 1", KIND_EXAM),
        )
        result = apply_parsed_events(db, events)
        assert result.added == 1 and result.skipped == 1

    def test_upcoming_filters_past(self, db):
        add_event(db, date(2026, 1, 1), "New Year", kind="AUTO")
        add_event(db, date(2030, 1, 1), "Future", kind="AUTO")
        events = list_events(db)  # upcoming only (today is 2026)
        assert [e.title for e in events] == ["Future"]
