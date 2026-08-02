from datetime import date, time

from logic.attendance import RiskTier
from logic.gaps import Gap
from logic.scan import parse_timetable_json
from services.attendance_service import SubjectRisk
from services.scan_service import ScanPreview, ScanResult
from bot import messages

from logic.attendance import AttendanceSnapshot


def snap(percentage, tier, present, total, bunk=0, recover=0, cliff=0):
    return AttendanceSnapshot(
        present=present,
        total=total,
        target=75.0,
        percentage=percentage,
        tier=tier,
        bunk_allowance=bunk,
        recovery_classes=recover,
        recovery_if_skip_next=cliff,
    )


class TestAttendancePrompt:
    def test_text(self):
        text = messages.attendance_prompt_text("DBMS", time(9, 0), time(10, 0))
        assert "DBMS" in text and "09:00-10:00" in text

    def test_markup_callback_data(self):
        markup = messages.attendance_prompt_markup("DBMS301", date(2026, 8, 3))
        buttons = [b.callback_data for row in markup.inline_keyboard for b in row]
        assert buttons == [
            "log:DBMS301:2026-08-03:PRESENT",
            "log:DBMS301:2026-08-03:ABSENT",
            "log:DBMS301:2026-08-03:CANCELLED",
        ]


class TestGapNudge:
    def test_text_with_following(self):
        gap = Gap(time(10, 0), time(11, 0), 60)
        text = messages.gap_nudge_text(gap, "DSA", "Japanese")
        assert "60-minute gap" in text and "until DSA at 11:00" in text and "Japanese" in text

    def test_text_without_following(self):
        gap = Gap(time(10, 0), time(11, 0), 60)
        text = messages.gap_nudge_text(gap, None, "revision")
        assert "until" not in text

    def test_markup_callback_data(self):
        markup = messages.gap_nudge_markup(date(2026, 8, 3), time(10, 0))
        data = [b.callback_data for row in markup.inline_keyboard for b in row]
        assert data == ["gap:2026-08-03:10:00:DO", "gap:2026-08-03:10:00:SKIP"]


class TestReportText:
    def test_lines(self):
        subjects = [
            SubjectRisk("CS201", "DSA", snap(90.0, RiskTier.SAFE, 36, 40, bunk=8)),
            SubjectRisk("CS305", "Networks", snap(50.0, RiskTier.CRITICAL, 20, 40, recover=40, cliff=43)),
        ]
        text = messages.report_text(subjects)
        assert "🟢 DSA" in text and "bunk 8" in text
        assert "🔴 Networks" in text and "skip 1 → 43" in text

    def test_empty(self):
        assert "No attendance data yet" in messages.report_text([])


class TestRiskAlertText:
    def test_critical_cliff(self):
        subjects = [SubjectRisk("CS305", "Networks", snap(50.0, RiskTier.CRITICAL, 20, 40, recover=40, cliff=43))]
        text = messages.risk_alert_text(subjects)
        assert "Skip one more" in text and "43" in text

    def test_warning_bunk(self):
        subjects = [SubjectRisk("DBMS301", "DBMS", snap(75.0, RiskTier.WARNING, 30, 40, bunk=0))]
        text = messages.risk_alert_text(subjects)
        assert "at most 0 more class" in text


