"""Deterministic idea tagging (Brain, Slice K).

Pure string helpers: `extract_tags` pulls #hashtags out of an idea's text,
`normalize_tags` canonicalizes manually-given tags. No DB, no I/O — the
service layer decides when to apply them (auto-extract on create/edit,
manual override via /idea tag).
"""

from __future__ import annotations

import re

# Letters/digits/underscore/hyphen, at least one alphanumeric so '#-' can't
# produce an empty tag. A trailing '!' or ',' after a hashtag is not captured.
# The negative lookbehind skips URL fragments ('site.com/#docs', '?a=#x' — the
# '#' is preceded by '/' '=' or a word char) and mid-word '#'s ('a#b'), keeping
# real hashtags that follow space / '(' / start / ','.
_TAG_RE = re.compile(r"(?<![\w/=])#([A-Za-z0-9][A-Za-z0-9_-]*)")


def normalize_tag(raw: str) -> str | None:
    """One raw tag (e.g. '#Project!') → canonical form ('project'); None if empty.

    Trailing punctuation is stripped so a typo'd filter like '/ideas #project,'
    still matches instead of silently returning nothing.
    """
    tag = raw.strip().lstrip("#").lower().rstrip("-_,.;:!?)]\"'")
    return tag or None


def normalize_tags(raw: list[str]) -> tuple[str, ...]:
    """Canonicalize a list of raw tags: lowercase, dedupe, sorted."""
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        tag = normalize_tag(item)
        if tag and tag not in seen:
            seen.add(tag)
            out.append(tag)
    return tuple(sorted(out))


def extract_tags(content: str) -> tuple[str, ...]:
    """All unique #hashtags in the content, canonicalized and sorted."""
    return normalize_tags(_TAG_RE.findall(content))
