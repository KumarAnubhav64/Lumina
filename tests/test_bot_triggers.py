from datetime import date, datetime, time, timedelta

from logic.attendance import RiskTier
from models.academic import AttendanceLog, AttendanceStatus, DayOfWeek, Subject, TimetableSlot
from models.bot import BotState
from services.attendance_service import find_subject, risk_report
from bot import triggers
from bot.triggers import (
    due_attendance_prompts,
    due_gap_nudges,
    due_risk_alert,
    mark_nudge_sent,
    set_silent_mode,
)

MONDAY = date(2026, 8, 3)


def add_subject(db, code="DBMS301", name="DBMS", target=75.0):
    subject = Subject(name=name, code=code, professor_name="Prof", target_attendance_percentage=target)
    db.add(subject)
    db.flush()
    return subject


def add_slot(db, subject, day, start, end):
    db.add(
        TimetableSlot(
            subject_id=subject.id,
            day_of_week=day,
            start_time=start,
            end_time=end,
            room_number=None,
            is_lab=False,
        )
    )
    db.flush()


def add_logs(db, subject, present, absent, day=MONDAY):
    # One log per subject per day (unique constraint) — spread across days.
    for i in range(present):
        db.add(
            AttendanceLog(
                subject_id=subject.id,
                date=day - timedelta(days=i),
                status=AttendanceStatus.PRESENT,
            )
        )
    for i in range(absent):
        db.add(
            AttendanceLog(
                subject_id=subject.id,
                date=day - timedelta(days=present + i),
                status=AttendanceStatus.ABSENT,
            )
        )
    db.flush()


class TestAttendancePrompts:
    def _seed(self, db):
        subject = add_subject(db)
        add_slot(db, subject, DayOfWeek.MONDAY, time(9, 0), time(10, 0))
        return subject

    def test_prompts_class_ended_recently(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 10, 5)  # class ended 5 min ago
        prompts = due_attendance_prompts(db, now)
        assert len(prompts) == 1
        assert prompts[0].subject_code == "DBMS301"

    def test_no_prompt_outside_window(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 10, 40)  # ended 40 min ago
        assert due_attendance_prompts(db, now) == []

    def test_no_prompt_while_class_running(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 9, 30)
        assert due_attendance_prompts(db, now) == []

    def test_no_prompt_if_already_logged(self, db):
        subject = self._seed(db)
        db.add(AttendanceLog(subject_id=subject.id, date=MONDAY, status=AttendanceStatus.PRESENT))
        db.flush()
        now = datetime(2026, 8, 3, 10, 5)
        assert due_attendance_prompts(db, now) == []

    def test_no_duplicate_prompt_after_mark(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 10, 5)
        prompts = due_attendance_prompts(db, now)
        triggers.mark_prompt_sent(db, prompts[0])
        assert due_attendance_prompts(db, now) == []

    def test_prompts_ignore_silent_mode(self, db):
        # attendance prompts are functional (one-tap contract), not gated by /silent
        self._seed(db)
        set_silent_mode(db, True)
        now = datetime(2026, 8, 3, 10, 5)
        assert len(due_attendance_prompts(db, now)) == 1


class TestGapNudges:
    def _seed(self, db):
        dbms = add_subject(db)
        dsa = add_subject(db, code="CS201", name="DSA")
        add_slot(db, dbms, DayOfWeek.MONDAY, time(9, 0), time(10, 0))
        add_slot(db, dsa, DayOfWeek.MONDAY, time(11, 0), time(12, 0))
        return dbms, dsa

    def test_nudges_in_long_gap(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 10, 30)  # 60-min gap
        nudges = due_gap_nudges(db, now)
        assert len(nudges) == 1
        assert nudges[0].duration_minutes == 60
        assert nudges[0].following_subject == "DSA"

    def test_no_nudge_when_not_in_gap(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 9, 30)  # in class
        assert due_gap_nudges(db, now) == []

    def test_no_nudge_after_hours(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 21, 30)
        assert due_gap_nudges(db, now) == []

    def test_no_nudge_when_silent(self, db):
        self._seed(db)
        set_silent_mode(db, True)
        now = datetime(2026, 8, 3, 10, 30)
        assert due_gap_nudges(db, now) == []

    def test_no_nudge_when_budget_exhausted(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 10, 30)
        nudges = due_gap_nudges(db, now)
        mark_nudge_sent(db, nudges[0])
        # add a second proactive event today to exhaust the budget of 2
        from models.bot import InteractionLog

        db.add(
            InteractionLog(
                event_type=triggers.EVENT_RISK_ALERT,
                key="2026-08-03",
                created_at=now,
            )
        )
        db.commit()
        assert due_gap_nudges(db, now) == []

    def test_no_duplicate_nudge(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 10, 30)
        nudges = due_gap_nudges(db, now)
        mark_nudge_sent(db, nudges[0])
        assert due_gap_nudges(db, now) == []

    def test_nudge_suggests_scheduled_activity(self, db):
        from models.activity import DailyActivity

        # Seeds: classes 09:00-10:00 and 11:00-12:00 → gap 10:00-11:00 (60 min).
        # Gaps fill before the evening window, so DSA's first session starts
        # right at 10:00 — the nudge must say exactly that, not a guess.
        self._seed(db)
        db.add(DailyActivity(name="DSA", minutes_per_day=240))
        db.add(DailyActivity(name="Japanese", minutes_per_day=30))
        db.commit()
        now = datetime(2026, 8, 3, 10, 30)
        nudges = due_gap_nudges(db, now)
        assert len(nudges) == 1
        assert nudges[0].suggestion == "DSA (1h)"

    def test_nudge_falls_back_to_goals_without_activities(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 10, 30)
        nudges = due_gap_nudges(db, now)
        assert nudges[0].suggestion in triggers.SUGGESTED_GOALS

    def test_nudge_does_not_suggest_ended_session(self, db):
        from models.activity import DailyActivity

        # Japanese (30 min) schedules into the 10:00-11:00 gap as 10:00-10:30.
        # A nudge at 10:35 must not recommend a session that already ended.
        self._seed(db)
        db.add(DailyActivity(name="Japanese", minutes_per_day=30))
        db.commit()
        nudges = due_gap_nudges(db, datetime(2026, 8, 3, 10, 35))
        assert len(nudges) == 1
        assert nudges[0].suggestion in triggers.SUGGESTED_GOALS


