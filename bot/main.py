"""Lumina Telegram bot entry point.

Run: uv run python -m bot.main

The job queue checks triggers every 5 minutes (attendance prompts for just-
ended classes, gap nudges, morning risk alert). Nudge discipline lives in
bot/triggers.py.
"""

from __future__ import annotations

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
from bot import gap_plan_flow, handlers, messages
from bot.triggers import (
    due_attendance_prompts,
    due_gap_plan_asks,
    due_gap_plan_reminders,
    due_risk_alert,
    due_weekly_digest,
    mark_alert_sent,
    mark_digest_sent,
    mark_plan_ask_sent,
    mark_plan_reminded,
    mark_prompt_sent,
)
from services.digest_service import build_weekly_digest
from logic.attendance import RiskTier
from services.attendance_service import risk_report

TRIGGER_INTERVAL_SECONDS = 300


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log Telegram/API errors so an unattended bot keeps running."""
    print(f"ERROR in update {update}: {context.error}", flush=True)


async def check_triggers(context: ContextTypes.DEFAULT_TYPE) -> None:
    # Local (user-timezone) wall clock — the trigger windows (08:00 risk
    # alert, 19:00 Sunday digest) are defined in the user's time, not UTC.
    now = local_now()
    with SessionLocal() as db:
        prompts = due_attendance_prompts(db, now)
        asks = due_gap_plan_asks(db, now)
        reminders = due_gap_plan_reminders(db, now)
        alerts = due_risk_alert(db, now)
        digests = due_weekly_digest(db, now)

        for chat_id in settings.ALLOWED_CHAT_IDS:
            for prompt in prompts:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=messages.attendance_prompt_text(
                        prompt.subject_name, prompt.start, prompt.end
                    ),
                    reply_markup=messages.attendance_prompt_markup(
                        prompt.subject_code, prompt.day
                    ),
                )
                mark_prompt_sent(db, prompt)

            for ask in asks:
                # Slice M: ask the user for THEIR plan for this gap, then
                # arm the flow so their next text message is captured.
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=messages.gap_plan_ask_text(
                        ask.duration_minutes, ask.end, ask.following_subject, ask.hint
                    ),
                    reply_markup=messages.gap_plan_ask_markup(ask.day, ask.start),
                )
                gap_plan_flow.begin(chat_id, ask.day, ask.start, ask.end)
                mark_plan_ask_sent(db, ask)

            for reminder in reminders:
                # Quote the user's own plan back when their gap is nearly over.
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=messages.gap_plan_remind_text(
                        reminder.plan_text,
                        reminder.remaining_minutes,
                        reminder.following_subject,
                        reminder.end,
                    ),
                    reply_markup=messages.gap_plan_remind_markup(
                        reminder.day, reminder.start
                    ),
                )
                mark_plan_reminded(db, reminder)

            for alert in alerts:
                at_risk = [
                    s
                    for s in risk_report(db)
                    if s.snapshot.tier in (RiskTier.WARNING, RiskTier.CRITICAL)
                ]
                await context.bot.send_message(
                    chat_id=chat_id, text=messages.risk_alert_text(at_risk)
                )
                mark_alert_sent(db, alert)

            for digest in digests:
                digest_text = messages.weekly_digest_text(build_weekly_digest(db, digest.day))
                await context.bot.send_message(chat_id=chat_id, text=digest_text)
                mark_digest_sent(db, digest)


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
    # Unhandled text is only ever consumed by an armed idea edit (✏️ button);
    # saving ideas is command-gated (/idea <text>, /idea photo) — never
    # automatic. Commands are excluded — PTB routes them to their handlers.
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handlers.handle_text))
    application.add_handler(MessageHandler(filters.PHOTO, handlers.handle_photo))
    application.add_handler(CallbackQueryHandler(handlers.handle_callback))
    application.add_error_handler(error_handler)

    if settings.ALLOWED_CHAT_IDS:
        application.job_queue.run_repeating(
            check_triggers, interval=TRIGGER_INTERVAL_SECONDS, first=10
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
