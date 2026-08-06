"""Pure tag-logic tests (logic/tags.py) — extraction and normalization."""

from logic.tags import extract_tags, normalize_tag, normalize_tags


class TestExtractTags:
    def test_plain_hashtags(self):
        assert extract_tags("build a bot #project #study") == ("project", "study")

    def test_case_normalized_and_sorted(self):
        assert extract_tags("#Study #project #STUDY") == ("project", "study")

    def test_strips_trailing_punctuation(self):
        assert extract_tags("#project, and #study!") == ("project", "study")

    def test_underscores_and_hyphens_kept(self):
        assert extract_tags("#side_project and #habit-tracker") == ("habit-tracker", "side_project")

    def test_no_tags(self):
        assert extract_tags("just a thought") == ()

    def test_empty(self):
        assert extract_tags("") == ()

    def test_hashtag_with_leading_hash_only(self):
        assert extract_tags("# ") == ()

    def test_skips_url_fragments(self):
        # '#docs' in a URL is a fragment, not a tag.
        assert extract_tags("check https://site.com/#docs and #project") == ("project",)
        assert extract_tags("https://x.com/?a=1#section") == ()
        assert extract_tags("https://x.com/?a=#section") == ()

    def test_skips_mid_word_hash(self):
        assert extract_tags("no mid#word tags") == ()


class TestNormalize:
    def test_normalize_tag(self):
        assert normalize_tag("#Project") == "project"
        assert normalize_tag("  study  ") == "study"
        assert normalize_tag("") is None
        assert normalize_tag("###") is None

    def test_normalize_strips_trailing_punctuation(self):
        assert normalize_tag("#project,") == "project"
        assert normalize_tag("study!") == "study"

    def test_normalize_tags_dedupes_and_sorts(self):
        assert normalize_tags(["#b", "A", "b", "#a"]) == ("a", "b")

    def test_normalize_tags_drops_empties(self):
        assert normalize_tags(["#", "  ", "ok"]) == ("ok",)
