"""Deterministic idea folders (Brain, Obsidian-style).

Pure string helpers, mirroring `logic/tags.py`: `normalize_folder`
canonicalizes a nested folder path ('/Projects / App-Ideas/' →
'projects/app-ideas'), `folder_segments` splits it, and `build_tree`
rolls flat folder→count maps up into a nested tree for the /ideas
explorer. No DB, no I/O — the service layer decides when to apply them
(create/`/idea folder`, and the tree view).

An empty folder string means the idea is in **Inbox** (the root of the
vault — Obsidian's model: folders exist because notes are filed in them).
"""

from __future__ import annotations

from collections.abc import Mapping

# Long enough for a sane nested path, short enough to stay comfortably
# under the String(200) column and the Telegram callback budget.
_MAX_FOLDER_LENGTH = 180


def normalize_folder(raw: str | None) -> str | None:
    """One raw folder path → canonical form ('projects/app-ideas'); None when
    empty. Lowercase (like tags), slashes collapse, leading/trailing slashes
    and per-segment whitespace are stripped, so ' Study / DBMS / ' and
    'study/dbms' are the same folder. A bare '/' is an empty path → None.
    """
    if raw is None:
        return None
    segments = [seg.strip().lower() for seg in raw.strip().strip("/").split("/")]
    # Drop '.' and '..' segments: a folder path becomes a directory inside
    # the Obsidian vault ZIP, and '..' could escape it on unzip. (The only
    # way a path enters is through this function.)
    segments = [seg for seg in segments if seg and seg not in (".", "..")]
    if not segments:
        return None
    return "/".join(segments)[:_MAX_FOLDER_LENGTH]


def folder_segments(folder: str) -> tuple[str, ...]:
    """'projects/app-ideas' → ('projects', 'app-ideas')."""
    return tuple(seg for seg in (folder or "").split("/") if seg)


def is_inside(folder: str, ancestor: str) -> bool:
    """True when `folder` is `ancestor` itself or nested under it.

    'projects/app-ideas' is inside 'projects'; 'projects2' is not.
    """
    folder_parts = folder_segments(folder)
    ancestor_parts = folder_segments(ancestor)
    if not ancestor_parts:
        return True
    return len(folder_parts) >= len(ancestor_parts) and folder_parts[: len(ancestor_parts)] == ancestor_parts


def build_tree(counts: Mapping[str, tuple[int, int]]) -> list[tuple[str, int, int, list]]:
    """Nested folder tree with rolled-up open/done counts.

    `counts` maps a flat folder path to (open, done) — the shape
    `services.idea_service.folder_summary` returns. Returns a sorted list of
    (name, open, done, children) tuples, recursively. Parent counts include
    everything nested beneath them (Obsidian's explorer behaviour: a folder
    shows its whole subtree).
    """
    # segment → {"open": n, "done": n, "children": {segment: node}}
    root: dict[str, dict] = {}
    for path, (open_count, done_count) in counts.items():
        node = root
        for segment in folder_segments(path):
            child = node.setdefault(segment, {"open": 0, "done": 0, "children": {}})
            child["open"] += open_count
            child["done"] += done_count
            node = child["children"]

    def _convert(node: dict) -> list[tuple[str, int, int, list]]:
        out: list[tuple[str, int, int, list]] = []
        for name in sorted(node):
            info = node[name]
            out.append(
                (name, info["open"], info["done"], _convert(info["children"]))
            )
        return out

    return _convert(root)
