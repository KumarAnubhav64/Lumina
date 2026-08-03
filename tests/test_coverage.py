import pytest

from logic.coverage import coverage_percentage, coverage_snapshot, coverage_status
from models.academic import Subject
from services.coverage_service import list_coverage, set_coverage


class TestCoverageLogic:
    def test_percentage(self):
        assert coverage_percentage(18, 25) == 72.0

    def test_status_tiers(self):
        assert coverage_status(90) == "AHEAD"
        assert coverage_status(75) == "AHEAD"
        assert coverage_status(60) == "ON_TRACK"
        assert coverage_status(50) == "ON_TRACK"
        assert coverage_status(40) == "BEHIND"

    def test_validation(self):
        with pytest.raises(ValueError):
            coverage_snapshot(10, 5)  # covered > total
        with pytest.raises(ValueError):
            coverage_snapshot(-1, 5)
        with pytest.raises(ValueError):
            coverage_snapshot(0, 0)

    def test_snapshot(self):
        snap = coverage_snapshot(18, 25)
        assert snap.covered == 18 and snap.total == 25
        assert snap.percentage == 72.0 and snap.status == "ON_TRACK"


class TestCoverageService:
    def _add_subject(self, db, code="CS-3001", name="DBMS"):
        subject = Subject(name=name, code=code)
        db.add(subject)
        db.flush()
        return subject

    def test_set_and_list(self, db):
        self._add_subject(db)
        subject, snap = set_coverage(db, "DBMS", 18, 25)
        assert subject.name == "DBMS" and snap.covered == 18
        rows = list_coverage(db)
        assert len(rows) == 1
        assert rows[0][0].name == "DBMS" and rows[0][1].status == "ON_TRACK"

    def test_upsert_updates_in_place(self, db):
        self._add_subject(db)
        set_coverage(db, "DBMS", 10, 20)
        _, snap = set_coverage(db, "DBMS", 20, 20)
        assert snap.covered == 20
        assert len(list_coverage(db)) == 1  # no duplicate row

    def test_unknown_subject_raises(self, db):
        with pytest.raises(ValueError, match="Unknown subject"):
            set_coverage(db, "Nope", 1, 10)

    def test_bad_counts_raise(self, db):
        self._add_subject(db)
        with pytest.raises(ValueError):
            set_coverage(db, "DBMS", 11, 10)
        with pytest.raises(ValueError):
            set_coverage(db, "DBMS", -1, 10)