class TestWeeklyDigest:
    def test_fires_sunday_evening(self, db):
        digests = triggers.due_weekly_digest(db, datetime(2026, 8, 9, 19, 2))  # Sunday
        assert len(digests) == 1

    def test_no_fire_on_other_days(self, db):
        assert triggers.due_weekly_digest(db, datetime(2026, 8, 10, 19, 2)) == []  # Monday
        assert triggers.due_weekly_digest(db, datetime(2026, 8, 8, 19, 2)) == []  # Saturday

    def test_no_fire_outside_window(self, db):
        assert triggers.due_weekly_digest(db, datetime(2026, 8, 9, 18, 0)) == []
        assert triggers.due_weekly_digest(db, datetime(2026, 8, 9, 19, 10)) == []

    def test_once_per_sunday(self, db):
        digests = triggers.due_weekly_digest(db, datetime(2026, 8, 9, 19, 2))
        triggers.mark_digest_sent(db, digests[0])
        assert triggers.due_weekly_digest(db, datetime(2026, 8, 9, 19, 2)) == []

    def test_gated_by_silent_mode(self, db):
        set_silent_mode(db, True)
        assert triggers.due_weekly_digest(db, datetime(2026, 8, 9, 19, 2)) == []

    def test_not_blocked_by_daily_proactive_budget(self, db):
        # A full proactive budget on Sunday must not suppress the weekly recap.
        from models.bot import InteractionLog

        for i in range(5):
            db.add(
                InteractionLog(
                    event_type=triggers.EVENT_GAP_NUDGE,
                    key=f"budget-{i}",
                    created_at=datetime(2026, 8, 9, 10, 0),
                )
            )
        db.commit()
        assert len(triggers.due_weekly_digest(db, datetime(2026, 8, 9, 19, 2))) == 1


class TestRiskAlert:
    def _seed_critical(self, db):
        subject = add_subject(db)
        add_slot(db, subject, DayOfWeek.MONDAY, time(9, 0), time(10, 0))
        add_logs(db, subject, present=2, absent=8)  # 20% -> CRITICAL
        return subject

    def test_alert_in_morning_window(self, db):
        self._seed_critical(db)
        now = datetime(2026, 8, 3, 8, 30)
        alerts = due_risk_alert(db, now)
        assert len(alerts) == 1
        assert alerts[0].day == MONDAY

    def test_no_alert_outside_window(self, db):
        self._seed_critical(db)
        now = datetime(2026, 8, 3, 10, 30)
        assert due_risk_alert(db, now) == []

    def test_no_alert_when_safe(self, db):
        subject = add_subject(db)
        add_slot(db, subject, DayOfWeek.MONDAY, time(9, 0), time(10, 0))
        add_logs(db, subject, present=9, absent=1)  # 90% -> SAFE
        now = datetime(2026, 8, 3, 8, 30)
        assert due_risk_alert(db, now) == []

    def test_no_alert_twice_per_day(self, db):
        self._seed_critical(db)
        now = datetime(2026, 8, 3, 8, 30)
        alerts = due_risk_alert(db, now)
        triggers.mark_alert_sent(db, alerts[0])
        assert due_risk_alert(db, now) == []


class TestFindSubject:
    def test_by_name_and_code_case_insensitive(self, db):
        subject = add_subject(db)
        assert find_subject(db, "DBMS") is subject
        assert find_subject(db, "dbms301") is subject
        assert find_subject(db, "DBMS301") is subject

    def test_unknown(self, db):
        assert find_subject(db, "Physics") is None


class TestSilentMode:
    def test_default_off(self, db):
        assert triggers.silent_mode(db) is False

    def test_toggle(self, db):
        set_silent_mode(db, True)
        assert triggers.silent_mode(db) is True
        set_silent_mode(db, False)
        assert triggers.silent_mode(db) is False


class TestRiskReportIntegration:
    def test_counts_ignore_cancelled(self, db):
        subject = add_subject(db)
        add_slot(db, subject, DayOfWeek.MONDAY, time(9, 0), time(10, 0))
        add_logs(db, subject, present=3, absent=1)
        db.add(
            AttendanceLog(
                subject_id=subject.id,
                date=MONDAY - timedelta(days=30),
                status=AttendanceStatus.CANCELLED,
            )
        )
        db.flush()
        report = risk_report(db)
        assert len(report) == 1
        assert report[0].snapshot.percentage == 75.0
        assert report[0].snapshot.tier is RiskTier.WARNING
        assert report[0].snapshot.total == 4  # CANCELLED excluded
