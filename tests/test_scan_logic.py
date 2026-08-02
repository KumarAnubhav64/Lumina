import json
from datetime import time

import pytest

from logic.scan import parse_timetable_json


def slot(day="MONDAY", subject="DBMS", start="09:00", end="10:00", **extra):
    entry = {"day": day, "subject": subject, "start": start, "end": end}
    entry.update(extra)
    return json.dumps(entry)


class TestParseTimetableJson:
    def test_parses_valid_json(self):
        parsed = parse_timetable_json('{"slots": [%s]}' % slot())
        assert parsed.weekly_slot_count() == 1
        s = parsed.slots[0]
        assert s.day == "MONDAY"
        assert s.subject == "DBMS"
        assert s.start == time(9, 0) and s.end == time(10, 0)

    def test_strips_markdown_fence(self):
        raw = '```json\n{"slots": [%s]}\n```' % slot()
        parsed = parse_timetable_json(raw)
        assert parsed.weekly_slot_count() == 1

    def test_accepts_entries_alias(self):
        raw = '{"entries": [%s]}' % slot()
        assert parse_timetable_json(raw).weekly_slot_count() == 1

    def test_normalizes_day_spellings(self):
        for spelling in ("mon", "Mon", "MON", "monday", "mo"):
            parsed = parse_timetable_json('{"slots": [%s]}' % slot(day=spelling))
            assert parsed.slots[0].day == "MONDAY"

    def test_normalizes_times(self):
        cases = {
            "9:30am": (time(9, 30), "18:00"),
            "9:30pm": (time(21, 30), "23:00"),
            "9": (time(9, 0), "18:00"),
            "09:05": (time(9, 5), "18:00"),
            "12:00pm": (time(12, 0), "23:00"),
            "12:00am": (time(0, 0), "18:00"),
            "13:00": (time(13, 0), "18:00"),
        }
        for raw, (expected, end) in cases.items():
            parsed = parse_timetable_json('{"slots": [%s]}' % slot(start=raw, end=end))
            assert parsed.slots[0].start == expected, raw

    def test_derives_subjects_with_code(self):
        parsed = parse_timetable_json('{"slots": [%s]}' % slot(code="DBMS301"))
        subjects = {s.name: s for s in parsed.subjects}
        assert subjects["DBMS"].code == "DBMS301"

    def test_sorts_slots_by_day_then_start(self):
        raw = '{"slots": [%s, %s, %s]}' % (
            slot(day="TUESDAY", start="09:00", end="10:00", subject="A"),
            slot(day="MONDAY", start="14:00", end="15:00", subject="B"),
            slot(day="MONDAY", start="11:00", end="12:00", subject="C"),
        )
        parsed = parse_timetable_json(raw)
        assert [(s.day, s.start) for s in parsed.slots] == [
            ("MONDAY", time(11, 0)),
            ("MONDAY", time(14, 0)),
            ("TUESDAY", time(9, 0)),
        ]

    def test_dedupes_identical_slots(self):
        raw = '{"slots": [%s, %s]}' % (slot(), slot())
        assert parse_timetable_json(raw).weekly_slot_count() == 1

    def test_lab_flag_parses_strings(self):
        parsed = parse_timetable_json('{"slots": [%s]}' % slot(lab="true"))
        assert parsed.slots[0].is_lab is True

    def test_optional_room_and_code(self):
        parsed = parse_timetable_json('{"slots": [%s]}' % slot(room="R-101", code="CS201"))
        s = parsed.slots[0]
        assert s.room == "R-101" and s.code == "CS201"

    def test_rejects_unknown_day(self):
        with pytest.raises(ValueError, match="unknown day"):
            parse_timetable_json('{"slots": [%s]}' % slot(day="FUNDAY"))

    def test_rejects_reversed_times(self):
        with pytest.raises(ValueError, match="before start"):
            parse_timetable_json('{"slots": [%s]}' % slot(start="11:00", end="09:00"))

    def test_rejects_no_slots(self):
        with pytest.raises(ValueError, match="no classes"):
            parse_timetable_json('{"slots": []}')

    def test_rejects_missing_slots_key(self):
        with pytest.raises(ValueError, match="no classes"):
            parse_timetable_json('{"foo": 1}')

    def test_rejects_non_json(self):
        with pytest.raises(ValueError):
            parse_timetable_json("this is not json")

    def test_rejects_missing_subject(self):
        with pytest.raises(ValueError, match="subject"):
            parse_timetable_json('{"slots": [{"day": "MONDAY", "start": "09:00", "end": "10:00"}]}')

    def test_rejects_bad_time(self):
        with pytest.raises(ValueError, match="time"):
            parse_timetable_json('{"slots": [%s]}' % slot(start="twenty"))

    def test_accepts_bare_array(self):
        # The model sometimes forgets the {"slots": ...} wrapper.
        parsed = parse_timetable_json("[%s, %s]" % (slot(), slot(day="TUESDAY", subject="DSA")))
        assert parsed.weekly_slot_count() == 2
        assert {s.subject for s in parsed.slots} == {"DBMS", "DSA"}

    def test_accepts_dotted_meridians(self):
        parsed = parse_timetable_json('{"slots": [%s]}' % slot(start="9:00 a.m.", end="10:00 a.m."))
        assert parsed.slots[0].start == time(9, 0)

    def test_pm_heuristic_fixes_bare_pm_end(self):
        # "12:00-1:30" from a 12-hour timetable — bare PM end without meridian.
        parsed = parse_timetable_json('{"slots": [%s]}' % slot(start="12:00", end="1:30"))
        assert parsed.slots[0].start == time(12, 0)
        assert parsed.slots[0].end == time(13, 30)

    def test_pm_heuristic_does_not_fix_true_reversal(self):
        # Both times before noon — a genuinely reversed slot must still error.
        with pytest.raises(ValueError, match="before start"):
            parse_timetable_json('{"slots": [%s]}' % slot(start="10:00", end="09:00"))

    def test_strips_lab_ordinal_from_code(self):
        # The vision model glues the cell's lab label onto the code
        # ('CS-3101 Lab1', 'CS-3105 Labl') — identity must stay stable.
        for raw_code, expected in [("CS-3101 Lab1", "CS-3101"), ("CS-3105 Labl", "CS-3105")]:
            parsed = parse_timetable_json('{"slots": [%s]}' % slot(code=raw_code))
            assert parsed.slots[0].code == expected, raw_code
            assert {s.code for s in parsed.subjects} == {expected}

    def test_code_with_lab_implies_lab_flag(self):
        parsed = parse_timetable_json('{"slots": [%s]}' % slot(code="CS-3101 Lab1"))
        assert parsed.slots[0].is_lab is True
        assert parsed.slots[0].code == "CS-3101"
