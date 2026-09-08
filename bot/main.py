"""Lumina Telegram bot entry point.

Run: uv run python -m bot.main

The job queue checks triggers every 15 minutes (attendance prompts for
just-ended classes, gap nudges, morning risk alert) and drains the durable
retry queue every 20 seconds. Nudge discipline lives in bot/triggers.py.

The 15-minute cadence is a Neon scale-to-zero tradeoff: the Postgres
compute suspends after 5 minutes of inactivity, so a tighter loop would
keep it awake 24/7 (see TRIGGER_INTERVAL_SECONDS and the night gate
below). The trigger windows in bot/triggers.py are sized so a tick always
lands inside them.
"""

from __future__ import annotations

import time
from datetime import time as dtime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.config import settings
from app.db import SessionLocal
from app.time import now as local_now
from bot import commands as bot_commands
from bot import handlers, messages
from bot.send import run_completion, send_guarded
from bot.triggers import (
    due_attendance_prompts,
    due_gap_plan_asks,
    due_gap_plan_reminders,
    due_risk_alert,
    due_weekly_digest,
)
from services.digest_service import build_weekly_digest
from logic.attendance import RiskTier
from services.attendance_service import risk_report
from services.redis_backend import get_redis
from services.retry_queue import drain_due

# 15 min between trigger checks — long enough that the Neon compute gets ≥ 5
# min of inactivity (its scale-to-zero timeout) between ticks and suspends,
# short enough that nudges stay reasonably timely. The trigger windows in
# bot/triggers.py are all wider than this interval so no tick is ever missed.
TRIGGER_INTERVAL_SECONDS = 900

# Night gate: between these local times no trigger can possibly be due — no
# class ends then, the risk-alert (08:00-09:00) and digest (19:00-19:20)
# windows are closed, and the 21:00 nudge cutoff has passed. Skip the DB so
# the Neon compute stays suspended instead of being woken every tick.
TRIGGER_DB_SKIP_START = dtime(0, 30)
TRIGGER_DB_SKIP_END = dtime(5, 30)

