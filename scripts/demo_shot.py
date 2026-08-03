"""Generate assets/demo.png — a Telegram-style demo shot for the README hero.

Reads the configured database READ-ONLY, renders the *actual* bot messages
via bot/messages.py (so the copy is byte-identical to production), lays
them out as a dark Telegram chat in assets/demo.html, and screenshots it
with headless Chrome.

Usage:
    uv run python scripts/demo_shot.py

Requires: DATABASE_URL (+ data) in .env, and Chrome. Override the binary
with CHROME_BIN (default: google-chrome-stable). Output: assets/demo.png.
"""

from __future__ import annotations

import html
import os
import subprocess
import sys
from datetime import date, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"


def esc(s: str) -> str:
    return html.escape(s, quote=False)


def collect_messages() -> list[tuple[str, str, str | None]]:
    """Return [(sender, text, buttons_or_None)] using real DB data.

    sender is 'bot' or 'user'. button rows are rendered from a list of
    (label, style) pairs where style is one of 'ok'/'neutral'/'warn'.
    """
    from app.db import SessionLocal
    from app.time import today as local_today
    from bot import messages
    from logic.attendance import RiskTier
    from logic.gaps import find_gaps, Gap
    from logic.scan import ParsedSlot, ParsedSubject, ParsedTimetable
    from services.activity_service import plan_for_day
    from services.attendance_service import risk_report
    from services.scan_service import match_subjects
    from services.timetable_edit_service import list_slots
    from services.timetable_service import entries_for_date

    msgs: list[tuple[str, str, str | None]] = []

    with SessionLocal() as db:
        today = local_today()
        entries = entries_for_date(db, today)
        slots = list_slots(db)

        # --- 1. the one-tap attendance prompt (the hero flow) -----------------
        if entries:
            first = entries[0]
            prompt = messages.attendance_prompt_text(first.subject, first.start, first.end)
            msgs.append(("bot", prompt, "✅ Present|❌ Absent|↪ Cancelled"))
            msgs.append(("bot", "Logged: DBMS on 2026-08-03 → Present. ✅", None))

        # --- 2. the recovery-cliff risk alert ---------------------------------
        at_risk = [
            r
            for r in risk_report(db)
            if r.snapshot.tier in (RiskTier.WARNING, RiskTier.CRITICAL)
        ]
        if at_risk:
            msgs.append(("bot", messages.risk_alert_text(at_risk), None))

        # --- 3. the gap nudge with the scheduled activity ---------------------
        gaps = find_gaps(entries)
        plan = plan_for_day(db, today)
        suggestion = plan.sessions[0].activity if plan.sessions else "DSA"
        big = next((g for g in gaps if g.duration_minutes >= 30), gaps[0] if gaps else None)
        if big is not None:
            following = next(
                (e.subject for e in entries if e.start == big.end), None
            )
            nudge = messages.gap_nudge_text(Gap(big.start, big.end, big.duration_minutes), following, suggestion)
            msgs.append(("bot", nudge, "▶ Start now|Skip"))

        # --- 4. the /scan preview --------------------------------------------
        parsed_slots = tuple(
            ParsedSlot(
                day=s.day_of_week.value.lower(),
                subject=s.subject.name,
                code=s.subject.code,
                start=s.start_time,
                end=s.end_time,
                room=s.room_number,
                is_lab=s.is_lab,
            )
            for s in slots
        )
        if parsed_slots:
            names = sorted({p.subject for p in parsed_slots})
            parsed = ParsedTimetable(
                subjects=tuple(ParsedSubject(code=None, name=n) for n in names),
                slots=parsed_slots,
            )
            preview = match_subjects(db, parsed)
            msgs.append(("user", "📷 (timetable photo)", None))
            msgs.append(("bot", messages.scan_preview_text(parsed, preview), "✅ Apply|↩ Retry|❌ Cancel"))

    return msgs


