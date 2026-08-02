from logic.scan import parse_timetable_json
from services.scan_service import ScanPreview
from bot import scan_flow

CHAT = 12345
OTHER_CHAT = 67890


def _parsed():
    return parse_timetable_json(
        '{"slots": [{"day": "MONDAY", "subject": "DBMS", "start": "09:00", "end": "10:00"}]}'
    )


class TestScanFlow:
    def test_begin_arms_photo_capture(self):
        scan_flow.begin(CHAT)
        assert scan_flow.awaiting_photo(CHAT) is True

    def test_photo_received_disarms(self):
        scan_flow.begin(CHAT)
        scan_flow.photo_received(CHAT)
        assert scan_flow.awaiting_photo(CHAT) is False

    def test_store_take_roundtrip(self):
        parsed = _parsed()
        preview = ScanPreview(existing_slots=0, new_subjects=(), slot_count=1)
        scan_flow.store(CHAT, parsed, preview)
        pending = scan_flow.take(CHAT)
        assert pending is not None
        assert pending.parsed is parsed and pending.preview is preview

    def test_take_returns_none_after_expiry(self):
        assert scan_flow.take(CHAT) is None

    def test_take_is_single_use(self):
        scan_flow.store(CHAT, _parsed(), ScanPreview(0, (), 1))
        assert scan_flow.take(CHAT) is not None
        assert scan_flow.take(CHAT) is None

    def test_retry_rearms_and_clears_pending(self):
        scan_flow.begin(CHAT)
        scan_flow.photo_received(CHAT)
        scan_flow.store(CHAT, _parsed(), ScanPreview(0, (), 1))
        scan_flow.retry(CHAT)
        assert scan_flow.awaiting_photo(CHAT) is True
        assert scan_flow.take(CHAT) is None

    def test_cancel_clears_everything(self):
        scan_flow.begin(CHAT)
        scan_flow.store(CHAT, _parsed(), ScanPreview(0, (), 1))
        scan_flow.cancel(CHAT)
        assert scan_flow.awaiting_photo(CHAT) is False
        assert scan_flow.take(CHAT) is None

    def test_flows_are_per_chat(self):
        scan_flow.begin(CHAT)
        assert scan_flow.awaiting_photo(OTHER_CHAT) is False
        scan_flow.photo_received(CHAT)
        scan_flow.cancel(OTHER_CHAT)  # cancelling another chat is a no-op
        assert scan_flow.awaiting_photo(CHAT) is False
