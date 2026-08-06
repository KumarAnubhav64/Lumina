"""Gap-plan service tests (Slice M — the per-gap 'one rule')."""

from datetime import date, time

from models.bot import GapPlan
from services.gap_plan_service import get_plan, mark_reminded, store_plan

DAY = date(2026, 8, 3)


class TestGapPlanService:
    def test_store_and_get(self, db):
        store_plan(db, 1, DAY, time(10, 0), time(11, 0), "  1 DSA problem  ")
        plan = get_plan(db, 1, DAY, time(10, 0))
        assert plan is not None
        assert plan.plan_text == "1 DSA problem"  # trimmed
        assert plan.gap_end == time(11, 0)
        assert plan.reminded is False

    def test_upsert_replaces_text(self, db):
        store_plan(db, 1, DAY, time(10, 0), time(11, 0), "first")
        store_plan(db, 1, DAY, time(10, 0), time(11, 0), "second")
        assert db.query(GapPlan).count() == 1
        assert get_plan(db, 1, DAY, time(10, 0)).plan_text == "second"

    def test_stale_plans_cleaned_on_store(self, db):
        store_plan(db, 1, date(2026, 8, 2), time(10, 0), time(11, 0), "old")
        store_plan(db, 1, DAY, time(10, 0), time(11, 0), "new")
        assert db.query(GapPlan).count() == 1
        assert get_plan(db, 1, DAY, time(10, 0)).plan_text == "new"

    def test_mark_reminded(self, db):
        store_plan(db, 1, DAY, time(10, 0), time(11, 0), "x")
        plan = get_plan(db, 1, DAY, time(10, 0))
        mark_reminded(db, plan)
        assert get_plan(db, 1, DAY, time(10, 0)).reminded is True

    def test_missing_returns_none(self, db):
        assert get_plan(db, 1, DAY, time(10, 0)) is None

    def test_empty_plan_rejected(self, db):
        import pytest

        with pytest.raises(ValueError):
            store_plan(db, 1, DAY, time(10, 0), time(11, 0), "   ")
