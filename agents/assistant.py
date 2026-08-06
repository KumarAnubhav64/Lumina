"""Slice G — the read-only Q&A assistant (/ask).

Like the explainer, this is "AI at the edge" (design.md §11, §17.4): the
deterministic core computes the world state (attendance snapshots, today's
classes, gaps, weekly schedule) and this module lets the LLM *phrase*
answers over exactly those facts.

Read-only contract:
- The LLM never touches the database and never computes anything.
- It is instructed to refuse actions (logging, changing, deleting, scanning).
- Conversation memory (previous turns) is passed in as plain text.

No GROQ_API_KEY → deterministic digest fallback, so it works (and tests
run) without a key.
"""

from __future__ import annotations

from datetime import date, time

from langchain_groq import ChatGroq

from app.config import settings
from logic.gaps import Gap
from services.attendance_service import SubjectRisk
from services.timetable_service import TimetableEntry

REASONING_MODEL = "llama-3.3-70b-versatile"

# How many recent messages (each turn = human + assistant) feed the LLM.
MAX_HISTORY_MESSAGES = 12

READ_ONLY_SYSTEM_PROMPT = (
    "You are Lumina, a read-only academic assistant for a college student. "
    "You only read and explain the student's situation — you never modify "
    "data, never log attendance, never change the timetable, and you take "
    "no actions.\n"
    "Rules:\n"
    "- Use ONLY the facts in the WORLD STATE. Never compute attendance math, "
    "bunk allowances, recovery counts, or anything else — those are computed "
    "by the system and given to you exactly.\n"
    "- If the WORLD STATE lacks a fact the question needs, say you don't have "
    "that data rather than guessing or inventing numbers.\n"
    "- Be concise, concrete, and helpful. When relevant, use the recovery-cliff "
    "insight: \"skip one more and you'll need N straight classes to recover\".\n"
    "- If asked to do something (log, change, delete, scan...), politely explain "
    "you are read-only for now.\n"
    "- Output style: plain text, never markdown — no '# ' headers, no '*' or "
    "'**' emphasis, no backticks, no [links](urls). Bullet lists use '• '. One "
    "idea per line, short lines, scannable — the user reads this in a chat.\n"
    "- Use the conversation history only for context and follow-ups; the WORLD "
    "STATE is always the source of truth."
)


def render_world_state(
    today: date,
    now: time,
    subjects: list[SubjectRisk],
    entries: list[TimetableEntry],
    gaps: list[Gap],
    in_class: TimetableEntry | None,
    current_gap: Gap | None,
    upcoming: TimetableEntry | None,
    week: str,
) -> str:
    """Render the deterministic facts the LLM is allowed to see."""
    lines = [f"TODAY: {today.strftime('%A %Y-%m-%d')} — now {now.strftime('%H:%M')}"]

    if subjects:
        lines.append("ATTENDANCE (percentages and counts are exact):")
        for s in subjects:
            snap = s.snapshot
            lines.append(
                f"- {s.name} ({s.code}): {snap.percentage:.1f}% ({snap.present}/{snap.total}) "
                f"{snap.tier.value}; bunk allowance {snap.bunk_allowance}; must attend "
                f"{snap.recovery_classes} to recover; skip next → need "
                f"{snap.recovery_if_skip_next} straight"
            )
    else:
        lines.append("ATTENDANCE: no attendance data yet.")

    if entries:
        lines.append("TODAY'S CLASSES:")
        for e in entries:
            room = f" @ {e.room}" if e.room else ""
            lines.append(f"- {e.start.strftime('%H:%M')}-{e.end.strftime('%H:%M')} {e.subject}{room}")
    else:
        lines.append("TODAY'S CLASSES: none.")

    if gaps:
        lines.append(
            "FREE GAPS TODAY: "
            + "; ".join(f"{g.start.strftime('%H:%M')}-{g.end.strftime('%H:%M')} ({g.duration_minutes} min)" for g in gaps)
        )

    lines.append("RIGHT NOW: " + _describe_now(entries, in_class, current_gap, upcoming))

    lines.append("THIS WEEK:")
    lines.append(week)
    return "\n".join(lines)


def _describe_now(
    entries: list[TimetableEntry],
    in_class: TimetableEntry | None,
    current_gap: Gap | None,
    upcoming: TimetableEntry | None,
) -> str:
    if in_class:
        return f"In class ({in_class.subject}) until {in_class.end.strftime('%H:%M')}"
    if current_gap:
        return (
            f"Free for {current_gap.duration_minutes} min until "
            f"{current_gap.end.strftime('%H:%M')}"
        )
    if upcoming:
        return f"Free until next class at {upcoming.start.strftime('%H:%M')}"
    if entries:
        return "No classes left today."
    return "No classes today."


def template_answer(question: str, world_state: str) -> str:
    """Deterministic fallback (also the no-key path): a read-only digest."""
    return (
        "🔒 Read-only digest (no GROQ_API_KEY — natural-language answers "
        "are off; here's the computed state):\n\n"
        f"{world_state}\n\n"
        "Add GROQ_API_KEY to .env for conversational answers."
    )


def _build_llm() -> ChatGroq | None:
    if not settings.GROQ_API_KEY:
        return None
    return ChatGroq(model=REASONING_MODEL, temperature=0)


async def answer_question(
    question: str,
    world_state: str,
    history: list[tuple[str, str]] | None = None,
    llm: object | None = None,
) -> str:
    """Answer a question over the computed world state (read-only).

    `history` is a list of (role, content) turns ("human"/"assistant").
    `llm` is injectable for tests (anything with an async `ainvoke(messages)`
    returning an object with `.content`).
    """
    llm = llm if llm is not None else _build_llm()
    if llm is None:
        return template_answer(question, world_state)
    messages: list[tuple[str, str]] = [("system", READ_ONLY_SYSTEM_PROMPT)]
    for role, content in history or []:
        messages.append((role, content))
    # The world state is its own message: authoritative context the user
    # question (a separate message) can't trivially override (§17.4).
    messages.append(("system", f"WORLD STATE:\n{world_state}"))
    messages.append(("human", question))
    try:
        response = await llm.ainvoke(messages)
    except Exception:
        # LLM unavailable (rate limit, network, bad key) — never fail the user.
        return template_answer(question, world_state)
    return str(response.content).strip()
