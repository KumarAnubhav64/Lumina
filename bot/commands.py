"""The command catalog for Telegram's native command menu.

When the user types '/' in the chat, Telegram's own UI shows a tappable
list of the bot's commands with short descriptions — configured once via
`setMyCommands` at startup. This module is the single source of truth:
every *advertised* command lives here, with a short ADHD-friendly
description (Telegram renders these under the input field and in the
command menu).

The menu is deliberately tiny — 11 commands that match the moments of a
day, not the full feature inventory. Everything else still works via
subcommands (e.g. `/today report`, `/goal add DSA 4h`, `/idea tree`) and
is surfaced at the right moment by `/recommend`.

`ALIASES` maps the old flat command names to their umbrella command. The
aliases stay registered as handlers (muscle memory, no dead links) but are
NOT advertised here — the drift-guard test (tests/test_commands.py) keeps
this honest: every registered handler is either in the menu or a
documented alias.

`register_bot_commands` is wired as the Application's `post_init` hook in
bot/main.py, so it runs for both the polling (`python -m bot.main`) and
webhook (Render) startup paths.
"""

from __future__ import annotations

from telegram import BotCommand

# Order = the order Telegram shows them in the "/" menu — most useful first.
COMMANDS: tuple[BotCommand, ...] = (
    BotCommand("start", "Welcome — the whole surface in one place"),
    BotCommand("today", "Your day: classes, gaps, plan, risk (report/week/export)"),
    BotCommand("recommend", "Best command for right now"),
    BotCommand("goal", "Daily goals — list, add, remove"),
    BotCommand("timetable", "Timetable — view, scan a photo, edit slots"),
    BotCommand("academic", "Exams · calendar · syllabus in one place"),
    BotCommand("idea", "Brain — save, view, tree, docs, vault"),
    BotCommand("inspire", "Ideas into 5-minute next steps"),
    BotCommand("ask", "Q&A from your facts (/ask why <subject>)"),
    BotCommand("silent", "Pause or resume nudges"),
    BotCommand("cancel", "Abort a pending flow"),
)

# Hidden aliases — old flat names that still work (registered in bot/main.py)
# but are not advertised, so the surface stays small. Maps old → umbrella.
# "setup" is the exception: not an old name but a deliberately hidden helper
# — it (re)enters the start umbrella's onboarding wizard, and is kept out of
# the menu because the 11-command surface is full by design.
ALIASES: dict[str, str] = {
    "status": "today",
    "report": "today",
    "digest": "today",
    "export": "today",
    "activities": "goal",
    "add": "goal",
    "remove": "goal",
    "scan": "timetable",
    "edit": "timetable",
    "exam": "academic",
    "calendar": "academic",
    "syllabus": "academic",
    "ideas": "idea",
    "docs": "idea",
    "vault": "idea",
    "why": "ask",
    "setup": "start",
}

# Telegram's limits (Bot API): name 1-32 chars (a-z0-9_); description 1-256.
_COMMAND_MAX_LENGTH = 32
_DESCRIPTION_MAX_LENGTH = 256


async def register_bot_commands(application) -> None:
    """Push the catalog to Telegram at startup (the post_init hook).

    A transient Telegram/API failure must not kill bot startup — like the
    webhook registration, it logs and continues (the menu is a convenience,
    the handlers work regardless).
    """
    try:
        await application.bot.set_my_commands(list(COMMANDS))
        print(
            f"Registered {len(COMMANDS)} commands for Telegram's / menu",
            flush=True,
        )
    except Exception as exc:  # network / API hiccup
        print(f"WARNING: could not register command menu ({exc})", flush=True)
