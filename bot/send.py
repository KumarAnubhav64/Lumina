"""Guarded sends for the trigger loop (Slice O).

`send_guarded` is the drop-in for `context.bot.send_message(...)`: on a
transient `TelegramError` it enqueues a durable retry envelope instead of
silently losing the nudge. The dedupe contract stays exactly as strong as
before — `completion` (the `mark_*_sent` call) runs only on *confirmed*
success, never on enqueue, and the drainer runs the same completion after
a successful re-send. So: no double-nudges, no lost marks.

`run_completion` dispatches by `completion["type"]`, reconstructing the
trigger dataclasses from plain JSON-safe fields (they travel through
Redis). Unknown types log + no-op (forward compatibility).
"""

from __future__ import annotations

from datetime import date, time

from telegram.error import TelegramError

from app.db import SessionLocal
from bot.triggers import (
    AttendancePrompt,
    GapPlanAsk,
    GapPlanReminder,
    RiskAlert,
    WeeklyDigestTrigger,
    mark_alert_sent,
    mark_digest_sent,
    mark_plan_ask_sent,
    mark_plan_reminded,
    mark_prompt_sent,
)
from services.retry_queue import enqueue, is_retryable


def _parse_time(value: str) -> time:
    return time.fromisoformat(value)


def _parse_date(value: str) -> date:
    return date.fromisoformat(value)


def _log_dropped(chat_id: int, exc: Exception, reason: str) -> None:
    print(f"retry dropped chat={chat_id} reason={reason}: {exc}", flush=True)


async def run_completion(completion: dict | None, db_factory=SessionLocal) -> None:
    """Apply the post-send dedupe for a message that was actually delivered."""
    if not completion:
        return
    typ = completion.get("type")
    with db_factory() as db:
        if typ == "attendance_prompt":
            mark_prompt_sent(
                db,
                AttendancePrompt(
                    subject_code=completion["subject_code"],
                    subject_name=completion["subject_name"],
                    start=_parse_time(completion["start"]),
                    end=_parse_time(completion["end"]),
                    day=_parse_date(completion["day"]),
                ),
            )
        elif typ == "gap_plan_ask":
            day = _parse_date(completion["day"])
            start = _parse_time(completion["start"])
            end = _parse_time(completion["end"])
            from bot.gap_plan_flow import begin as begin_gap_plan_flow

            begin_gap_plan_flow(completion["chat_id"], day, start, end)
            mark_plan_ask_sent(
                db,
                GapPlanAsk(
                    day=day,
                    start=start,
                    end=end,
                    duration_minutes=completion.get("duration_minutes", 0),
                    following_subject=completion.get("following_subject"),
                    hint=completion.get("hint"),
                ),
            )
        elif typ == "gap_plan_reminder":
            mark_plan_reminded(
                db,
                GapPlanReminder(
                    day=_parse_date(completion["day"]),
                    start=_parse_time(completion["start"]),
                    end=_parse_time(completion["end"]),
                    remaining_minutes=completion.get("remaining_minutes", 0),
                    following_subject=completion.get("following_subject"),
                    plan_text=completion.get("plan_text", ""),
                ),
            )
        elif typ == "risk_alert":
            mark_alert_sent(db, RiskAlert(day=_parse_date(completion["day"])))
        elif typ == "weekly_digest":
            mark_digest_sent(db, WeeklyDigestTrigger(day=_parse_date(completion["day"])))
        else:
            print(f"WARNING: unknown completion type {typ!r}", flush=True)


async def send_guarded(
    context,
    chat_id: int,
    *,
    text: str,
    reply_markup=None,
    parse_mode: str | None = None,
    completion: dict | None = None,
) -> str:
    """Send, retry-durable. Returns "sent" | "queued" | "dropped".

    - confirmed success → run `completion`, return "sent"
    - transient TelegramError → enqueue for the drainer, return "queued"
    - permanent (Forbidden/BadRequest) → log + drop, return "dropped"
    """
    try:
        await context.bot.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
        )
    except TelegramError as exc:
        if not is_retryable(exc):
            _log_dropped(chat_id, exc, type(exc).__name__)
            return "dropped"
        markup_dict = reply_markup.to_dict() if reply_markup is not None else None
        ok = await enqueue(
            chat_id=chat_id,
            text=text,
            parse_mode=parse_mode,
            reply_markup=markup_dict,
            completion=completion,
        )
        return "queued" if ok else "dropped"

    await run_completion(completion)
    return "sent"
