from datetime import time

import pytest

from models.academic import DayOfWeek, Subject
from services.timetable_edit_service import (
    clear_timetable,
    delete_slot,
    list_slots,
    upsert_slot,
)


def _add_subject(db, code="CS-3001", name="DBMS"):
    subject = Subject(name=name, code=code)
    db.add(subject)
    db.flush()
    return subject


class TestUpsertSlot:
    def test_creates_slot(self, db):
        _add_subject(db)
        slot = upsert_slot(
            db, DayOfWeek.MONDAY, time(9, 0), time(9, 55), "DBMS", room="R-101"
        )
        assert slot.subject.name == "DBMS"
        assert list_slots(db)[0].room_number == "R-101"

    def test_replaces_existing_at_same_start(self, db):
        _add_subject(db, name="DBMS")
        _add_subject(db, code="CS-3007", name="DSA")
        upsert_slot(db, DayOfWeek.MONDAY, time(9, 0), time(9, 55), "DBMS")
        upsert_slot(db, DayOfWeek.MONDAY, time(9, 0), time(10, 0), "DSA")
        slots = list_slots(db)
        assert len(slots) == 1
        assert slots[0].subject.name == "DSA"
        assert slots[0].end_time == time(10, 0)

    def test_rejects_overlap(self, db):
        _add_subject(db, name="DBMS")
        _add_subject(db, code="CS-3007", name="DSA")
        upsert_slot(db, DayOfWeek.MONDAY, time(9, 0), time(10, 0), "DBMS")
        with pytest.raises(ValueError, match="Overlaps"):
            upsert_slot(db, DayOfWeek.MONDAY, time(9, 30), time(10, 30), "DSA")

    def test_adjacent_slots_do_not_overlap(self, db):
        _add_subject(db, name="DBMS")
        _add_subject(db, code="CS-3007", name="DSA")
        upsert_slot(db, DayOfWeek.MONDAY, time(9, 0), time(10, 0), "DBMS")
        upsert_slot(db, DayOfWeek.MONDAY, time(10, 0), time(11, 0), "DSA")  # back-to-back ok
        assert len(list_slots(db)) == 2

    def test_unknown_subject_raises(self, db):
        with pytest.raises(ValueError, match="Unknown subject"):
            upsert_slot(db, DayOfWeek.MONDAY, time(9, 0), time(10, 0), "Nope")

    def test_start_after_end_raises(self, db):
        _add_subject(db)
        with pytest.raises(ValueError, match="before end"):
            upsert_slot(db, DayOfWeek.MONDAY, time(10, 0), time(9, 0), "DBMS")


class TestDeleteClear:
    def test_delete(self, db):
        _add_subject(db)
        upsert_slot(db, DayOfWeek.MONDAY, time(9, 0), time(10, 0), "DBMS")
        assert delete_slot(db, DayOfWeek.MONDAY, time(9, 0)) is True
        assert delete_slot(db, DayOfWeek.MONDAY, time(9, 0)) is False

    def test_clear(self, db):
        _add_subject(db)
        upsert_slot(db, DayOfWeek.MONDAY, time(9, 0), time(10, 0), "DBMS")
        upsert_slot(db, DayOfWeek.TUESDAY, time(9, 0), time(10, 0), "DBMS")
        assert clear_timetable(db) == 2
        assert list_slots(db) == []
