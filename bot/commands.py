"""The command catalog for Telegram's native command menu.

When the user types '/' in the chat, Telegram's own UI shows a tappable
list of the bot's commands with short descriptions — configured once via
`setMyCommands` at startup. This module is the single source of truth:
every registered command lives here, with a short ADHD-friendly
description (Telegram renders these under the input field and in the
command menu).

`register_bot_commands` is wired as the Application's `post_init` hook in
bot/main.py, so it runs for both the polling (`python -m bot.main`) and
webhook (Render) startup paths.
"""

from __future__ import annotations

from telegram import BotCommand

# Order = the order Telegram shows them in the "/" menu — most useful first.
COMMANDS: tuple[BotCommand, ...] = (
    BotCommand("start", "Welcome — all commands"),
    BotCommand("status", "Today: classes, gaps, exams, now"),
    BotCommand("recommend", "Best command for right now"),
    BotCommand("report", "Attendance risk report"),
    BotCommand("scan", "Import timetable from a photo"),
    BotCommand("add", "Add a daily goal (e.g. /add DSA 4h)"),
    BotCommand("activities", "Today's activity plan"),
    BotCommand("remove", "Delete a daily goal"),
    BotCommand("ideas", "Folder tree of your brain"),
    BotCommand("idea", "Save / view / edit / file ideas"),
    BotCommand("inspire", "Ideas into 5-minute next steps"),
    BotCommand("docs", "Ideas as a markdown plan"),
    BotCommand("vault", "Ideas as an Obsidian vault ZIP"),
    BotCommand("exam", "Exam countdowns"),
    BotCommand("calendar", "Academic calendar"),
    BotCommand("syllabus", "Syllabus coverage"),
    BotCommand("edit", "Fix a timetable slot"),
    BotCommand("ask", "Read-only Q&A from your facts"),
    BotCommand("why", "Why attend a subject?"),
    BotCommand("silent", "Pause or resume nudges"),
    BotCommand("export", "Attendance as CSV"),
    BotCommand("digest", "Weekly digest"),
    BotCommand("cancel", "Abort a pending flow"),
)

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
