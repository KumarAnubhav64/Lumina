from dataclasses import asdict
from datetime import date, datetime

from fastapi import FastAPI, HTTPException

from app.db import SessionLocal
from logic.gaps import current_gap, find_gaps, next_class
from services.attendance_service import risk_report
from services.timetable_service import entries_for_date, slots_for_entries

app = FastAPI(title="Lumina")


@app.get("/")
def health():
    return {"status": "Lumina core online"}


@app.get("/api/attendance/risk")
def attendance_risk():
    """Per-subject attendance snapshot with risk tier (the recovery-cliff report)."""
    with SessionLocal() as db:
        subjects = risk_report(db)
    return {"subjects": [asdict(s) for s in subjects]}


@app.get("/api/timetable/gaps")
def timetable_gaps(date_str: str | None = None):
    """A day's slots and free gaps, plus current status (defaults to today).

    `date_str` must be YYYY-MM-DD.
    """
    try:
        day = date.fromisoformat(date_str) if date_str else date.today()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date, expected YYYY-MM-DD")

    with SessionLocal() as db:
        entries = entries_for_date(db, day)

    slots = slots_for_entries(entries)
    now = datetime.now().time()
    current = current_gap(slots, now)
    upcoming = next_class(slots, now)
    return {
        "date": day.isoformat(),
        "now": now.isoformat(),
        "entries": [asdict(e) for e in entries],
        "gaps": [asdict(g) for g in find_gaps(slots)],
        "current_gap": asdict(current) if current else None,
        "next_class": asdict(upcoming) if upcoming else None,
    }
