"""Command-recommender tests (logic/recommend.py — the agentic /recommend)."""

from datetime import time

from logic.recommend import Situation, recommend, situation_text


def _situation(**over):
    base = dict(
        now=time(14, 0),
        in_gap=False,
        gap_minutes=0,
        next_class_at=None,
        classes_today=0,
        critical=(),
        at_risk=(),
        exams_soon=(),
        coverage=(),
        open_ideas=0,
        inbox_open=0,
        filed_folders=0,
        goals=0,
        unscheduled=(),
        silent=False,
        has_timetable=True,
        events_today=(),
    )
    base.update(over)
    return Situation(**base)


def _commands(s):
    return [x.command for x in recommend(s)]


class TestRules:
    def test_fallback_today(self):
        assert _commands(_situation()) == ["/today"]

    def test_missing_timetable_is_top(self):
        s = _situation(has_timetable=False, open_ideas=1, inbox_open=2)
        assert _commands(s)[0] == "/timetable scan"

    def test_critical_report_first(self):
        s = _situation(critical=("DBMS",), at_risk=("DSA",))
        out = recommend(s)
        assert out[0].command == "/today report"
        assert "DBMS" in out[0].reason and "critical" in out[0].reason

    def test_warning_report(self):
        s = _situation(at_risk=("DSA",))
        out = recommend(s)
        assert out[0].command == "/today report"
        assert "slipping" in out[0].reason

    def test_exam_soon_label(self):
        s = _situation(exams_soon=(("DBMS", 3),))
        out = recommend(s)
        assert any(x.command == "/academic exam" and "in 3d" in x.reason for x in out)

    def test_exam_today_and_tomorrow_labels(self):
        assert any("(today)" in x.reason for x in recommend(_situation(exams_soon=(("A", 0),))))
        assert any("(tomorrow)" in x.reason for x in recommend(_situation(exams_soon=(("A", 1),))))

    def test_exam_with_incomplete_coverage_suggests_syllabus(self):
        s = _situation(exams_soon=(("DBMS", 3),), coverage=(("DBMS", 18, 25),))
        assert "/academic syllabus DBMS" in _commands(s)

    def test_complete_coverage_means_no_syllabus(self):
        s = _situation(exams_soon=(("DBMS", 3),), coverage=(("DBMS", 25, 25),))
        assert "/academic syllabus" not in _commands(s)

    def test_gap_with_goals_schedules_now(self):
        s = _situation(in_gap=True, gap_minutes=45, goals=2)
        acts = [x for x in recommend(s) if x.command == "/goal"]
        assert acts and acts[0].priority == 0
        assert "45 free minutes" in acts[0].reason

    def test_short_gap_with_goals_is_lower_priority(self):
        s = _situation(in_gap=True, gap_minutes=10, goals=2)
        acts = [x for x in recommend(s) if x.command == "/goal"]
        assert acts and acts[0].priority == 2

    def test_gap_without_goals_suggests_add(self):
        s = _situation(in_gap=True, gap_minutes=45, goals=0)
        assert any(x.command.startswith("/goal") for x in recommend(s))

    def test_open_ideas_and_inbox_when_free(self):
        s = _situation(open_ideas=3, inbox_open=1)
        commands = _commands(s)
        assert "/inspire" in commands and "/idea tree inbox" in commands

    def test_open_ideas_not_suggested_in_class(self):
        # Classes all day, no gap, next class soon — inspire is noise.
        s = _situation(open_ideas=3, classes_today=4, next_class_at=time(14, 30), in_gap=False)
        assert "/inspire" not in _commands(s)

    def test_unscheduled_goals_reported(self):
        s = _situation(goals=2, unscheduled=("DSA",))
        acts = [x for x in recommend(s) if x.command == "/goal"]
        assert acts and "DSA" in acts[0].reason

    def test_silent_off(self):
        assert "/silent off" in _commands(_situation(silent=True))

    def test_events_today(self):
        s = _situation(events_today=("Independence Day",))
        assert any(x.command == "/academic calendar" for x in recommend(s))

    def test_evening_docs_wrap_up(self):
        s = _situation(now=time(21, 0), open_ideas=2)
        assert any(x.command == "/idea docs" for x in recommend(s))

    def test_no_evening_docs_in_morning(self):
        s = _situation(now=time(9, 0), open_ideas=2)
        assert "/idea docs" not in _commands(s)

    def test_priorities_are_sorted(self):
        s = _situation(
            critical=("DBMS",),
            exams_soon=(("DSA", 5),),
            in_gap=True,
            gap_minutes=40,
            goals=1,
            open_ideas=2,
            inbox_open=1,
        )
        priorities = [x.priority for x in recommend(s)]
        assert priorities == sorted(priorities)

    def test_today_is_always_last(self):
        s = _situation(critical=("DBMS",), exams_soon=(("A", 2),))
        assert _commands(s)[-1] == "/today"


class TestSituationText:
    def test_renders_everything(self):
        s = _situation(
            now=time(14, 32),
            in_gap=True,
            gap_minutes=45,
            next_class_at=time(15, 15),
            classes_today=3,
            exams_soon=(("DBMS", 3),),
            coverage=(("DBMS", 18, 25),),
            open_ideas=5,
            inbox_open=2,
            filed_folders=3,
            goals=2,
            unscheduled=("DSA",),
            events_today=("Independence Day",),
        )
        text = situation_text(s)
        assert "TIME: " in text and "free for 45 min" in text
        assert "next class 15:15" in text and "3 classes today" in text
        assert "EXAMS: DBMS (in 3d)" in text
        assert "SYLLABUS: DBMS 18/25" in text
        assert "IDEAS: 5 open · 2 unfiled · 3 folders" in text
        assert "GOALS: 2 set · didn't fit: DSA" in text
        assert "CALENDAR: Independence Day" in text
        assert "TIMETABLE: yes" in text and "SILENT: off" in text

    def test_minimal_situation(self):
        text = situation_text(_situation())
        assert "TIME:" in text and "IDEAS" not in text and "RISK" not in text
