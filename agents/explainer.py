"""Slice E — the LLM explainer.

The deterministic core computes; this module explains (design.md §11, §17.4).

The LLM receives ONLY already-computed facts (numbers, options, constraints)
and phrases a recommendation. It never computes, never touches the database.

If no GROQ_API_KEY is configured, `explain_attendance` falls back to a
deterministic template, so the feature works (and tests run) without a key.
"""

from __future__ import annotations

from langchain_groq import ChatGroq

from app.config import settings
from logic.attendance import AttendanceSnapshot, RiskTier

REASONING_MODEL = "llama-3.3-70b-versatile"

SYSTEM_PROMPT = (
    "You are Lumina, a concise academic assistant. You are given ONLY "
    "already-computed facts about a student's attendance. Write 2-3 sentences "
    "explaining whether the student should attend the next class. Use exactly "
    "the numbers given. Do not compute, estimate, or invent anything.\n"
    "Plain text only — no markdown syntax: no '#' headers, no '*' or '**' "
    "emphasis, no backticks, no links. The user reads this in a chat; keep "
    "it calm and scannable."
)


def build_facts(subject_name: str, snapshot: AttendanceSnapshot) -> str:
    """Render the deterministic facts the LLM is allowed to see."""
    snap = snapshot
    return "\n".join(
        [
            f"- Subject: {subject_name}",
            f"- Attendance: {snap.percentage:.1f}% ({snap.present} present / {snap.total} held)",
            f"- Risk: {snap.tier.value}",
            f"- Bunk allowance: {snap.bunk_allowance} (classes you can still skip and stay >= {snap.target:g}%)",
            f"- Classes you must attend to recover: {snap.recovery_classes}",
            f"- If you skip the next class: {snap.recovery_if_skip_next} straight classes needed to recover",
        ]
    )


def template_explanation(subject_name: str, snapshot: AttendanceSnapshot) -> str:
    """Deterministic fallback explanation (also the no-key path)."""
    snap = snapshot
    base = f"{subject_name} is at {snap.percentage:.1f}% ({snap.present}/{snap.total}) — {snap.tier.value}."
    if snap.tier is RiskTier.SAFE:
        tail = (
            f"You have room: you can skip up to {snap.bunk_allowance} more class(es) "
            "and still stay safe."
            if snap.bunk_allowance > 0
            else "You're comfortably above target."
        )
    elif snap.tier is RiskTier.WARNING:
        tail = f"You're right at the line: you can skip at most {snap.bunk_allowance} more class(es)."
    else:  # CRITICAL
        if snap.recovery_if_skip_next:
            tail = (
                f"Skip one more and you'll need {snap.recovery_if_skip_next} straight "
                "classes to recover. You must attend the next class."
            )
        else:
            tail = f"You must attend the next {snap.recovery_classes} classes to recover."
    return f"{base} {tail}"


def _build_llm() -> ChatGroq | None:
    if not settings.GROQ_API_KEY:
        return None
    return ChatGroq(model=REASONING_MODEL, temperature=0)


async def explain_attendance(
    subject_name: str, snapshot: AttendanceSnapshot, llm: object | None = None
) -> str:
    """Explain whether to attend — via the LLM when available, else template.

    `llm` is injectable for tests (anything with an async `ainvoke(messages)`
    returning an object with `.content`).
    """
    llm = llm if llm is not None else _build_llm()
    if llm is None:
        return template_explanation(subject_name, snapshot)
    messages = [
        ("system", SYSTEM_PROMPT),
        ("human", f"Facts:\n{build_facts(subject_name, snapshot)}\n\nRecommendation:"),
    ]
    try:
        response = await llm.ainvoke(messages)
    except Exception:
        # LLM unavailable (rate limit, network, bad key) — never fail the user.
        return template_explanation(subject_name, snapshot)
    return str(response.content).strip()
