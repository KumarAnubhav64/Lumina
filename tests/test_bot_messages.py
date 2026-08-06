from datetime import date, time

from logic.attendance import AttendanceSnapshot, RiskTier
from logic.calendar_scan import ParsedCalendarEvent
from logic.coverage import CoverageSnapshot
from logic.gaps import Gap
from logic.scan import parse_timetable_json
from models.academic import DayOfWeek, Subject, TimetableSlot
from services.attendance_service import SubjectRisk
from services.exam_service import ExamCountdown
from services.scan_service import ScanPreview, ScanResult
from bot import messages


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


class TestGapPlanMessages:
    def test_ask_text_with_following(self):
        text = messages.gap_plan_ask_text(60, time(11, 0), "DSA")
        assert "60 minutes" in text and "until DSA at 11:00" in text
        assert "ONE thing" in text

    def test_ask_text_with_hint(self):
        text = messages.gap_plan_ask_text(60, time(11, 0), "DSA", hint="DSA (1h)")
        assert "DSA (1h)" in text  # the scheduled activity is a hint, not a suggestion

    def test_ask_text_without_following(self):
        text = messages.gap_plan_ask_text(45, None, None)
        assert "until" not in text

    def test_ask_markup_skip_callback(self):
        markup = messages.gap_plan_ask_markup(date(2026, 8, 3), time(10, 0))
        data = [b.callback_data for row in markup.inline_keyboard for b in row]
        assert data == ["gapask:2026-08-03:10:00:SKIP"]

    def test_remind_text_quotes_plan(self):
        text = messages.gap_plan_remind_text("1 DSA problem", 13, "DSA", time(11, 0))
        assert "You said: 1 DSA problem" in text
        assert "13 min left" in text and "until DSA at 11:00" in text

    def test_remind_markup_buttons(self):
        markup = messages.gap_plan_remind_markup(date(2026, 8, 3), time(10, 0))
        data = [b.callback_data for row in markup.inline_keyboard for b in row]
        assert data == ["gap:2026-08-03:10:00:DO", "gap:2026-08-03:10:00:SKIP"]

    def test_confirmed_skipped_and_stale_text(self):
        assert "Got it" in messages.gap_plan_confirmed_text("1 DSA problem")
        assert "1 DSA problem" in messages.gap_plan_confirmed_text("1 DSA problem")
        assert "skipping" in messages.gap_plan_skipped_text()
        assert "already ended" in messages.gap_plan_stale_text()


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
        assert "/goal add DSA 4h" in messages.activity_usage_text()


