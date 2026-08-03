"""DB bridge for syllabus coverage (covered/total topics per subject).

Thin layer: reads/writes `SubjectCoverage` and hands counts to the pure
math in `logic.coverage`. Feeds the /why explainer and /syllabus listing.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.time import now as local_now
from logic.coverage import CoverageSnapshot, coverage_snapshot
from models.academic import Subject, SubjectCoverage
from services.attendance_service import find_subject


def set_coverage(
    db: Session, subject_arg: str, covered: int, total: int
) -> tuple[Subject, CoverageSnapshot]:
    """Upsert a subject's coverage. Raises ValueError on unknown subject or bad counts."""
    subject = find_subject(db, subject_arg)
    if subject is None:
        raise ValueError(
            f"Unknown subject '{subject_arg}' — use /report to see known subjects."
        )
    if covered < 0 or total <= 0 or covered > total:
        raise ValueError(f"Coverage must be 0 <= covered <= total, got {covered}/{total}.")
    row = db.query(SubjectCoverage).filter_by(subject_id=subject.id).first()
    if row is None:
        row = SubjectCoverage(
            subject_id=subject.id, covered_topics=covered, total_topics=total
        )
        db.add(row)
    else:
        row.covered_topics = covered
        row.total_topics = total
        row.updated_at = local_now()
    db.commit()
    return subject, coverage_snapshot(covered, total)


def coverage_for(db: Session, subject: Subject) -> CoverageSnapshot | None:
    """The coverage snapshot for a subject, or None if never set."""
    row = db.query(SubjectCoverage).filter_by(subject_id=subject.id).first()
    if row is None:
        return None
    return coverage_snapshot(row.covered_topics, row.total_topics)


def list_coverage(db: Session) -> list[tuple[Subject, CoverageSnapshot]]:
    """All subjects with coverage set, ordered by name."""
    out: list[tuple[Subject, CoverageSnapshot]] = []
    rows = db.query(SubjectCoverage).all()
    by_subject = {r.subject_id: r for r in rows}
    for subject in db.query(Subject).order_by(Subject.name).all():
        row = by_subject.get(subject.id)
        if row is not None:
            out.append((subject, coverage_snapshot(row.covered_topics, row.total_topics)))
    return out
