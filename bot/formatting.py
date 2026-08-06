"""Pure display formatting for the bot — clean agent output + mini charts.

Everything here is deterministic and testable (no network, no DB). The
LLM-produced answers (/ask, /ask why, /inspire, /recommend) pass through
`clean_agent_text` before reaching Telegram, so an ADHD brain sees scannable
plain text — emoji headers, • bullets — instead of raw markdown syntax
(#, **, backticks). messages.py uses `bar()` to turn percentages into
one-glance text charts.
"""

from __future__ import annotations

import re

# --- visual mini-charts ----------------------------------------------------

_BAR_FULL = "█"
_BAR_EMPTY = "░"


def bar(percentage: float, width: int = 10) -> str:
    """Render a percentage as a one-glance text bar chart.

    bar(78.0) -> '████████░░'. Clamped to [0, 100]; the filled width is
    rounded, so 100% is a full bar and 0% is all dots.
    """
    ratio = max(0.0, min(100.0, float(percentage))) / 100.0
    filled = int(ratio * width + 0.5)  # round half up — predictable
    return _BAR_FULL * filled + _BAR_EMPTY * (width - filled)


# --- markdown cleanup for LLM-produced text --------------------------------

_HEADING_RE = re.compile(r"^#{1,6}\s+(.*)$")  # '## Title' -> 'Title'
_BULLET_RE = re.compile(r"^[-*+]\s+(.+)$")  # '- item' -> '• item'
_QUOTE_RE = re.compile(r"^>\s?(.*)$")  # '> note' -> 'note'
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")  # [t](u) -> 't (u)'

# Inline spans: keep the content, drop the syntax. The (?<!\w)/(?!\w) guards
# mean '*italic*' and '_em_' are handled but '1*5' or 'recovery_if_skip_next'
# (word-internal) pass through untouched.
_INLINE_PAIRS = [
    (re.compile(r"(?<!\w)\*\*(.+?)\*\*(?!\w)", re.DOTALL), r"\1"),  # **bold**
    (re.compile(r"(?<!\w)__(.+?)__(?!\w)", re.DOTALL), r"\1"),  # __bold__
    (re.compile(r"(?<!\w)\*([^*\n]+)\*(?!\w)"), r"\1"),  # *italic*
    (re.compile(r"(?<!\w)_([^_\n]+)_(?!\w)"), r"\1"),  # _italic_
    (re.compile(r"`([^`\n]+)`"), r"\1"),  # `code`
]


def _fix_inline(line: str) -> str:
    line = _LINK_RE.sub(lambda m: f"{m.group(1)} ({m.group(2)})", line)
    for pattern, repl in _INLINE_PAIRS:
        line = pattern.sub(repl, line)
    return line


def clean_agent_text(text: str) -> str:
    """Strip markdown syntax from LLM-produced text so it displays cleanly.

    Handles # headings, **bold** / __bold__, *italic* / _italic_, `code`,
    [-*+] bullets (→ •), > quotes, and [links](url) (→ 'text (url)').
    Hashtags and idea ids like #5 or #project are NOT headings (they have no
    space after the #) and are kept as-is. Deterministic and idempotent.
    """
    cleaned: list[str] = []
    for raw_line in (text or "").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            cleaned.append("")
            continue
        heading = _HEADING_RE.match(stripped)
        if heading:
            cleaned.append(_fix_inline(heading.group(1)))
            continue
        bullet = _BULLET_RE.match(stripped)
        if bullet:
            cleaned.append("• " + _fix_inline(bullet.group(1)))
            continue
        quote = _QUOTE_RE.match(stripped)
        if quote:
            cleaned.append(_fix_inline(quote.group(1)) if quote.group(1) else "")
            continue
        cleaned.append(_fix_inline(raw_line))
    return "\n".join(cleaned).strip()
