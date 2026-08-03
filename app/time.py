"""Local-time helpers for everything user-facing.

Render (and most containers) run in UTC no matter what region you pick, so
`datetime.now()` / `date.today()` would fire triggers, digests, and prompts
at the wrong wall-clock. All call sites go through `now()` / `today()`.

They return **naive** datetimes (tzinfo stripped) in the configured
`settings.TIMEZONE` — the rest of the codebase is deliberately naive
(`datetime.combine`, comparisons, tests), so this keeps everything
consistent while shifting the wall clock to the user.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import settings

_fallback_tz: ZoneInfo | None = None


def tz() -> ZoneInfo:
    """The configured zone — or a guarded fallback.

    A typo'd TIMEZONE env var must degrade to IST with one warning, not
    raise ZoneInfoNotFoundError on every handler/trigger call (that would
    take the whole app down at runtime instead of failing softly).
    """
    global _fallback_tz
    try:
        return ZoneInfo(settings.TIMEZONE)
    except ZoneInfoNotFoundError:
        if _fallback_tz is None:
            print(
                f"WARNING: unknown TIMEZONE {settings.TIMEZONE!r} — falling back to Asia/Kolkata",
                flush=True,
            )
            _fallback_tz = ZoneInfo("Asia/Kolkata")
        return _fallback_tz


def now() -> datetime:
    """Current time in the configured timezone, as a naive datetime."""
    return datetime.now(tz()).replace(tzinfo=None)


def today() -> date:
    return now().date()