class TestEditMessages:
    def test_timetable_text_empty(self):
        assert "No timetable slots yet" in messages.timetable_text([])

    def test_timetable_text_is_a_pre_table(self):
        dbms = Subject(name="DBMS", code="CS-3001")
        dsa = Subject(name="DSA", code="CS-3007")
        slots = [
            TimetableSlot(
                subject=dbms, day_of_week=DayOfWeek.MONDAY,
                start_time=time(9, 0), end_time=time(9, 55), room_number="R-101", is_lab=False,
            ),
            TimetableSlot(
                subject=dsa, day_of_week=DayOfWeek.MONDAY,
                start_time=time(10, 0), end_time=time(10, 55), room_number=None, is_lab=False,
            ),
            TimetableSlot(
                subject=dbms, day_of_week=DayOfWeek.TUESDAY,
                start_time=time(9, 0), end_time=time(10, 55), room_number=None, is_lab=True,
            ),
        ]
        text = messages.timetable_text(slots)
        assert text.startswith("<pre>") and text.endswith("</pre>")
        assert "Mon" in text and "Tue" in text  # compact 3-letter days
        assert "Monday" not in text
        assert "09:00-09:55" in text
        assert "DBMS 🧪" in text  # lab marker stays, inside its own cell
        assert "R-101" in text
        assert "─" in text  # header rule under the column names

    def test_timetable_table_escapes_html(self):
        tricky = Subject(name="C & C++ <3", code="CS-1")
        slots = [
            TimetableSlot(
                subject=tricky, day_of_week=DayOfWeek.MONDAY,
                start_time=time(9, 0), end_time=time(9, 55), room_number=None, is_lab=False,
            )
        ]
        text = messages.timetable_text(slots)
        assert "&amp;" in text and "&lt;" in text  # escaped inside <pre>
        assert "<3" not in text  # raw markup can never leak through

    def test_timetable_table_alignment_survives_wide_emoji(self):
        # The 🧪 lab marker is a 2-cell emoji — padding must still line every
        # grid line up at the same display width (ragged tables are noise).
        # The long subject also forces the subject column to its 14-cell cap,
        # so the table is at full width and the phone-fit invariant is real.
        dbms = Subject(name="DBMS", code="CS-3001")
        cgl = Subject(name="Computer Graphics Lab", code="CS-3101")
        slots = [
            TimetableSlot(
                subject=dbms, day_of_week=DayOfWeek.MONDAY,
                start_time=time(9, 0), end_time=time(9, 55), room_number="R-101", is_lab=True,
            ),
            TimetableSlot(
                subject=cgl, day_of_week=DayOfWeek.WEDNESDAY,
                start_time=time(14, 30), end_time=time(16, 25), room_number="R-202", is_lab=False,
            ),
        ]
        body = messages.timetable_text(slots)[len("<pre>"):-len("</pre>")]
        widths = {messages._disp_width(line) for line in body.splitlines()}
        assert len(widths) == 1  # every line is exactly as wide as the others
        # The whole point: even at full width the grid fits ~40 display cells
        # so a phone renders it unwrapped (a wide <pre> table wraps and reads
        # slower).
        assert next(iter(widths)) <= 40

    def test_disp_width_counts_zero_width_marks_as_zero(self):
        # U+FE0F (variation selector) renders as part of the emoji — it must
        # not shift the column padding.
        assert messages._disp_width("🎉️ Notes") == messages._disp_width("🎉 Notes")

    def test_timetable_view_text_escapes_usage_hint(self):
        dbms = Subject(name="DBMS", code="CS-3001")
        slots = [
            TimetableSlot(
                subject=dbms, day_of_week=DayOfWeek.MONDAY,
                start_time=time(9, 0), end_time=time(9, 55), room_number=None, is_lab=False,
            )
        ]
        usage = "/timetable edit <day> <HH:MM-HH:MM> <subject>"
        text = messages.timetable_view_text(slots, usage=usage)
        assert text.startswith("<pre>") and "</pre>" in text
        assert "&lt;day&gt;" in text and "&lt;subject&gt;" in text
        assert "<day>" not in text  # the usage hint is escaped for HTML parse mode
        # Without a usage hint the message ends at the closing tag.
        assert messages.timetable_view_text(slots).endswith("</pre>")  # lab marker

    def test_edit_ok_text(self):
        text = messages.edit_ok_text(DayOfWeek.MONDAY, time(9, 0), time(9, 55), "DBMS", "R-101")
        assert "Monday: 09:00-09:55 DBMS @ R-101 set" in text


class TestExamMessages:
    def test_list_with_countdown(self):
        exams = [ExamCountdown("DBMS", "CS-3001", date(2026, 8, 10), "Endsem", 7, 3)]
        text = messages.exam_list_text(exams)
        assert "DBMS (Endsem)" in text
        assert "in 7d" in text and "3 classes left" in text

    def test_list_empty(self):
        assert "No exams" in messages.exam_list_text([])

    def test_exam_line_past(self):
        text = messages._exam_line(ExamCountdown("DBMS", "CS", date(2026, 8, 1), None, -2, 0))
        assert "passed (2d ago)" in text


class TestCalendarMessages:
    def test_scan_preview_and_markup(self):
        events = (ParsedCalendarEvent(date(2026, 8, 15), "Independence Day", "HOLIDAY"),)
        text = messages.calendar_scan_preview_text(events)
        assert "Independence Day" in text and "Add them?" in text
        markup = messages.calendar_scan_preview_markup()
        data = [b.callback_data for row in markup.inline_keyboard for b in row]
        assert data == ["calscan:apply", "calscan:retry", "calscan:cancel"]

    def test_list_text(self):
        from models.calendar import CalendarEvent

        events = [CalendarEvent(event_date=date(2026, 8, 15), title="Independence Day", kind="HOLIDAY")]
        text = messages.calendar_list_text(events)
        assert "Independence Day" in text

    def test_applied_text_reports_skipped(self):
        assert "Added 2 events" in messages.calendar_scan_applied_text(2, 0)
        assert "1 duplicates skipped" in messages.calendar_scan_applied_text(1, 1)


