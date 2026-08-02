from dataclasses import asdict
from datetime import date, datetime

from fastapi import FastAPI, HTTPException

from agents.explainer import explain_attendance
from app.db import SessionLocal
from logic.attendance import attendance_snapshot
from logic.gaps import current_gap, find_gaps, next_class
from models.academic import Subject
from services.attendance_service import counts_for_subject, risk_report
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


@app.get("/api/attendance/explain")
async def attendance_explain(subject: str):
    """LLM explanation of whether to attend a subject (Slice E).

    `subject` is a name or code (case-insensitive). Falls back to a
    deterministic template when GROQ_API_KEY is not set.
    """
    with SessionLocal() as db:
        subjects = db.query(Subject).all()
        match = next(
            (
                s
                for s in subjects
                if s.name.lower() == subject.lower() or s.code.lower() == subject.lower()
            ),
            None,
        )
        if match is None:
            raise HTTPException(status_code=404, detail=f"Unknown subject: {subject}")
        present, held = counts_for_subject(db, match)
        if held == 0:
            raise HTTPException(status_code=404, detail=f"No attendance data for {match.name}")
        snap = attendance_snapshot(present, held, target=match.target_attendance_percentage)
        snap_dict = asdict(snap)
        subject_name = match.name
    explanation = await explain_attendance(subject_name, snap)
    return {"subject": subject_name, "snapshot": snap_dict, "explanation": explanation}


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
