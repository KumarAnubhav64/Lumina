import io
from datetime import date, time

import pytest

from app.config import settings
from logic.scan import parse_timetable_json
from models.academic import AttendanceLog, AttendanceStatus, DayOfWeek, Subject, TimetableSlot
from services.scan_service import ScanError, apply_timetable, extract_timetable, match_subjects
from services.vision import prepare_image, strip_think_blocks

VALID_JSON = """{"slots": [
    {"day": "MONDAY", "subject": "DBMS", "code": "DBMS301", "start": "09:00", "end": "10:00", "room": "R-101"},
    {"day": "MONDAY", "subject": "AI", "code": "AI401", "start": "11:00", "end": "12:00"}
]}"""


class _Message:
    def __init__(self, text):
        self.content = text


class _Choice:
    def __init__(self, text):
        self.message = _Message(text)


class _Response:
    def __init__(self, text):
        self.choices = [_Choice(text)]


class _Completions:
    def __init__(self, text):
        self.text = text
        self.captured = None

    def create(self, **kwargs):
        self.captured = kwargs
        return _Response(self.text)


class FakeGroqClient:
    def __init__(self, text=VALID_JSON):
        self._completions = _Completions(text)
        self.chat = type("_Chat", (), {"completions": self._completions})()

    @property
    def captured(self):
        return self._completions.captured


def _seed_existing(db):
    existing = Subject(name="DBMS", code="DBMS301", target_attendance_percentage=75.0)
    db.add(existing)
    db.flush()
    db.add(
        TimetableSlot(
            subject_id=existing.id,
            day_of_week=DayOfWeek.MONDAY,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )
    )
    db.add(
        AttendanceLog(
            subject_id=existing.id,
            date=date(2026, 8, 3),
            status=AttendanceStatus.PRESENT,
        )
    )
    db.flush()
    return existing


class TestExtractTimetable:
    def test_returns_parsed_timetable(self):
        client = FakeGroqClient()
        parsed = extract_timetable(b"fake-image", client=client)
        assert parsed.weekly_slot_count() == 2
        assert {s.name for s in parsed.subjects} == {"AI", "DBMS"}

    def test_uses_vision_model_and_base64(self):
        client = FakeGroqClient()
        extract_timetable(b"\x89PNG1234", mime="image/png", client=client)
        assert client.captured["model"] == settings.GROQ_VISION_MODEL
        assert client.captured["reasoning_effort"] == "none"  # no thinking mode
        user_content = client.captured["messages"][1]["content"]
        image_url = user_content[1]["image_url"]["url"]
        assert image_url.startswith("data:image/png;base64,")

    def test_non_image_bytes_pass_through_unchanged(self):
        payload, mime = prepare_image(b"this is not an image", "image/jpeg")
        assert payload == b"this is not an image"
        assert mime == "image/jpeg"

    def test_prepare_image_applies_exif_orientation(self):
        from PIL import Image

        # A portrait image whose camera rotation is stored as EXIF tag 274=6
        # (rotate 90 CW to display). Phone photos arrive like this; without
        # exif_transpose the vision model would see the timetable sideways.
        img = Image.new("RGB", (300, 600), "white")
        exif = Image.Exif()
        exif[274] = 6
        buf = io.BytesIO()
        img.save(buf, format="JPEG", exif=exif.tobytes())
        payload, _ = prepare_image(buf.getvalue(), "image/jpeg")
        with Image.open(io.BytesIO(payload)) as reopened:
            assert reopened.size == (600, 300)  # transposed before downscale

    def test_strips_closed_and_unclosed_think_blocks(self):
        closed = "<think>Let me inspect the table...</think>{\"slots\": []}"
        assert strip_think_blocks(closed) == "{\"slots\": []}"
        # The pathology seen live: an unclosed block that ate the budget.
        assert strip_think_blocks("<think>still thinking about it") == ""
        assert strip_think_blocks("plain json here") == "plain json here"

    def test_parses_think_wrapped_json(self):
        client = FakeGroqClient(text=f"<think>reasoning</think>{VALID_JSON}")
        parsed = extract_timetable(b"fake-image", client=client)
        assert parsed.weekly_slot_count() == 2

    def test_prepare_image_downscales_and_reencodes(self):
        from PIL import Image

        # Real photos are high-entropy, so a solid-white image is a bad
        # proxy: PNG compresses it almost perfectly. Use Gaussian noise —
        # the representative case where downscaling actually shrinks bytes.
        img = Image.effect_noise((2000, 1000), 100).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        payload, mime = prepare_image(buf.getvalue(), "image/png")
        assert mime == "image/jpeg"
        assert len(payload) < len(buf.getvalue())
        with Image.open(io.BytesIO(payload)) as reopened:
            assert reopened.format == "JPEG"
            assert max(reopened.size) <= 2048

    def test_requires_api_key(self, monkeypatch):
        monkeypatch.setattr(settings, "GROQ_API_KEY", None)
        with pytest.raises(ScanError, match="GROQ_API_KEY"):
            extract_timetable(b"fake-image")

    def test_wraps_parse_failures_as_scan_error(self, monkeypatch):
        monkeypatch.setattr(settings, "GROQ_API_KEY", "test-key")
        client = FakeGroqClient(text="definitely not json")
        with pytest.raises(ScanError, match="Couldn't read"):
            extract_timetable(b"fake-image", client=client)

    def test_rejects_empty_image(self):
        with pytest.raises(ScanError, match="Empty image"):
            extract_timetable(b"")

    def test_wraps_api_errors_as_scan_error(self, monkeypatch):
        monkeypatch.setattr(settings, "GROQ_API_KEY", "test-key")
        with pytest.raises(ScanError, match="vision model call failed"):
            extract_timetable(b"fake-image", client=RaisingGroqClient())

    def test_empty_model_response(self, monkeypatch):
        monkeypatch.setattr(settings, "GROQ_API_KEY", "test-key")
        client = FakeGroqClient(text="")
        with pytest.raises(ScanError, match="returned nothing"):
            extract_timetable(b"fake-image", client=client)

    def test_retries_once_when_first_response_is_not_json(self, monkeypatch):
        monkeypatch.setattr(settings, "GROQ_API_KEY", "test-key")
        client = SequencedGroqClient("definitely not json", VALID_JSON, VALID_JSON)
        parsed = extract_timetable(b"fake-image", client=client)
        assert parsed.weekly_slot_count() == 2
        assert len(client.calls) == 3  # extract + corrective retry + verify pass
        # The second call must carry the corrective instruction.
        user_content = client.calls[1]["messages"][1]["content"]
        assert "not valid JSON" in user_content[0]["text"]