class TestScanMessages:
    def test_preview_shows_new_subjects_and_replace_warning(self):
        parsed = parse_timetable_json(
            '{"slots": [{"day": "MONDAY", "subject": "DBMS", "code": "DBMS301", "start": "09:00", "end": "10:00"}]}'
        )
        preview = ScanPreview(existing_slots=1, new_subjects=("DBMS",), slot_count=1)
        text = messages.scan_preview_text(parsed, preview)
        assert "Subjects (1)" in text and "DBMS (DBMS301)" in text
        assert "replaces the current timetable (1 slots)" in text
        assert "New subjects to create: DBMS" in text
        # The schedule (with times) must be visible for verification.
        assert "📅 Schedule:" in text and "Monday" in text
        assert "09:00-10:00 DBMS (DBMS301)" in text

    def test_preview_shows_times_grouped_by_day_with_lab_marker(self):
        parsed = parse_timetable_json(
            '{"slots": ['
            '{"day": "MONDAY", "subject": "DBMS", "code": "CS-3001", "start": "10:00", "end": "10:55"},'
            '{"day": "MONDAY", "subject": "DBMS Lab", "code": "CS-3101 Lab1", "start": "14:30", "end": "16:25"},'
            '{"day": "TUESDAY", "subject": "Comp Arch", "code": "CS-3007", "start": "09:00", "end": "09:55"}'
            ']}'
        )
        preview = ScanPreview(existing_slots=0, new_subjects=(), slot_count=3)
        text = messages.scan_preview_text(parsed, preview)
        assert "10:00-10:55 DBMS (CS-3001)" in text
        assert "14:30-16:25 DBMS Lab 🧪 (CS-3101)" in text  # lab marker + normalized code
        assert "09:00-09:55 Comp Arch (CS-3007)" in text
        assert text.index("Monday") < text.index("Tuesday")

    def test_preview_flags_same_name_for_multiple_codes(self):
        # The exact pathology seen on the real photo: CS-3101 and CS-3105 both
        # resolved to 'Computer Graphics Lab'.
        parsed = parse_timetable_json(
            '{"slots": ['
            '{"day": "MONDAY", "subject": "Computer Graphics Lab", "code": "CS-3101 Lab1", "start": "14:30", "end": "16:25"},'
            '{"day": "WEDNESDAY", "subject": "Computer Graphics Lab", "code": "CS-3105 Labl", "start": "14:30", "end": "16:25"}'
            ']}'
        )
        preview = ScanPreview(existing_slots=0, new_subjects=(), slot_count=2)
        text = messages.scan_preview_text(parsed, preview)
        assert "one name was read for multiple codes" in text.lower()
        assert "Computer Graphics Lab" in text
        assert "CS-3101" in text and "CS-3105" in text

    def test_preview_without_replace_warning_when_empty(self):
        parsed = parse_timetable_json(
            '{"slots": [{"day": "MONDAY", "subject": "DBMS", "start": "09:00", "end": "10:00"}]}'
        )
        preview = ScanPreview(existing_slots=0, new_subjects=(), slot_count=1)
        text = messages.scan_preview_text(parsed, preview)
        assert "replaces" not in text and "New subjects" not in text

    def test_applied_text(self):
        parsed = parse_timetable_json(
            '{"slots": [{"day": "MONDAY", "subject": "DBMS", "start": "09:00", "end": "10:00"}]}'
        )
        text = messages.scan_applied_text(ScanResult(1, 1), parsed)
        assert "1 weekly classes" in text and "New subjects created: 1" in text
        assert "Attendance history is untouched" in text

    def test_preview_markup(self):
        markup = messages.scan_preview_markup()
        data = [b.callback_data for row in markup.inline_keyboard for b in row]
        assert data == ["scan:apply", "scan:retry", "scan:cancel"]


class TestActivityMessages:
    def test_plan_text_with_sessions(self):
        from logic.scheduling import ActivityPlan, PlannedSession

        plan = ActivityPlan(
            sessions=(
                PlannedSession("Japanese", time(9, 55), time(10, 25), 30),
                PlannedSession("DSA", time(16, 25), time(20, 25), 240),
            ),
            unscheduled=(),
        )
        text = messages.activity_plan_text(plan)
        assert "09:55-10:25 Japanese (30m)" in text
        assert "16:25-20:25 DSA (4h)" in text

    def test_plan_text_reports_unscheduled(self):
        from logic.scheduling import ActivityPlan

        text = messages.activity_plan_text(ActivityPlan(sessions=(), unscheduled=(("DSA", 25),)))
        assert "DSA: 25m didn't fit" in text

    def test_day_status_includes_plan_when_given(self):
        from logic.scheduling import ActivityPlan, PlannedSession

        plan = ActivityPlan(
            sessions=(PlannedSession("DSA", time(16, 25), time(20, 25), 240),),
            unscheduled=(),
        )
        text = messages.day_status_text([], [], time(10, 0), None, None, None, plan)
        assert "Today's plan:" in text
        assert "16:25-20:25 DSA (4h)" in text

    def test_day_status_without_plan_has_no_plan_section(self):
        text = messages.day_status_text([], [], time(10, 0), None, None, None)
        assert "Today's plan:" not in text

    def test_added_and_usage_text(self):
        assert "4h" in messages.activity_added_text("DSA", 240)
        assert "/add DSA 4h" in messages.activity_usage_text()


class TestDayStatusText:
    def test_free_gap(self):
        from services.timetable_service import TimetableEntry

        entries = [
            TimetableEntry(time(9, 0), time(10, 0), "DBMS", "R-101"),
            TimetableEntry(time(11, 0), time(12, 0), "DSA", "R-102"),
        ]
        gaps = [Gap(time(10, 0), time(11, 0), 60)]
        text = messages.day_status_text(entries, gaps, time(10, 30), None, gaps[0], entries[1])
        assert "Free for 60 min until 11:00" in text
        assert "(60 min) before DSA" in text

    def test_no_classes(self):
        text = messages.day_status_text([], [], time(10, 0), None, None, None)
        assert "No classes today." in text
