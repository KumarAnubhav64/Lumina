"""The brainstorm coach (/inspire) — turns captured ideas into momentum.

ADHD-first (the user is pivoting Lumina toward ADHD): the LLM chunks each
open idea into TINY next steps (5-minute units — momentum beats motivation,
a big plan is the enemy), and either brainstorms related ideas or — given a
topic — fresh ideas. Output is short plain text; the bot strips any residual
markdown before sending.

Same edge-of-the-system contract as the explainer (design.md §11, §17.4):
the LLM only proposes and phrases; it never writes anything — capture and
storage are deterministic DB operations.

No GROQ_API_KEY → a deterministic thinking scaffold, so the feature works
(and tests run) without a key.
"""

from __future__ import annotations

from langchain_groq import ChatGroq

from app.config import settings
from models.idea import Idea

REASONING_MODEL = "llama-3.3-70b-versatile"

SYSTEM_PROMPT = (
    "You are Lumina's brainstorm coach, helping an ADHD student turn "
    "scattered thoughts into momentum instead of overwhelm. Rules:\n"
    "- If IDEAS are given: break each open idea into 1-3 TINY next steps — "
    "5-minute units ('write the title', 'open the doc', 'send the message'). "
    "Small beats big: a step must be startable right now. Then suggest 2 "
    "related ideas per idea.\n"
    "- If a TOPIC is given: brainstorm 5-7 fresh, concrete ideas on it, each "
    "one short enough to capture in a single message.\n"
    "- If a TAG is given: chunk only the ideas carrying that tag (the list is "
    "already filtered — treat it as the whole set).\n"
    "- Ideas may carry a folder path (Obsidian-style, e.g. 'projects/app-ideas'); "
    "use it as grouping context, never invent folder names.\n"
    "- If neither is given, say so and invite a topic.\n"
    "- Never moralize, never judge, never shame."
    "- Reply as short plain text with two sections when relevant: a line "
    "'🧩 Small steps' and a line '🌱 Fresh ideas', each followed by '• ' "
    "bullets prefixed with the idea id like '#5'. No markdown syntax — no "
    "'# ' headers, no '*' or '**', no backticks, no '- ' dashes. "
    "No preamble, no fluff."
)

# The template's scaffold questions are deliberately ADHD-shaped: each maps
# one idea to a tiny startable action (momentum), a definition of done, a
# timebox, and the one blocker to dodge — no big-plan pressure.
TEMPLATE_INTRO = (
    "💡 Brainstorm scaffold (no GROQ_API_KEY — set it in .env for real, "
    "concrete suggestions; here's the thinking frame):\n"
)

_CHUNK_QUESTIONS = (
    "  1️⃣ Smallest step — what 5-minute action makes this real today?\n"
    "  2️⃣ Done looks like — what's the finished version of this?\n"
    "  3️⃣ Timebox — how long would you give it? (5m / 25m / one session)\n"
    "  4️⃣ Blocker — what usually stops you here, and the workaround?"
)

_TOPIC_PROMPTS = (
    "🧠 Brainstorm on the topic — try three angles:\n"
    "  - If you had only 5 minutes, what's the one version worth starting?\n"
    "  - If a friend asked you for ideas, what would you tell them?\n"
    "  - If nothing could fail, what's the wild version?\n"
    "Pick the one that sparks, then save it with a message and I'll note it."
)


def _preview(content: str, width: int = 50) -> str:
    """First line of the idea, truncated — keeps the prompt tiny (free tier)."""
    first = content.splitlines()[0].strip() if content else "(photo)"
    if len(first) > width:
        return first[: width - 1] + "…"
    return first


def render_ideas(ideas: list[Idea]) -> str:
    """The idea list the LLM is allowed to see (ids, tags, folder, previews)."""
    if not ideas:
        return ""
    lines = []
    for i in ideas:
        tags = f" [{', '.join(i.tags)}]" if (i.tags or []) else ""
        folder = f" · {i.folder}" if (i.folder or "") else ""
        lines.append(f"#{i.id} {i.status}{tags}{folder}: {_preview(i.content)}")
    return "\n".join(lines)


def build_human(ideas: list[Idea], topic: str | None = None, tag: str | None = None) -> str:
    """The user-side message: a topic, a tag filter, the ideas, or an invite."""
    if topic:
        return f"TOPIC: {topic}\n\nBrainstorm fresh, concrete ideas."
    if tag:
        return (
            f"TAG: #{tag}\nIDEAS:\n{render_ideas(ideas)}\n\n"
            "Chunk each idea into tiny 5-minute next steps."
        )
    if not ideas:
        return (
            "No ideas are saved yet. Tell me a topic to brainstorm, or ask "
            "the user to save ideas first with /idea <text> (or /idea photo)."
        )
    return (
        f"IDEAS:\n{render_ideas(ideas)}\n\n"
        "Chunk each open idea into tiny 5-minute next steps and suggest "
        "related ideas."
    )


def template_inspire(ideas: list[Idea], topic: str | None) -> str:
    """Deterministic fallback (also the no-key path): a thinking scaffold."""
    lines = [TEMPLATE_INTRO]
    open_ideas = [i for i in ideas if i.status == "open"]
    if topic:
        lines.append(f"🎯 Topic: {topic}\n")
        lines.append(_TOPIC_PROMPTS)
    if open_ideas:
        if topic:
            lines.append("")
        lines.append("🧩 Small steps for your open ideas:")
        for idea in open_ideas:
            lines.append(f"  #{idea.id} {_preview(idea.content)}")
            lines.append(_CHUNK_QUESTIONS)
    if not topic and not open_ideas:
        lines.append("No ideas yet. Save one with a message, or give a topic: /inspire <topic>.")
    return "\n".join(lines)


def _build_llm() -> ChatGroq | None:
    if not settings.GROQ_API_KEY:
        return None
    return ChatGroq(model=REASONING_MODEL, temperature=0)


async def inspire(
    ideas: list[Idea],
    topic: str | None = None,
    tag: str | None = None,
    llm: object | None = None,
) -> str:
    """Brainstorm: chunk saved ideas (optionally only those tagged) and/or
    generate on a topic.

    `llm` is injectable for tests (anything with an async `ainvoke(messages)`
    returning an object with `.content`), like agents/explainer.py.
    """
    llm = llm if llm is not None else _build_llm()
    if llm is None:
        return template_inspire(ideas, topic)
    messages = [
        ("system", SYSTEM_PROMPT),
        ("human", build_human(ideas, topic, tag)),
    ]
    try:
        response = await llm.ainvoke(messages)
    except Exception:
        # LLM unavailable (rate limit, network, bad key) — never fail the user.
        return template_inspire(ideas, topic)
    return str(response.content).strip()
