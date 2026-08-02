from bot.handlers import _parse_duration


class TestParseDuration:
    def test_hours(self):
        assert _parse_duration("4h") == 240
        assert _parse_duration("1hr") == 60
        assert _parse_duration("2hrs") == 120

    def test_minutes(self):
        assert _parse_duration("30min") == 30
        assert _parse_duration("30m") == 30
        assert _parse_duration("90") == 90

    def test_case_insensitive(self):
        assert _parse_duration("4H") == 240
        assert _parse_duration("30MIN") == 30

    def test_garbage(self):
        assert _parse_duration("4.5h") is None
        assert _parse_duration("abc") is None
        assert _parse_duration("") is None
        assert _parse_duration("-30") is None
