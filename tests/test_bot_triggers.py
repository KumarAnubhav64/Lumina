from datetime import date, datetime, time, timedelta

from logic.attendance import RiskTier
from models.academic import AttendanceLog, AttendanceStatus, DayOfWeek, Subject, TimetableSlot
from models.bot import BotState, GapPlan
from services.attendance_service import find_subject, risk_report
from bot import triggers
from bot.triggers import (
    due_attendance_prompts,
    due_gap_plan_asks,
    due_gap_plan_reminders,
    due_risk_alert,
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


class TestGapPlanAsks:
    def _seed(self, db):
        dbms = add_subject(db)
        dsa = add_subject(db, code="CS201", name="DSA")
        add_slot(db, dbms, DayOfWeek.MONDAY, time(9, 0), time(10, 0))
        add_slot(db, dsa, DayOfWeek.MONDAY, time(11, 0), time(12, 0))
        return dbms, dsa

    def test_ask_in_long_gap(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 10, 30)  # 60-min gap
        asks = due_gap_plan_asks(db, now)
        assert len(asks) == 1
        assert asks[0].duration_minutes == 60
        assert asks[0].following_subject == "DSA"

    def test_no_ask_when_not_in_gap(self, db):
        self._seed(db)
        assert due_gap_plan_asks(db, datetime(2026, 8, 3, 9, 30)) == []

    def test_no_ask_after_hours(self, db):
        self._seed(db)
        assert due_gap_plan_asks(db, datetime(2026, 8, 3, 21, 30)) == []

    def test_no_ask_when_silent(self, db):
        self._seed(db)
        set_silent_mode(db, True)
        assert due_gap_plan_asks(db, datetime(2026, 8, 3, 10, 30)) == []

    def test_ask_fires_even_when_budget_exhausted(self, db):
        # The ask is a functional question (it needs the user's input), so it
        # is NOT gated by the daily proactive budget — the reminder is.
        self._seed(db)
        from models.bot import InteractionLog

        for i in range(5):
            db.add(
                InteractionLog(
                    event_type=triggers.EVENT_RISK_ALERT,
                    key=f"b-{i}",
                    created_at=datetime(2026, 8, 3, 8, 0),
                )
            )
        db.commit()
        asks = due_gap_plan_asks(db, datetime(2026, 8, 3, 10, 30))
        assert len(asks) == 1

    def test_no_duplicate_ask(self, db):
        self._seed(db)
        now = datetime(2026, 8, 3, 10, 30)
        asks = due_gap_plan_asks(db, now)
        triggers.mark_plan_ask_sent(db, asks[0])
        assert due_gap_plan_asks(db, now) == []

    def test_ask_hints_scheduled_activity(self, db):
        # The scheduled activity is a HINT now, not a suggestion — the plan
        # must come from the user, but they get to see what was planned.
        from models.activity import DailyActivity

        self._seed(db)
        db.add(DailyActivity(name="DSA", minutes_per_day=240))
        db.add(DailyActivity(name="Japanese", minutes_per_day=30))
        db.commit()
        asks = due_gap_plan_asks(db, datetime(2026, 8, 3, 10, 30))
        assert len(asks) == 1
        assert asks[0].hint == "DSA (1h)"


class TestGapPlanReminders:
    def _commit(self, db, gap_start=time(10, 0), gap_end=time(11, 0)):
        plan = GapPlan(
            chat_id=1, day=MONDAY, gap_start=gap_start, gap_end=gap_end,
            plan_text="1 DSA problem",
        )
        db.add(plan)
        db.commit()
        return plan

    def test_reminder_when_plan_nearly_over(self, db):
        self._commit(db)
        reminders = due_gap_plan_reminders(db, datetime(2026, 8, 3, 10, 47))  # 13 min left
        assert len(reminders) == 1
        assert reminders[0].plan_text == "1 DSA problem"
        assert reminders[0].remaining_minutes == 13

    def test_no_reminder_too_early(self, db):
        self._commit(db)
        # 40 min left — before the ~15-min reminder window.
        assert due_gap_plan_reminders(db, datetime(2026, 8, 3, 10, 20)) == []

    def test_no_reminder_before_gap(self, db):
        self._commit(db)
        assert due_gap_plan_reminders(db, datetime(2026, 8, 3, 9, 55)) == []

    def test_no_reminder_after_gap(self, db):
        self._commit(db)
        assert due_gap_plan_reminders(db, datetime(2026, 8, 3, 11, 5)) == []

    def test_no_reminder_without_plan(self, db):
        assert due_gap_plan_reminders(db, datetime(2026, 8, 3, 10, 47)) == []

    def test_no_reminder_after_marked(self, db):
        plan = self._commit(db)
        reminders = due_gap_plan_reminders(db, datetime(2026, 8, 3, 10, 47))
        triggers.mark_plan_reminded(db, reminders[0])
        assert plan.reminded is True
        assert due_gap_plan_reminders(db, datetime(2026, 8, 3, 10, 47)) == []

    def test_reminder_gated_by_budget(self, db):
        self._commit(db)
        from models.bot import InteractionLog

        # Two proactive events today exhaust the budget of 2 — no reminder.
        for i in range(2):
            db.add(
                InteractionLog(
                    event_type=triggers.EVENT_RISK_ALERT,
                    key=f"b-{i}",
                    created_at=datetime(2026, 8, 3, 8, 0),
                )
            )
        db.commit()
        assert due_gap_plan_reminders(db, datetime(2026, 8, 3, 10, 47)) == []

    def test_reminder_gated_by_silent(self, db):
        self._commit(db)
        set_silent_mode(db, True)
        assert due_gap_plan_reminders(db, datetime(2026, 8, 3, 10, 47)) == []

    def test_reminder_gated_by_after_hours(self, db):
        self._commit(db, gap_start=time(20, 0), gap_end=time(21, 30))
        # In the gap with 10 min left, but past the 21:00 cutoff.
        assert due_gap_plan_reminders(db, datetime(2026, 8, 3, 21, 20)) == []


class TestWeeklyDigest:
    def test_fires_sunday_evening(self, db):
        digests = triggers.due_weekly_digest(db, datetime(2026, 8, 9, 19, 2))  # Sunday
        assert len(digests) == 1

    def test_no_fire_on_other_days(self, db):
        assert triggers.due_weekly_digest(db, datetime(2026, 8, 10, 19, 2)) == []  # Monday
        assert triggers.due_weekly_digest(db, datetime(2026, 8, 8, 19, 2)) == []  # Saturday

    def test_no_fire_outside_window(self, db):
        assert triggers.due_weekly_digest(db, datetime(2026, 8, 9, 18, 0)) == []
        assert triggers.due_weekly_digest(db, datetime(2026, 8, 9, 19, 30)) == []

    def test_fires_anywhere_in_widened_window(self, db):
        # Window is 19:00-19:20 (wider than the 15-min trigger interval so a
        # tick is guaranteed to land inside it — a 5-min window would be
        # missable).
        assert len(triggers.due_weekly_digest(db, datetime(2026, 8, 9, 19, 10))) == 1
        assert len(triggers.due_weekly_digest(db, datetime(2026, 8, 9, 19, 19))) == 1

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
