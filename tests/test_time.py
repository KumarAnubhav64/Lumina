from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app import time as lumina_time


class TestLocalTime:
    def test_now_is_naive_local_ist(self, monkeypatch):
        monkeypatch.setattr(lumina_time.settings, "TIMEZONE", "Asia/Kolkata")
        local = lumina_time.now()
        assert local.tzinfo is None  # naive — matches the rest of the codebase
        expected = datetime.now(ZoneInfo("Asia/Kolkata")).replace(tzinfo=None)
        assert abs((local - expected).total_seconds()) < 60

    def test_now_obeys_configured_zone(self, monkeypatch):
        # UTC is 5:30 behind IST — the wall clock must actually shift.
        monkeypatch.setattr(lumina_time.settings, "TIMEZONE", "UTC")
        ist = datetime.now(ZoneInfo("Asia/Kolkata")).replace(tzinfo=None)
        local = lumina_time.now()
        assert local.tzinfo is None
        utc = datetime.now(timezone.utc).replace(tzinfo=None)
        assert abs((local - utc).total_seconds()) < 60
        # IST and UTC differ by 5:30 — assert the helper isn't just UTC.
        # (A helper that ignores the zone yields diff = 0 here and fails.)
        assert abs((local - ist).total_seconds()) > 5 * 3600

    def test_unknown_zone_falls_back_to_kolkata(self, monkeypatch, capsys):
        monkeypatch.setattr(lumina_time.settings, "TIMEZONE", "Not/AZone")
        local = lumina_time.now()
        expected = datetime.now(ZoneInfo("Asia/Kolkata")).replace(tzinfo=None)
        assert abs((local - expected).total_seconds()) < 60  # degraded, not crashed
        assert "WARNING" in capsys.readouterr().out

    def test_today_matches_now(self, monkeypatch):
        monkeypatch.setattr(lumina_time.settings, "TIMEZONE", "Asia/Kolkata")
        assert lumina_time.today() == lumina_time.now().date()

    def test_timezone_default_is_kolkata(self):
        # Single-user MVP: the default wall clock is the user's (IST).
        assert lumina_time.settings.TIMEZONE == "Asia/Kolkata"
