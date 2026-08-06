"""Idea-inbox service tests (ADHD brain dump).

Covers CRUD, validation, ordering, and chat scoping on services/idea_service.py.
"""

from datetime import date, datetime, time, timedelta

import pytest

from services.idea_service import (
    DONE,
    OPEN,
    count_inbox_open,
    count_open,
    create_idea,
    delete_idea,
    folder_summary,
    get_idea,
    list_ideas,
    set_folder,
    set_tags,
    toggle_idea,
    update_idea,
)


def _age(idea, days: int) -> None:
    """Backdate an idea so ordering by recency is observable."""
    idea.created_at = datetime(2026, 8, 1) + timedelta(days=days)
    idea.updated_at = idea.created_at


class TestCreate:
    def test_creates_text_idea(self, db):
        idea = create_idea(db, 1, "Build a pomodoro bot")
        assert idea.id is not None
        assert idea.content == "Build a pomodoro bot"
        assert idea.status == OPEN
        assert idea.photo_file_id is None
        assert idea.tags == []

    def test_trims_content(self, db):
        idea = create_idea(db, 1, "  spaced  out  ")
        assert idea.content == "spaced  out"

    def test_photo_only_idea(self, db):
        idea = create_idea(db, 1, "", photo_file_id="AgAC-123")
        assert idea.photo_file_id == "AgAC-123"
        assert idea.content == ""
        assert idea.tags == []

    def test_empty_raises(self, db):
        with pytest.raises(ValueError, match="cannot be empty"):
            create_idea(db, 1, "   ")


class TestRead:
    def test_get_own_idea(self, db):
        idea = create_idea(db, 1, "hello")
        assert get_idea(db, 1, idea.id).id == idea.id

    def test_get_other_chats_idea_returns_none(self, db):
        idea = create_idea(db, 7, "private")
        assert get_idea(db, 1, idea.id) is None

    def test_list_open_first_newest_first(self, db):
        older = create_idea(db, 1, "older")
        _age(older, 0)
        newer = create_idea(db, 1, "newer")
        _age(newer, 1)
        done = create_idea(db, 1, "finished")
        _age(done, 2)
        toggle_idea(db, 1, done.id)
        # done is oldest but must sort after open ideas
        assert [i.content for i in list_ideas(db, 1)] == ["newer", "older", "finished"]

    def test_list_filters_by_status(self, db):
        idea = create_idea(db, 1, "done one")
        toggle_idea(db, 1, idea.id)
        create_idea(db, 1, "open one")
        assert [i.content for i in list_ideas(db, 1, status=OPEN)] == ["open one"]
        assert [i.content for i in list_ideas(db, 1, status=DONE)] == ["done one"]

    def test_list_scoped_to_chat(self, db):
        create_idea(db, 1, "mine")
        create_idea(db, 2, "theirs")
        assert [i.content for i in list_ideas(db, 1)] == ["mine"]


class TestTags:
    def test_extracts_tags_from_content(self, db):
        idea = create_idea(db, 1, "Build a bot #project #study")
        assert idea.tags == ["project", "study"]

    def test_re_extracts_on_content_edit(self, db):
        idea = create_idea(db, 1, "old #project")
        updated = update_idea(db, 1, idea.id, content="new #study #project")
        assert updated.tags == ["project", "study"]

    def test_manual_tags_survive_content_edit(self, db):
        idea = create_idea(db, 1, "photo idea")
        set_tags(db, 1, idea.id, ["project"])
        updated = update_idea(db, 1, idea.id, content="edited text #study")
        # Merge, not wipe: the manual tag stays and the new hashtag is added.
        assert updated.tags == ["project", "study"]

    def test_content_edit_merge_keeps_old_hashtag_tags(self, db):
        idea = create_idea(db, 1, "old #project")
        updated = update_idea(db, 1, idea.id, content="new text without tags")
        assert updated.tags == ["project"]

    def test_set_tags_manual_override(self, db):
        idea = create_idea(db, 1, "photo idea")
        tagged = set_tags(db, 1, idea.id, ["#side_project", "study"])
        assert tagged.tags == ["side_project", "study"]

    def test_set_tags_clears_with_empty(self, db):
        idea = create_idea(db, 1, "tagged #project")
        set_tags(db, 1, idea.id, [])
        assert get_idea(db, 1, idea.id).tags == []

    def test_set_tags_missing_returns_none(self, db):
        assert set_tags(db, 1, 999, ["x"]) is None

    def test_list_filters_by_tag(self, db):
        create_idea(db, 1, "bot idea #project")
        create_idea(db, 1, "study plan #study")
        tagged = [i.content for i in list_ideas(db, 1, tag="project")]
        assert tagged == ["bot idea #project"]

    def test_list_tag_filter_is_case_insensitive(self, db):
        create_idea(db, 1, "bot idea #Project")
        assert [i.content for i in list_ideas(db, 1, tag="PROJECT")] == ["bot idea #Project"]

    def test_list_tag_keeps_open_first_ordering(self, db):
        done = create_idea(db, 1, "finished #project")
        toggle_idea(db, 1, done.id)
        create_idea(db, 1, "fresh #project")
        assert [i.content for i in list_ideas(db, 1, tag="project")] == [
            "fresh #project",
            "finished #project",
        ]

    def test_list_tag_unknown_returns_empty(self, db):
        create_idea(db, 1, "no tags here")
        assert list_ideas(db, 1, tag="missing") == []

    def test_list_tag_normalizes_uppercase(self, db):
        create_idea(db, 1, "bot idea #Project")
        assert [i.content for i in list_ideas(db, 1, tag="#PROJECT")] == ["bot idea #Project"]

    def test_count_open(self, db):
        idea = create_idea(db, 1, "a")
        create_idea(db, 1, "b")
        toggle_idea(db, 1, idea.id)
        assert count_open(db, 1) == 1
        assert count_open(db, 2) == 0


