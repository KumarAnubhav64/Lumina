"""Folder-path logic tests (logic/folders.py — the Brain's Obsidian-style tree)."""

from logic.folders import build_tree, folder_segments, is_inside, normalize_folder


class TestNormalize:
    def test_basic(self):
        assert normalize_folder("projects") == "projects"

    def test_nested(self):
        assert normalize_folder("projects/app-ideas") == "projects/app-ideas"

    def test_case_and_whitespace(self):
        assert normalize_folder(" Projects / App-Ideas / ") == "projects/app-ideas"

    def test_slashes_collapse_and_trim(self):
        assert normalize_folder("//study//dbms//") == "study/dbms"
        assert normalize_folder("/") is None

    def test_empty_and_none(self):
        assert normalize_folder("") is None
        assert normalize_folder("   ") is None
        assert normalize_folder(None) is None

    def test_spaces_inside_names_kept(self):
        # Obsidian folder names can contain spaces.
        assert normalize_folder("study notes") == "study notes"

    def test_drops_dot_and_dotdot_segments(self):
        # A folder path becomes a directory in the vault ZIP — '..' must
        # never be able to escape it on unzip.
        assert normalize_folder("a/../b") == "a/b"
        assert normalize_folder("a/./b") == "a/b"
        assert normalize_folder("../escape") == "escape"
        assert normalize_folder("..") is None

    def test_segments(self):
        assert folder_segments("projects/app-ideas") == ("projects", "app-ideas")
        assert folder_segments("") == ()


class TestIsInside:
    def test_nested(self):
        assert is_inside("projects/app-ideas", "projects")
        assert is_inside("projects", "projects")

    def test_sibling_prefix_not_nested(self):
        assert not is_inside("projects2/x", "projects")
        assert not is_inside("a/b", "a/c")


class TestBuildTree:
    def test_empty(self):
        assert build_tree({}) == []

    def test_flat_sorted(self):
        tree = build_tree({"study": (2, 1), "projects": (1, 0)})
        assert tree == [
            ("projects", 1, 0, []),
            ("study", 2, 1, []),
        ]

    def test_nested_rolls_up_counts(self):
        counts = {
            "projects": (1, 0),
            "projects/app-ideas": (2, 1),
            "projects/app-ideas/pomodoro": (3, 0),
        }
        tree = build_tree(counts)
        assert len(tree) == 1
        name, open_count, done_count, children = tree[0]
        assert (name, open_count, done_count) == ("projects", 6, 1)
        # Nested under projects: app-ideas rolls up its subtree too.
        assert len(children) == 1
        child_name, child_open, child_done, grandkids = children[0]
        assert (child_name, child_open, child_done) == ("app-ideas", 5, 1)
        assert grandkids == [("pomodoro", 3, 0, [])]

    def test_siblings_keep_order(self):
        counts = {
            "b/z": (1, 0),
            "a": (1, 0),
            "b": (1, 0),
        }
        names = [node[0] for node in build_tree(counts)]
        assert names == ["a", "b"]
        assert [child[0] for child in build_tree(counts)[1][3]] == ["z"]
