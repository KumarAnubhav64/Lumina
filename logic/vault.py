"""Obsidian vault export (Brain, /vault).

Pure deterministic builder: takes idea snapshots and returns the bytes of a
ZIP that **is** an Obsidian vault — a README home note plus one .md note
per idea at its folder path (the folder-path data model from Slice K makes
the mapping 1:1). Notes carry Obsidian-style YAML frontmatter (tags,
status, dates) and [[wiki-links]] to related notes — sharing a tag or a
folder — so Obsidian's graph view has real edges.

Unzip anywhere and pick "Open folder as vault". No DB, no I/O: given the
same ideas it always produces the same ZIP (stable member order, fixed
member timestamps).
"""

from __future__ import annotations

import io
import re
import zipfile

from models.idea import Idea

VAULT_ZIP_NAME = "brain_vault.zip"
_INDEX_NAME = "README.md"  # the vault's home note
_TITLE_WIDTH = 48
# Fixed member timestamp — deterministic output (same ideas, same bytes).
_ZIP_TIME = (2026, 1, 1, 0, 0, 0)

# Anything that isn't alphanumeric collapses to a hyphen (case-insensitive).
_SLUG_BAD = re.compile(r"[^a-z0-9]+", re.IGNORECASE)


def note_title(idea: Idea) -> str:
    """First line of the idea, truncated — the note's display title.
    Photo-only ideas read as 'photo idea'."""
    first = (idea.content or "").strip().splitlines()[0].strip() if (idea.content or "").strip() else ""
    if not first:
        return "photo idea"
    return first if len(first) <= _TITLE_WIDTH else first[: _TITLE_WIDTH - 1] + "…"


def note_slug(idea: Idea) -> str:
    """'Build a Pomodoro Bot!' → 'build-a-pomodoro-bot' (for the filename)."""
    slug = _SLUG_BAD.sub("-", note_title(idea)).strip("-").lower()
    return slug[:40].strip("-") or "photo-idea"


def note_filename(idea: Idea) -> str:
    """'{id}-{slug}.md'. The id prefix keeps every name unique so
    [[wiki-links]] always resolve — brain-dump duplicates are common."""
    return f"{idea.id}-{note_slug(idea)}.md"


def wiki_link(idea: Idea) -> str:
    """Obsidian link with a readable alias: [[5-build-a-bot|Build a bot]].
    Brackets and pipes are stripped from the alias — they'd break the link."""
    stem = note_filename(idea)[:-3]
    alias = note_title(idea).replace("[", "").replace("]", "").replace("|", "")
    return f"[[{stem}|{alias}]]"


def related_ideas(ideas: list[Idea], idea: Idea) -> list[Idea]:
    """Deterministic 'related': other ideas sharing a tag or the same
    (non-empty) folder. Sorted by id so links are stable."""
    idea_tags = set(idea.tags or [])
    related = [
        other
        for other in ideas
        if other.id != idea.id
        and (
            (set(other.tags or []) & idea_tags)
            or (bool(idea.folder) and other.folder == idea.folder)
        )
    ]
    return sorted(related, key=lambda i: i.id)


def note_content(idea: Idea, related: list[Idea]) -> str:
    """One Obsidian note: YAML frontmatter, the idea's markdown, and links
    to related notes."""
    lines = [
        "---",
        f"id: {idea.id}",
        f"status: {idea.status}",
    ]
    if idea.tags:
        # Quote each tag — manual tags (/idea tag, API) can carry characters
        # that would otherwise break the YAML flow list.
        lines.append("tags: [" + ", ".join(f'"{t}"' for t in idea.tags) + "]")
    lines.append(f"created: {idea.created_at.strftime('%Y-%m-%d')}")
    if idea.folder:
        lines.append(f"folder: {idea.folder}")
    lines.append("---")
    lines.append("")
    if idea.photo_file_id:
        lines.append(f"> 📷 Photo idea (Telegram file id: {idea.photo_file_id})")
        lines.append("")
    if idea.content:
        lines.append(idea.content)
        lines.append("")
    if related:
        lines.append("## Related")
        lines.append("")
        lines.extend(f"- {wiki_link(r)}" for r in related)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def index_content(ideas: list[Idea], generated_at: str | None = None) -> str:
    """The vault home note: open/done counts and the folder tree with a
    wiki-link to every note (Inbox first, then folders alphabetically)."""
    open_count = sum(1 for i in ideas if i.status == "open")
    done_count = len(ideas) - open_count
    lines = ["# 🧠 Lumina Brain", ""]
    lines.append(f"**Open:** {open_count} · **Done:** {done_count}")
    if generated_at:
        lines.append(f"*Exported from Lumina · {generated_at}*")
    lines.append("")
    groups: dict[str, list[Idea]] = {}
    for idea in ideas:
        groups.setdefault(idea.folder or "", []).append(idea)
    order = sorted(groups, key=lambda folder: (folder != "", folder))
    for folder in order:
        lines.append(f"## {folder or 'Inbox'}")
        lines.append("")
        for idea in sorted(groups[folder], key=lambda i: i.id):
            icon = "🟡" if idea.status == "open" else "✅"
            lines.append(f"- {icon} {wiki_link(idea)}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_vault_zip(ideas: list[Idea], generated_at: str | None = None) -> bytes:
    """The whole vault as ZIP bytes: README index + one note per idea at its
    folder path. Deterministic — fixed member timestamps and order."""
    buffer = io.BytesIO()
    related_by_id = {idea.id: related_ideas(ideas, idea) for idea in ideas}
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            zipfile.ZipInfo(_INDEX_NAME, date_time=_ZIP_TIME), index_content(ideas, generated_at)
        )
        for idea in sorted(ideas, key=lambda i: i.id):
            filename = note_filename(idea)
            path = f"{idea.folder}/{filename}" if idea.folder else filename
            zf.writestr(
                zipfile.ZipInfo(path, date_time=_ZIP_TIME), note_content(idea, related_by_id[idea.id])
            )
    return buffer.getvalue()