class TestSyllabusMessages:
    def test_set_text(self):
        snap = CoverageSnapshot(18, 25, 72.0, "ON_TRACK")
        text = messages.syllabus_set_text("DBMS", snap)
        assert "DBMS syllabus: 18/25 (72%) — ON_TRACK" in text

    def test_list_text_is_a_pre_table(self):
        dbms = Subject(name="DBMS", code="CS-3001")
        snap = CoverageSnapshot(20, 25, 80.0, "AHEAD")
        text = messages.syllabus_list_text([(dbms, snap)])
        assert text.startswith("📚 Syllabus coverage:")
        assert "<pre>" in text and text.endswith("</pre>")
        assert "DBMS" in text and "80%" in text
        assert "🟢" in text  # AHEAD -> one-glance status dot

    def test_list_text_empty_is_escaped(self):
        text = messages.syllabus_list_text([])
        assert "No syllabus coverage set" in text
        assert "&lt;subject&gt;" in text  # safe to send with parse_mode=HTML

    def test_syllabus_table_alignment_stays_compact(self):
        # Status dots are wide emoji — padding must still line every grid
        # line up, and a long subject forces the 12-cell cap so the phone-
        # fit invariant is exercised at full width.
        dbms = Subject(name="DBMS", code="CS-3001")
        net = Subject(name="Computer Networks", code="CS-305")
        rows = [
            (dbms, CoverageSnapshot(20, 25, 80.0, "AHEAD")),
            (net, CoverageSnapshot(5, 20, 25.0, "BEHIND")),
        ]
        text = messages.syllabus_list_text(rows)
        assert "🟢" in text and "🔴" in text
        body = text.split("<pre>")[1].split("</pre>")[0]
        widths = {messages._disp_width(line) for line in body.splitlines()}
        assert len(widths) == 1  # every line is exactly as wide as the others
        assert next(iter(widths)) <= 40

    def test_syllabus_table_escapes_html_cells(self):
        tricky = Subject(name="C & C++ <3", code="CS-1")
        snap = CoverageSnapshot(5, 20, 25.0, "BEHIND")
        text = messages.syllabus_list_text([(tricky, snap)])
        assert "&amp;" in text and "&lt;" in text  # escaped inside <pre>
        assert "<3" not in text

    def test_syllabus_table_wider_numbers_auto_fit(self):
        # Multi-digit Done/Total widen their columns — the table must still
        # stay perfectly aligned (no fixed-width assumptions).
        dbms = Subject(name="DBMS", code="CS-3001")
        snap = CoverageSnapshot(105, 120, 87.5, "AHEAD")
        text = messages.syllabus_list_text([(dbms, snap)])
        assert "105" in text and "120" in text
        body = text.split("<pre>")[1].split("</pre>")[0]
        widths = {messages._disp_width(line) for line in body.splitlines()}
        assert len(widths) == 1

    def test_academic_overview_escapes_plain_sections(self):
        # Exam/calendar usage strings carry <subject>-style placeholders;
        # they're escaped so the joined overview survives parse_mode=HTML.
        text = messages.academic_overview_text([], [], [])
        assert "Academic — everything in one place" in text
        assert "&lt;subject&gt;" in text and "&lt;YYYY-MM-DD&gt;" in text
        assert "<subject>" not in text


class TestPlanScaledText:
    def test_scaled_note(self):
        from logic.scheduling import ActivityPlan

        plan = ActivityPlan(sessions=(), unscheduled=(), scaled=(("DSA", 240, 60),))
        text = messages.activity_plan_text(plan)
        assert "DSA: goal 4h, fit 1h — scaled down" in text

    def test_empty_when_only_scaled_is_empty(self):
        from logic.scheduling import ActivityPlan

        text = messages.activity_plan_text(ActivityPlan(sessions=(), unscheduled=()))
        assert "Nothing scheduled" in text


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

    def test_includes_exams_section(self):
        exams = [ExamCountdown("DBMS", "CS-3001", date(2026, 8, 10), None, 7, 3)]
        text = messages.day_status_text([], [], time(10, 0), None, None, None, exams=exams)
        assert "Exams:" in text
        assert "DBMS: in 7d" in text and "3 classes left" in text

    def test_no_exams_section_when_none(self):
        text = messages.day_status_text([], [], time(10, 0), None, None, None)
        assert "Exams:" not in text

    def test_brain_line_only_when_open_ideas(self):
        from models.idea import Idea

        text = messages.day_status_text([], [], time(10, 0), None, None, None, open_ideas=3)
        assert "3 open ideas" in text and "/idea tree" in text
        text = messages.day_status_text([], [], time(10, 0), None, None, None, open_ideas=1)
        assert "1 open idea" in text
        text = messages.day_status_text([], [], time(10, 0), None, None, None, open_ideas=0)
        assert "open idea" not in text

    def test_status_always_hints_recommend(self):
        text = messages.day_status_text([], [], time(10, 0), None, None, None)
        assert "/recommend" in text