class _RaisingCompletions:
    def create(self, **kwargs):
        raise RuntimeError("rate limited")


class RaisingGroqClient:
    def __init__(self):
        self.chat = type("_Chat", (), {"completions": _RaisingCompletions()})()


class _SequencedCompletions:
    """Returns one text per call (for testing the corrective retry)."""

    def __init__(self, texts):
        self._texts = list(texts)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _Response(self._texts.pop(0) if self._texts else "")


class SequencedGroqClient:
    def __init__(self, *texts):
        completions = _SequencedCompletions(list(texts))
        self.chat = type("_Chat", (), {"completions": completions})()
        self.calls = completions.calls


class TestMatchSubjects:
    def test_flags_new_subjects(self, db):
        _seed_existing(db)
        preview = match_subjects(db, parse_timetable_json(VALID_JSON))
        assert preview.new_subjects == ("AI",)
        assert preview.slot_count == 2
        assert preview.existing_slots == 1


class TestApplyTimetable:
    def test_creates_missing_subjects_and_replaces_slots(self, db):
        _seed_existing(db)
        result = apply_timetable(db, parse_timetable_json(VALID_JSON))
        assert result.subjects_created == 1  # AI created, DBMS matched
        assert result.slots_written == 2
        assert db.query(TimetableSlot).count() == 2
        assert {s.subject.code for s in db.query(TimetableSlot).all()} == {"AI401", "DBMS301"}

    def test_preserves_attendance_history(self, db):
        _seed_existing(db)
        apply_timetable(db, parse_timetable_json(VALID_JSON))
        assert db.query(AttendanceLog).count() == 1

    def test_generates_code_when_missing(self, db):
        raw = '{"slots": [{"day": "TUESDAY", "subject": "Operating Systems", "start": "10:00", "end": "11:00"}]}'
        result = apply_timetable(db, parse_timetable_json(raw))
        assert result.subjects_created == 1
        created = db.query(Subject).one()
        assert created.code == "OPERAT"
        assert created.target_attendance_percentage == 75.0

    def test_reuses_existing_subject_by_name(self, db):
        _seed_existing(db)
        raw = '{"slots": [{"day": "FRIDAY", "subject": "DBMS", "start": "10:00", "end": "11:00"}]}'
        result = apply_timetable(db, parse_timetable_json(raw))
        assert result.subjects_created == 0
        assert db.query(Subject).count() == 1
