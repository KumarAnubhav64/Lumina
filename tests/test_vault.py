"""Obsidian vault export tests (logic/vault.py — the Brain's /vault)."""

import io
import zipfile
from datetime import datetime

from logic.vault import (
    VAULT_ZIP_NAME,
    build_vault_zip,
    index_content,
    note_content,
    note_filename,
    note_slug,
    note_title,
    related_ideas,
    wiki_link,
)
from models.idea import Idea


def _idea(idea_id, content, status="open", tags=None, folder="", created=None, photo=None):
    return Idea(
        id=idea_id,
        chat_id=1,
        content=content,
        status=status,
        tags=tags or [],
        folder=folder,
        photo_file_id=photo,
        created_at=created or datetime(2026, 8, 3),
    )


class TestNaming:
    def test_title_first_line(self):
        assert note_title(_idea(1, "Build a bot\nsecond line")) == "Build a bot"

    def test_title_photo_idea(self):
        assert note_title(_idea(1, "", photo="F")) == "photo idea"

    def test_title_truncated(self):
        assert note_title(_idea(1, "x" * 100)) == "x" * 47 + "…"

    def test_slug(self):
        assert note_slug(_idea(1, "Build a Pomodoro Bot!")) == "build-a-pomodoro-bot"

    def test_slug_empty(self):
        assert note_slug(_idea(1, "", photo="F")) == "photo-idea"

    def test_filename_is_unique_by_id(self):
        assert note_filename(_idea(1, "duplicate")) == "1-duplicate.md"
        assert note_filename(_idea(2, "duplicate")) == "2-duplicate.md"

    def test_wiki_link_alias(self):
        assert wiki_link(_idea(5, "Build a bot")) == "[[5-build-a-bot|Build a bot]]"

    def test_wiki_link_alias_strips_brackets_and_pipes(self):
        assert wiki_link(_idea(5, "a ] b | c")) == "[[5-a-b-c|a  b  c]]"


class TestRelated:
    def test_shared_tag(self):
        a = _idea(1, "blog post", tags=["project"])
        b = _idea(2, "other project", tags=["project"])
        assert related_ideas([a, b], a) == [b]

    def test_same_folder(self):
        a = _idea(1, "a", folder="projects")
        b = _idea(2, "b", folder="projects")
        assert related_ideas([a, b], a) == [b]

    def test_inbox_is_not_a_folder_relation(self):
        # Everything is in '' — that must not link everything to everything.
        a = _idea(1, "a")
        b = _idea(2, "b")
        assert related_ideas([a, b], a) == []

    def test_excludes_self_and_sorts(self):
        a = _idea(3, "a", tags=["x"])
        b = _idea(1, "b", tags=["x"])
        c = _idea(2, "c", tags=["x"])
        assert related_ideas([a, b, c], a) == [b, c]  # by id

    def test_no_shared_relation(self):
        a = _idea(1, "a", tags=["x"], folder="f1")
        b = _idea(2, "b", tags=["y"], folder="f2")
        assert related_ideas([a, b], a) == []


class TestNoteContent:
    def test_frontmatter(self):
        idea = _idea(5, "body text", tags=["project", "study"], folder="projects")
        text = note_content(idea, [])
        assert text.startswith("---\n")
        assert "id: 5" in text
        assert "status: open" in text
        assert 'tags: ["project", "study"]' in text
        assert "folder: projects" in text
        assert "created: 2026-08-03" in text
        assert "body text" in text

    def test_frontmatter_quotes_weird_tags(self):
        # Manual tags (/idea tag, API) can carry chars that would break the
        # YAML flow list — they must be quoted.
        text = note_content(_idea(1, "x", tags=["weird]tag", "normal"]), [])
        assert 'tags: ["weird]tag", "normal"]' in text

    def test_no_tags_line_when_none(self):
        text = note_content(_idea(1, "x"), [])
        assert "tags:" not in text

    def test_photo_marker(self):
        text = note_content(_idea(1, "", photo="AgAC-9"), [])
        assert "📷 Photo idea (Telegram file id: AgAC-9)" in text

    def test_related_section(self):
        idea = _idea(1, "a", tags=["x"])
        other = _idea(2, "b note", tags=["x"])
        text = note_content(idea, [other])
        assert "## Related" in text
        assert "[[2-b-note|b note]]" in text


class TestIndex:
    def test_counts_and_sections(self):
        ideas = [_idea(1, "inbox one"), _idea(2, "filed", folder="projects")]
        text = index_content(ideas, generated_at="2026-08-06 10:00")
        assert "# 🧠 Lumina Brain" in text
        assert "**Open:** 2 · **Done:** 0" in text
        assert "Exported from Lumina · 2026-08-06 10:00" in text
        assert text.index("## Inbox") < text.index("## projects")

    def test_done_icon(self):
        text = index_content([_idea(1, "done one", status="done")])
        assert "✅" in text


class TestBuildZip:
    def test_members_match_ideas(self):
        ideas = [
            _idea(1, "Build a bot", tags=["project"]),
            _idea(2, "", folder="projects", photo="AgAC-9"),
        ]
        data = build_vault_zip(ideas, generated_at="2026-08-06 10:00")
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            assert names == ["README.md", "1-build-a-bot.md", "projects/2-photo-idea.md"]
            readme = zf.read("README.md").decode()
            assert "[[1-build-a-bot|Build a bot]]" in readme
            note = zf.read("projects/2-photo-idea.md").decode()
            assert "📷 Photo idea" in note

    def test_related_links_in_note(self):
        ideas = [
            _idea(1, "blog post", tags=["project"]),
            _idea(2, "other project", tags=["project"]),
        ]
        with zipfile.ZipFile(io.BytesIO(build_vault_zip(ideas))) as zf:
            note = zf.read("1-blog-post.md").decode()
            assert "## Related" in note
            assert "[[2-other-project|other project]]" in note

    def test_deterministic_bytes(self):
        ideas = [_idea(1, "x"), _idea(2, "y", folder="f")]
        assert build_vault_zip(ideas) == build_vault_zip(ideas)

    def test_zip_name_constant(self):
        assert VAULT_ZIP_NAME == "brain_vault.zip"