class TestIdeaMessages:
    def test_welcome_lists_the_tiny_surface(self):
        # The welcome reflects the 11-command surface, not the old flat list.
        assert "/today" in messages.WELCOME_TEXT
        assert "/goal" in messages.WELCOME_TEXT
        assert "/idea" in messages.WELCOME_TEXT
        assert "/inspire" in messages.WELCOME_TEXT
        assert "/recommend" in messages.WELCOME_TEXT
        assert "/academic" in messages.WELCOME_TEXT
        assert "/timetable" in messages.WELCOME_TEXT
        # Old flat names are gone from the welcome's command list (aliases,
        # not advertised) — only the one-line "old names still work" note.
        assert "\n/docs" not in messages.WELCOME_TEXT
        assert "\n/ideas" not in messages.WELCOME_TEXT

    def test_saved_markup_buttons(self):
        markup = messages.idea_saved_markup(7)
        data = [b.callback_data for row in markup.inline_keyboard for b in row]
        assert data == ["idea:view:7", "idea:edit:7", "idea:done:7", "idea:del:7"]

    def test_delete_confirm_markup(self):
        markup = messages.idea_delete_confirm_markup(3)
        data = [b.callback_data for row in markup.inline_keyboard for b in row]
        assert data == ["idea:delyes:3", "idea:delnope:3"]

    def test_list_open_first_with_preview(self):
        from datetime import datetime

        from models.idea import Idea

        ideas = [
            Idea(id=1, chat_id=1, content="open idea\nsecond line", status="open",
                 created_at=datetime(2026, 8, 3)),
            Idea(id=2, chat_id=1, content="done idea", status="done",
                 created_at=datetime(2026, 8, 4)),
        ]
        text = messages.ideas_list_text(ideas)
        assert "1 open, 1 done" in text
        assert "#1 open idea" in text and "✅ #2 done idea" in text
        assert "/idea edit <id>" in text

    def test_list_photo_idea_marked(self):
        from datetime import datetime

        from models.idea import Idea

        text = messages.ideas_list_text(
            [
                Idea(
                    id=1, chat_id=1, content="", status="open", photo_file_id="F",
                    created_at=datetime(2026, 8, 3),
                )
            ]
        )
        assert "(photo) 🖼" in text

    def test_list_empty(self):
        assert "No ideas yet" in messages.ideas_list_text([])

    def test_view_text(self):
        from datetime import datetime

        from models.idea import Idea

        idea = Idea(
            id=5, chat_id=1, content="**plan**\n- step one", status="open",
            created_at=datetime(2026, 8, 3),
        )
        text = messages.idea_view_text(idea)
        assert "#5" in text and "open" in text
        assert "**plan**" in text and "step one" in text

    def test_status_text(self):
        assert "marked done" in messages.idea_status_text(1, "done")
        assert "reopened" in messages.idea_status_text(1, "open")

    def test_list_shows_tags(self):
        from datetime import datetime

        from models.idea import Idea

        idea = Idea(
            id=1, chat_id=1, content="bot #project", status="open",
            tags=["project"], created_at=datetime(2026, 8, 3),
        )
        text = messages.ideas_list_text([idea])
        assert "#project" in text

    def test_list_filtered_header(self):
        from datetime import datetime

        from models.idea import Idea

        idea = Idea(
            id=1, chat_id=1, content="x", status="open",
            tags=["project"], created_at=datetime(2026, 8, 3),
        )
        text = messages.ideas_list_text([idea], tag="project")
        assert "Brain — #project" in text

    def test_list_empty_for_tag(self):
        assert "No ideas tagged #project" in messages.ideas_list_text([], tag="project")

    def test_view_shows_tags(self):
        from datetime import datetime

        from models.idea import Idea

        idea = Idea(
            id=5, chat_id=1, content="plan", status="open",
            tags=["project", "study"], created_at=datetime(2026, 8, 3),
        )
        text = messages.idea_view_text(idea)
        assert "🏷 #project #study" in text

    def test_tags_set_and_cleared_text(self):
        assert "tagged: #a #b" in messages.idea_tags_text(1, ["a", "b"])
        assert "cleared" in messages.idea_tags_text(1, [])

    def test_usage_mentions_tags(self):
        assert "/idea tag <id>" in messages.idea_usage_text()
        assert "/idea tree <#tag>" in messages.idea_usage_text()
        assert "#hashtags" in messages.idea_usage_text()
        assert "/idea photo" in messages.idea_usage_text()
        assert "/idea docs" in messages.idea_usage_text()
        assert "never automatically" in messages.idea_usage_text()

    def test_usage_mentions_folders(self):
        assert "/idea folder <id> <path>" in messages.idea_usage_text()
        assert "/idea tree <folder>" in messages.idea_usage_text()
        assert "Obsidian" in messages.idea_usage_text()

    def test_folder_tree_text(self):
        tree = [("projects", 3, 1, [("app-ideas", 2, 0, [])]), ("study", 1, 0, [])]
        text = messages.folder_tree_text(tree, inbox_open=4)
        assert "folder tree" in text
        assert "📁 Inbox · 4 open" in text
        assert "📂 projects · 3 open (1 done)" in text
        assert "app-ideas · 2 open" in text
        assert "study · 1 open" in text
        assert "/idea folder <id> <path>" in text
        assert "/idea tree inbox" in text  # the root must stay openable

    def test_moved_text(self):
        assert "filed under projects/app" in messages.idea_moved_text(1, "projects/app")
        assert "back to Inbox" in messages.idea_moved_text(1, "")

    def test_list_folder_header(self):
        from datetime import datetime

        from models.idea import Idea

        idea = Idea(
            id=1, chat_id=1, content="x", status="open",
            folder="projects/app-ideas", created_at=datetime(2026, 8, 3),
        )
        text = messages.ideas_list_text([idea], folder="projects/app-ideas")
        assert "Brain — projects/app-ideas" in text

    def test_list_empty_for_folder_with_subfolder_hint(self):
        text = messages.ideas_list_text([], folder="projects", subfolders=["projects/app-ideas"])
        assert "No ideas in 'projects'" in text
        assert "/idea tree projects/app-ideas" in text

    def test_view_shows_folder(self):
        from datetime import datetime

        from models.idea import Idea

        idea = Idea(
            id=5, chat_id=1, content="plan", status="open",
            folder="projects/app-ideas", created_at=datetime(2026, 8, 3),
        )
        text = messages.idea_view_text(idea)
        assert "📁 projects/app-ideas" in text

    def test_inspire_usage_mentions_tag(self):
        assert "/inspire <#tag>" in messages.inspire_usage_text()

    def test_docs_markdown(self):
        from datetime import datetime

        from models.idea import Idea

        ideas = [
            Idea(
                id=1, chat_id=1, content="build a bot #project", status="open",
                tags=["project"], created_at=datetime(2026, 8, 3),
            ),
            Idea(
                id=2, chat_id=1, content="done thing", status="done",
                tags=[], created_at=datetime(2026, 8, 4),
            ),
        ]
        text = messages.ideas_docs_markdown(ideas, generated_at="2026-08-06 10:00")
        assert "# 🧠 Lumina Brain" in text
        assert "**Open:** 1 · **Done:** 1" in text
        assert "Generated: 2026-08-06 10:00" in text
        assert "## Inbox" in text
        assert "tags: #project" in text
        assert "build a bot" in text and "done thing" in text
        # done ideas carry a meta marker
        assert "; done" in text

    def test_docs_markdown_groups_by_folder(self):
        from datetime import datetime

        from models.idea import Idea

        ideas = [
            Idea(
                id=1, chat_id=1, content="inbox note", status="open",
                created_at=datetime(2026, 8, 3),
            ),
            Idea(
                id=2, chat_id=1, content="filed note", status="open",
                folder="projects/app-ideas", created_at=datetime(2026, 8, 3),
            ),
            Idea(
                id=3, chat_id=1, content="study note", status="done",
                folder="study", created_at=datetime(2026, 8, 4),
            ),
        ]
        text = messages.ideas_docs_markdown(ideas)
        # Inbox first, then folders alphabetically.
        assert text.index("## Inbox") < text.index("## projects")
        assert text.index("## projects") < text.index("## study")
        assert "filed note" in text and "study note" in text

    def test_photo_instructions(self):
        assert "Send me the photo" in messages.idea_photo_instructions_text()

    def test_docs_empty_text(self):
        assert "No ideas yet" in messages.docs_empty_text()