def render_html(msgs: list[tuple[str, str, str | None]]) -> str:
    bubbles = []
    for i, (sender, text, buttons) in enumerate(msgs):
        cls = "user" if sender == "user" else "bot"
        body = f'<div class="bubble {cls}">{esc(text)}</div>'
        if sender == "user" and text.startswith("📷"):
            body = '<div class="bubble user photo"><div class="photo">🖼</div></div>'
        row_html = ""
        if buttons:
            row_html = '<div class="keys">'
            for idx, label in enumerate(buttons.split("|")):
                style = ["ok", "neutral", "warn"][idx] if idx < 3 else "neutral"
                row_html += f'<span class="key {style}">{esc(label)}</span>'
            row_html += "</div>"
        bubbles.append(
            f'<div class="row" id="m{i}">{body}{row_html}'
            f'<div class="time">{(9 + i * 2) % 24:02d}:{(i * 11) % 60:02d}</div></div>'
        )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Lumina demo</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{ background: #0e1621; font: 15px/1.45 -apple-system, 'Segoe UI', Roboto, sans-serif; color: #f5f5f5; }}
  .chat {{ max-width: 720px; margin: 0 auto; padding: 16px 18px 24px; }}
  .head {{ display: flex; align-items: center; gap: 10px; padding: 10px 0 14px; border-bottom: 1px solid #17212b; }}
  .avatar {{ width: 44px; height: 44px; border-radius: 50%;
    background: linear-gradient(135deg, #2aabee, #6f4ff2);
    display: flex; align-items: center; justify-content: center;
    font-weight: 800; font-size: 20px; color: #fff; }}
  .head b {{ font-size: 16px; }} .head span {{ color: #708499; font-size: 13px; }}
  .row {{ display: flex; flex-direction: column; align-items: flex-start; margin-top: 12px; }}
  .bubble {{ max-width: 86%; padding: 9px 12px; border-radius: 12px; white-space: pre-wrap; word-break: break-word; }}
  .bubble.bot {{ background: #182533; border-top-left-radius: 4px; }}
  .bubble.user {{ background: #2b5278; border-top-right-radius: 4px; align-self: flex-end; }}
  .bubble.photo {{ align-self: flex-end; padding: 6px; }}
  .photo {{ width: 190px; height: 130px; border-radius: 8px; background: #223e5a;
    display: flex; align-items: center; justify-content: center; font-size: 40px; }}
  .keys {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }}
  .key {{ padding: 8px 16px; border-radius: 8px; font-size: 14px; border: 1px solid #4f9cf9; color: #6ab2ff; cursor: default; }}
  .key.ok {{ background: #2b5278; color: #eaf3ff; border-color: #3a6ea5; }}
  .key.warn {{ border-color: #c96f4e; color: #ff9d7a; }}
  .time {{ align-self: flex-end; font-size: 11px; color: #5d6f83; margin: 2px 6px 0 0; }}
</style></head>
<body><div class="chat">
  <div class="head"><div class="avatar">L</div>
    <div><b>Lumina</b><br><span>bot · attends your timetable so you don't have to</span></div>
  </div>
  {''.join(bubbles)}
</div></body></html>"""


def main() -> int:
    ASSETS.mkdir(exist_ok=True)
    try:
        msgs = collect_messages()
    except Exception as exc:  # noqa: BLE001 — give a clear CLI error
        print(f"demo_shot: could not read the database ({exc}).", file=sys.stderr)
        print("  Is DATABASE_URL set in .env and is there data?", file=sys.stderr)
        return 1
    if not msgs:
        print("demo_shot: no timetable/attendance data found — nothing to show.", file=sys.stderr)
        return 1

    html_path = ASSETS / "demo.html"
    html_path.write_text(render_html(msgs), encoding="utf-8")

    chrome = os.environ.get("CHROME_BIN", "google-chrome-stable")
    png = ASSETS / "demo.png"
    cmd = [
        chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
        "--force-device-scale-factor=2", "--virtual-time-budget=4000",
        f"--screenshot={png}", "--window-size=760,1500",
        html_path.resolve().as_uri(),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    print(f"demo_shot: wrote {png} ({png.stat().st_size // 1024} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
