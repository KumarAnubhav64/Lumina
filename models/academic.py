from datetime import date, datetime, time
from typing import Optional
from sqlalchemy import String, Integer, Time, Date, DateTime, ForeignKey, Enum, Boolean, Float, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
import enum
from models.base import Base

class DayOfWeek(str, enum.Enum):
    MONDAY = "MONDAY"
    TUESDAY = "TUESDAY"
    WEDNESDAY = "WEDNESDAY"
    THURSDAY = "THURSDAY"
    FRIDAY = "FRIDAY"
    SATURDAY = "SATURDAY"
    SUNDAY = "SUNDAY"

class AttendanceStatus(str, enum.Enum):
    PRESENT = "PRESENT"
    ABSENT = "ABSENT"
    CANCELLED = "CANCELLED"
    EXCUSED = "EXCUSED"

class Subject(Base):
    __tablename__ = "subjects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    professor_name: Mapped[Optional[str]] = mapped_column(String(100))
    target_attendance_percentage: Mapped[float] = mapped_column(Float, default=75.0)

    # Relationships
    timetable_slots: Mapped[list["TimetableSlot"]] = relationship(back_populates="subject", cascade="all, delete-orphan")
    attendance_logs: Mapped[list["AttendanceLog"]] = relationship(back_populates="subject", cascade="all, delete-orphan")
    exams: Mapped[list["Exam"]] = relationship(back_populates="subject", cascade="all, delete-orphan")
    coverage: Mapped[Optional["SubjectCoverage"]] = relationship(
        back_populates="subject", cascade="all, delete-orphan", uselist=False
    )

    def __repr__(self):
        return f"<Subject(name='{self.name}', code='{self.code}')>"


class Exam(Base):
    """An upcoming exam for a subject — drives countdowns and the
    'classes left before the exam' constraint on bunking."""

    __tablename__ = "exams"
    __table_args__ = (
        UniqueConstraint("subject_id", "exam_date", "label", name="uq_exam_subject_date_label"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"), nullable=False)
    exam_date: Mapped[date] = mapped_column(Date, nullable=False)
    label: Mapped[Optional[str]] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)

    subject: Mapped["Subject"] = relationship(back_populates="exams")

    def __repr__(self):
        return f"<Exam(subject_id={self.subject_id}, date={self.exam_date}, label={self.label!r})>"


class SubjectCoverage(Base):
    """Syllabus progress for one subject — covered/total topics.

    Feeds the explainer so /why can reason about *how much of the syllabus
    is already done*, not just attendance.
    """

    __tablename__ = "subject_coverage"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_id: Mapped[int] = mapped_column(
        ForeignKey("subjects.id"), unique=True, nullable=False
    )
    total_topics: Mapped[int] = mapped_column(Integer, nullable=False)
    covered_topics: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)

    subject: Mapped["Subject"] = relationship(back_populates="coverage")

    def __repr__(self):
        return f"<SubjectCoverage(subject_id={self.subject_id}, {self.covered_topics}/{self.total_topics})>"

class TimetableSlot(Base):
    __tablename__ = "timetable_slots"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"), nullable=False)
    day_of_week: Mapped[DayOfWeek] = mapped_column(Enum(DayOfWeek), nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    room_number: Mapped[Optional[str]] = mapped_column(String(50))
    is_lab: Mapped[bool] = mapped_column(Boolean, default=False)

    # Relationships
    subject: Mapped["Subject"] = relationship(back_populates="timetable_slots")

    def __repr__(self):
        return f"<TimetableSlot(day='{self.day_of_week}', time='{self.start_time}-{self.end_time}')>"

class AttendanceLog(Base):
    __tablename__ = "attendance_logs"
    __table_args__ = (UniqueConstraint("subject_id", "date", name="uq_attendance_subject_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[AttendanceStatus] = mapped_column(Enum(AttendanceStatus), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(String(255))

    # Relationships
    subject: Mapped["Subject"] = relationship(back_populates="attendance_logs")

    def __repr__(self):
        return f"<AttendanceLog(date='{self.date}', status='{self.status}')>"
