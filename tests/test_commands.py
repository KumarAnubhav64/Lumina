"""Command-menu catalog tests (bot/commands.py — Telegram's native / menu)."""

import asyncio
import re
from pathlib import Path

from bot.commands import (
    ALIASES,
    COMMANDS,
    _COMMAND_MAX_LENGTH,
    _DESCRIPTION_MAX_LENGTH,
    register_bot_commands,
)


class TestCatalog:
    def test_all_names_are_valid_bot_command_names(self):
        # Telegram: 1-32 chars, a-z, 0-9 and underscores only.
        for command in COMMANDS:
            assert re.fullmatch(r"[a-z0-9_]{1,32}", command.command), command.command
            assert len(command.command) <= _COMMAND_MAX_LENGTH

    def test_all_descriptions_short_and_nonempty(self):
        for command in COMMANDS:
            assert command.description
            assert len(command.description) <= _DESCRIPTION_MAX_LENGTH

    def test_names_are_unique(self):
        names = [c.command for c in COMMANDS]
        assert len(names) == len(set(names))

    def test_surface_stays_tiny(self):
        # The whole point of the consolidation: the advertised surface must
        # stay small enough to actually remember (ADHD-first design).
        assert len(COMMANDS) <= 11

    def test_covers_every_registered_handler(self):
        """Every CommandHandler in bot/main.py is either advertised in the
        menu or a documented hidden alias — and nothing else. A new command
        without a menu entry (or a stale one) fails.
        """
        # Resolve from this file so the test works regardless of CWD.
        main_py = Path(__file__).resolve().parent.parent / "bot" / "main.py"
        source = main_py.read_text()
        registered = set(re.findall(r'CommandHandler\("([a-z0-9_]+)"', source))
        catalogued = {c.command for c in COMMANDS}
        aliases = set(ALIASES)
        assert catalogued <= registered  # every menu command has a handler
        assert registered - catalogued == aliases  # and only documented aliases
        assert set(ALIASES.values()) <= catalogued  # aliases point at menu cmds

    def test_aliases_are_unique_and_not_advertised(self):
        assert len(ALIASES) == len(set(ALIASES))
        catalogued = {c.command for c in COMMANDS}
        assert not (set(ALIASES) & catalogued)  # no alias collides with the menu

    def test_most_useful_commands_first(self):
        # The menu order matters — the first entries are the ones the user
        # sees when they type '/'.
        names = [c.command for c in COMMANDS]
        assert names[:3] == ["start", "today", "recommend"]
        assert "cancel" == names[-1]  # the safety valve stays at the bottom


class TestRegister:
    async def _register(self, bot=None):
        class _App:
            def __init__(self, bot):
                self.bot = bot

        app = _App(bot or _FakeBot())
        await register_bot_commands(app)
        return app.bot

    def test_pushes_catalog(self):
        sent = asyncio.run(self._register())
        assert sent.commands == list(COMMANDS)

    def test_survives_telegram_failure(self):
        class _BrokenBot:
            async def set_my_commands(self, commands):
                raise RuntimeError("network down")

        # Must not raise — the menu is a convenience, the handlers still work.
        asyncio.run(self._register(bot=_BrokenBot()))


class _FakeBot:
    def __init__(self):
        self.commands = None

    async def set_my_commands(self, commands):
        self.commands = commands