class TestFolders:
    def test_create_with_folder(self, db):
        idea = create_idea(db, 1, "a", folder="Projects / App-Ideas")
        assert idea.folder == "projects/app-ideas"

    def test_create_without_folder_is_inbox(self, db):
        idea = create_idea(db, 1, "a")
        assert idea.folder == ""

    def test_set_folder_normalizes_and_moves(self, db):
        idea = create_idea(db, 1, "a")
        moved = set_folder(db, 1, idea.id, "Study/DBMS")
        assert moved.folder == "study/dbms"

    def test_set_folder_empty_returns_to_inbox(self, db):
        idea = create_idea(db, 1, "a", folder="projects")
        set_folder(db, 1, idea.id, "")
        assert get_idea(db, 1, idea.id).folder == ""

    def test_set_folder_missing_returns_none(self, db):
        assert set_folder(db, 1, 999, "x") is None

    def test_list_filters_by_folder_exactly(self, db):
        create_idea(db, 1, "inbox idea")
        create_idea(db, 1, "filed idea", folder="projects")
        create_idea(db, 1, "nested idea", folder="projects/app-ideas")
        assert [i.content for i in list_ideas(db, 1, folder="projects")] == ["filed idea"]
        assert [i.content for i in list_ideas(db, 1, folder="projects/app-ideas")] == [
            "nested idea"
        ]

    def test_list_inbox_filter(self, db):
        create_idea(db, 1, "inbox idea")
        create_idea(db, 1, "filed idea", folder="projects")
        assert [i.content for i in list_ideas(db, 1, folder="")] == ["inbox idea"]

    def test_folder_filter_normalizes(self, db):
        create_idea(db, 1, "filed", folder="Projects/App")
        assert [i.content for i in list_ideas(db, 1, folder="projects/app")] == ["filed"]

    def test_folder_filter_is_scoped_to_chat(self, db):
        create_idea(db, 1, "mine", folder="projects")
        create_idea(db, 2, "theirs", folder="projects")
        assert [i.content for i in list_ideas(db, 1, folder="projects")] == ["mine"]

    def test_folder_summary_counts_open_and_done(self, db):
        done = create_idea(db, 1, "finished", folder="projects")
        toggle_idea(db, 1, done.id)
        create_idea(db, 1, "fresh", folder="projects")
        create_idea(db, 1, "nested", folder="projects/app-ideas")
        create_idea(db, 1, "unfiled")
        assert folder_summary(db, 1) == {
            "projects": (1, 1),
            "projects/app-ideas": (1, 0),
        }

    def test_folder_summary_sorted_and_chat_scoped(self, db):
        create_idea(db, 2, "theirs", folder="zzz")
        create_idea(db, 1, "mine", folder="aaa")
        assert folder_summary(db, 1) == {"aaa": (1, 0)}

    def test_count_inbox_open(self, db):
        create_idea(db, 1, "open inbox")
        done = create_idea(db, 1, "done inbox")
        toggle_idea(db, 1, done.id)
        create_idea(db, 1, "filed", folder="projects")
        assert count_inbox_open(db, 1) == 1
        assert count_inbox_open(db, 2) == 0

    def test_content_edit_keeps_folder(self, db):
        idea = create_idea(db, 1, "a", folder="projects")
        updated = update_idea(db, 1, idea.id, content="b")
        assert updated.folder == "projects"


class TestUpdate:
    def test_update_content(self, db):
        idea = create_idea(db, 1, "old")
        updated = update_idea(db, 1, idea.id, content="new text")
        assert updated.content == "new text"
        assert updated.status == OPEN  # untouched

    def test_update_status(self, db):
        idea = create_idea(db, 1, "old")
        updated = update_idea(db, 1, idea.id, status=DONE)
        assert updated.status == DONE

    def test_update_empty_content_raises(self, db):
        idea = create_idea(db, 1, "old")
        with pytest.raises(ValueError, match="cannot be empty"):
            update_idea(db, 1, idea.id, content="   ")

    def test_update_bad_status_raises(self, db):
        idea = create_idea(db, 1, "old")
        with pytest.raises(ValueError, match="Status"):
            update_idea(db, 1, idea.id, status="maybe")

    def test_update_missing_returns_none(self, db):
        assert update_idea(db, 1, 999, content="x") is None

    def test_toggle_roundtrip(self, db):
        idea = create_idea(db, 1, "flip")
        assert toggle_idea(db, 1, idea.id).status == DONE
        assert toggle_idea(db, 1, idea.id).status == OPEN

    def test_toggle_missing_returns_none(self, db):
        assert toggle_idea(db, 1, 999) is None


class TestDelete:
    def test_delete(self, db):
        idea = create_idea(db, 1, "gone")
        assert delete_idea(db, 1, idea.id) is True
        assert get_idea(db, 1, idea.id) is None

    def test_delete_missing_returns_false(self, db):
        assert delete_idea(db, 1, 999) is False

    def test_delete_scoped_to_chat(self, db):
        idea = create_idea(db, 2, "theirs")
        assert delete_idea(db, 1, idea.id) is False
        assert get_idea(db, 2, idea.id) is not None