# /healthz truth-telling (docs/redis-retry-plan.md §7.3): when did the
# 15-min trigger loop and the retry drainer last actually run?
last_trigger_tick = 0.0


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log Telegram/API errors so an unattended bot keeps running."""
    chat_id = None
    update_id = None
    if update is not None:
        update_id = getattr(update, "update_id", None)
        chat = getattr(update, "effective_chat", None)
        chat_id = getattr(chat, "id", None)
    print(
        f"ERROR chat={chat_id} update_id={update_id}: {context.error}",
        flush=True,
    )


async def _markup_from_dict(data: dict | None) -> InlineKeyboardMarkup | None:
    """Rebuild a keyboard from the JSON-safe dict stored in an envelope."""
    if not data:
        return None
    rows = [
        [InlineKeyboardButton(**btn) for btn in row]
        for row in data.get("inline_keyboard", [])
    ]
    return InlineKeyboardMarkup(rows) if rows else None


async def check_triggers(context: ContextTypes.DEFAULT_TYPE) -> None:
    global last_trigger_tick
    # Local (user-timezone) wall clock — the trigger windows (08:00 risk
    # alert, 19:00 Sunday digest) are defined in the user's time, not UTC.
    now = local_now()
    last_trigger_tick = time.time()
    # Night gate (Neon scale-to-zero): no trigger can be due, so don't open
    # a DB session at all. last_trigger_tick is set above so /healthz still
    # reports the loop is alive.
    if TRIGGER_DB_SKIP_START <= now.time() <= TRIGGER_DB_SKIP_END:
        return
    with SessionLocal() as db:
        prompts = due_attendance_prompts(db, now)
        asks = due_gap_plan_asks(db, now)
        reminders = due_gap_plan_reminders(db, now)
        alerts = due_risk_alert(db, now)
        digests = due_weekly_digest(db, now)

        for chat_id in settings.ALLOWED_CHAT_IDS:
            for prompt in prompts:
                await send_guarded(
                    context,
                    chat_id,
                    text=messages.attendance_prompt_text(
                        prompt.subject_name, prompt.start, prompt.end
                    ),
                    reply_markup=messages.attendance_prompt_markup(
                        prompt.subject_code, prompt.day
                    ),
                    completion={
                        "type": "attendance_prompt",
                        "subject_code": prompt.subject_code,
                        "subject_name": prompt.subject_name,
                        "start": prompt.start.strftime("%H:%M"),
                        "end": prompt.end.strftime("%H:%M"),
                        "day": prompt.day.isoformat(),
                    },
                )

            for ask in asks:
                # Slice M: ask the user for THEIR plan for this gap, then
                # arm the flow so their next text message is captured. The
                # completion runs gap_plan_flow.begin + the dedupe mark only
                # after the ask is actually delivered.
                await send_guarded(
                    context,
                    chat_id,
                    text=messages.gap_plan_ask_text(
                        ask.duration_minutes, ask.end, ask.following_subject, ask.hint
                    ),
                    reply_markup=messages.gap_plan_ask_markup(ask.day, ask.start),
                    completion={
                        "type": "gap_plan_ask",
                        "chat_id": chat_id,
                        "day": ask.day.isoformat(),
                        "start": ask.start.strftime("%H:%M"),
                        "end": ask.end.strftime("%H:%M"),
                        "duration_minutes": ask.duration_minutes,
                        "following_subject": ask.following_subject,
                        "hint": ask.hint,
                    },
                )

            for reminder in reminders:
                # Quote the user's own plan back when their gap is nearly over.
                await send_guarded(
                    context,
                    chat_id,
                    text=messages.gap_plan_remind_text(
                        reminder.plan_text,
                        reminder.remaining_minutes,
                        reminder.following_subject,
                        reminder.end,
                    ),
                    reply_markup=messages.gap_plan_remind_markup(
                        reminder.day, reminder.start
                    ),
                    completion={
                        "type": "gap_plan_reminder",
                        "chat_id": chat_id,
                        "day": reminder.day.isoformat(),
                        "start": reminder.start.strftime("%H:%M"),
                        "end": reminder.end.strftime("%H:%M"),
                        "remaining_minutes": reminder.remaining_minutes,
                        "following_subject": reminder.following_subject,
                        "plan_text": reminder.plan_text,
                    },
                )

            for alert in alerts:
                at_risk = [
                    s
                    for s in risk_report(db)
                    if s.snapshot.tier in (RiskTier.WARNING, RiskTier.CRITICAL)
                ]
                await send_guarded(
                    context,
                    chat_id,
                    text=messages.risk_alert_text(at_risk),
                    completion={"type": "risk_alert", "day": alert.day.isoformat()},
                )

            for digest in digests:
                digest_text = messages.weekly_digest_text(build_weekly_digest(db, digest.day))
                await send_guarded(
                    context,
                    chat_id,
                    text=digest_text,
                    completion={"type": "weekly_digest", "day": digest.day.isoformat()},
                )


async def drain_retry_queue(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Re-send due retry envelopes (20-s job, boot sweep, webhook backup)."""
    bot = context.bot

    async def send(
        chat_id: int,
        text: str,
        *,
        parse_mode: str | None = None,
        reply_markup: dict | None = None,
    ) -> None:
        markup = await _markup_from_dict(reply_markup)
        await bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode=parse_mode,
            reply_markup=markup,
        )

    try:
        await drain_due(get_redis(), send=send, complete=run_completion)
    except Exception as exc:
        print(f"WARNING: retry drain failed: {exc}", flush=True)


