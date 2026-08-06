"""Display-formatting helpers (bot/formatting.py).

The bot's chat output passes through these: clean_agent_text strips markdown
syntax the LLM leaks (the '# and * overload'), and bar() turns percentages
into one-glance text charts — both for an ADHD-scannable chat.
"""

from bot.formatting import bar, clean_agent_text


class TestBar:
    def test_full_and_empty(self):
        assert bar(100) == "█" * 10
        assert bar(0) == "░" * 10

    def test_rounds_filled_width(self):
        assert bar(50) == "█" * 5 + "░" * 5
        assert bar(90) == "█" * 9 + "░" * 1
        assert bar(78) == "█" * 8 + "░" * 2

    def test_clamped_out_of_range(self):
        assert bar(200) == "█" * 10
        assert bar(-5) == "░" * 10

    def test_custom_width(self):
        assert bar(50, width=4) == "██░░"


class TestCleanAgentText:
    def test_plain_text_passes_through(self):
        assert clean_agent_text("Attend it — you're at the line.") == (
            "Attend it — you're at the line."
        )

    def test_headings_become_plain_lines(self):
        assert clean_agent_text("## 🧩 Small steps") == "🧩 Small steps"
        assert clean_agent_text("### 1. First") == "1. First"

    def test_bullets_become_dot_bullets(self):
        assert clean_agent_text("- #5 start") == "• #5 start"
        assert clean_agent_text("* item") == "• item"
        assert clean_agent_text("+ also") == "• also"

    def test_bold_italic_code_stripped(self):
        assert clean_agent_text("**plan** now") == "plan now"
        assert clean_agent_text("__plan__ now") == "plan now"
        assert clean_agent_text("a *word* here") == "a word here"
        assert clean_agent_text("a _word_ here") == "a word here"
        assert clean_agent_text("try `/today` first") == "try /today first"

    def test_mixed_markdown_cleaned_in_order(self):
        text = "## 🧩 Small steps\n- **#5** write the title\n- `#6` open the doc"
        expected = "🧩 Small steps\n• #5 write the title\n• #6 open the doc"
        assert clean_agent_text(text) == expected

    def test_links_kept_readable(self):
        assert clean_agent_text("[docs](https://x.io)") == "docs (https://x.io)"

    def test_quotes_kept_as_text(self):
        assert clean_agent_text("> note to self") == "note to self"

    def test_hashtags_and_idea_ids_are_not_headings(self):
        # '#5' has no space after the # — it's an idea id, not a heading.
        assert clean_agent_text("#5 start") == "#5 start"
        assert clean_agent_text("#project") == "#project"

    def test_word_internal_symbols_untouched(self):
        # '1*5' and 'recovery_if_skip_next' are words, not emphasis.
        assert clean_agent_text("1*5 = 5") == "1*5 = 5"
        assert clean_agent_text("need recovery_if_skip_next straight") == (
            "need recovery_if_skip_next straight"
        )

    def test_idempotent(self):
        dirty = "## Head\n- **bold** item\n\n`code`"
        once = clean_agent_text(dirty)
        assert clean_agent_text(once) == once

    def test_empty_and_blank_lines(self):
        assert clean_agent_text("") == ""
        assert clean_agent_text("   ") == ""
        assert clean_agent_text("a\n\nb") == "a\n\nb"