def build_app() -> Application:
    application = (
        Application.builder()
        .token(settings.TELEGRAM_BOT_TOKEN)
        # Runs during initialize() for both polling and webhook startup —
        # pushes the command catalog so Telegram shows it when the user types '/'
        .post_init(bot_commands.register_bot_commands)
        .build()
    )
    # The 11-command surface — the menu in bot/commands.py advertises these.
    application.add_handler(CommandHandler("start", handlers.start))
    application.add_handler(CommandHandler("today", handlers.today))
    application.add_handler(CommandHandler("recommend", handlers.recommend))
    application.add_handler(CommandHandler("goal", handlers.goal))
    application.add_handler(CommandHandler("timetable", handlers.timetable))
    application.add_handler(CommandHandler("academic", handlers.academic))
    application.add_handler(CommandHandler("idea", handlers.idea))
    application.add_handler(CommandHandler("inspire", handlers.inspire))
    application.add_handler(CommandHandler("ask", handlers.ask))
    application.add_handler(CommandHandler("silent", handlers.silent))
    application.add_handler(CommandHandler("cancel", handlers.cancel))
    # Hidden aliases — the old flat names still work (muscle memory, no dead
    # links) but are not advertised; bot/commands.py.ALIASES documents them.
    application.add_handler(CommandHandler("report", handlers.report))
    application.add_handler(CommandHandler("status", handlers.status))
    application.add_handler(CommandHandler("digest", handlers.digest))
    application.add_handler(CommandHandler("export", handlers.export))
    application.add_handler(CommandHandler("activities", handlers.activities))
    application.add_handler(CommandHandler("add", handlers.add_activity))
    application.add_handler(CommandHandler("remove", handlers.remove_activity))
    application.add_handler(CommandHandler("scan", handlers.scan))
    application.add_handler(CommandHandler("edit", handlers.edit))
    application.add_handler(CommandHandler("exam", handlers.exam))
    application.add_handler(CommandHandler("calendar", handlers.calendar))
    application.add_handler(CommandHandler("syllabus", handlers.syllabus))
    application.add_handler(CommandHandler("ideas", handlers.ideas))
    application.add_handler(CommandHandler("docs", handlers.docs))
    application.add_handler(CommandHandler("vault", handlers.vault))
    application.add_handler(CommandHandler("why", handlers.why))
    application.add_handler(CommandHandler("setup", handlers.setup))
    # Unhandled text is only ever consumed by an armed idea edit (✏️ button);
    # saving ideas is command-gated (/idea <text>, /idea photo) — never
    # automatic. Commands are excluded — PTB routes them to their handlers.
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handlers.handle_text))
    application.add_handler(MessageHandler(filters.PHOTO, handlers.handle_photo))
    application.add_handler(MessageHandler(filters.Document.PDF, handlers.handle_document))
    application.add_handler(CallbackQueryHandler(handlers.handle_callback))
    application.add_error_handler(error_handler)

    if settings.ALLOWED_CHAT_IDS:
        application.job_queue.run_repeating(
            check_triggers, interval=TRIGGER_INTERVAL_SECONDS, first=10
        )
        application.job_queue.run_repeating(
            drain_retry_queue, interval=settings.RETRY_POLL_SECONDS, first=5
        )
    else:
        print("WARNING: ALLOWED_CHAT_IDS is not set — proactive triggers are disabled.")
    return application


async def start_webhook(application: Application) -> None:
    """Bring the bot up and point Telegram's webhook at the public URL.

    Used by the FastAPI lifespan in deployed mode. Telegram pushes updates
    to the FastAPI /webhook route — inbound traffic that also keeps the
    free Render instance awake (polling is outbound and does not).
    Polling (`python -m bot.main`) remains for local development.
    """
    await application.initialize()
    await application.start()
    await application.bot.set_webhook(
        url=settings.PUBLIC_WEBHOOK_URL,
        secret_token=settings.WEBHOOK_SECRET,
    )
    # Boot-time recovery (§7.1): sweep the retry queue immediately so a
    # nudge queued while the instance slept fires within seconds of waking,
    # not on the next 20-s tick.
    try:
        await drain_retry_queue(application)
    except Exception as exc:
        print(f"WARNING: boot retry sweep failed: {exc}", flush=True)


async def stop_webhook(application: Application) -> None:
    """Tear the bot down on app shutdown."""
    await application.stop()
    await application.shutdown()


def main() -> None:
    if not settings.TELEGRAM_BOT_TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN not set in .env")
    build_app().run_polling()


if __name__ == "__main__":
    main()
