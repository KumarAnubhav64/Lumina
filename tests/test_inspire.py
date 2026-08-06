"""Brainstorm agent tests (agents/inspire.py).

The LLM path is exercised with an injectable fake (via asyncio.run — the
project's convention, see test_handlers_commands.py); the deterministic
scaffold (the no-GROQ_API_KEY path) is tested directly.
"""

import asyncio

from agents import inspire as mod
from models.idea import Idea


def _idea(idea_id, content, status="open", tags=None):
    return Idea(id=idea_id, chat_id=1, content=content, status=status, tags=tags or [])


class _FakeLLM:
    def __init__(self, content="fake brainstorm", exc=None):
        self.content = content
        self.exc = exc

    async def ainvoke(self, messages):
        if self.exc:
            raise self.exc
        return type("R", (), {"content": self.content})()


class TestRenderIdeas:
    def test_preview_uses_first_line(self):
        text = mod.render_ideas([_idea(5, "line one\nline two")])
        assert "#5 open: line one" in text

    def test_photo_idea_preview(self):
        text = mod.render_ideas([_idea(3, "", "open")])
        assert "#3 open: (photo)" in text

    def test_long_preview_truncated(self):
        text = mod.render_ideas([_idea(1, "x" * 100)])
        assert "…" in text

    def test_tags_shown(self):
        text = mod.render_ideas([_idea(5, "blog", tags=["project", "study"])])
        assert "[project, study]" in text


class TestBuildHuman:
    def test_topic(self):
        assert "TOPIC: app ideas" in mod.build_human([], "app ideas")

    def test_ideas(self):
        human = mod.build_human([_idea(5, "write a blog")], None)
        assert "#5" in human and "5-minute" in human

    def test_tag(self):
        human = mod.build_human([_idea(5, "write a blog")], None, tag="project")
        assert "TAG: #project" in human
        assert "5-minute" in human

    def test_tag_beats_ideas_default(self):
        # A tag implies chunking even when ideas are present.
        human = mod.build_human([_idea(5, "x")], None, tag="study")
        assert "TAG: #study" in human
        assert "related ideas" not in human

    def test_neither(self):
        assert "No ideas are saved yet" in mod.build_human([], None)


class TestTemplate:
    def test_contains_scaffold_intro(self):
        text = mod.template_inspire([], None)
        assert "GROQ_API_KEY" in text
        assert "No ideas yet" in text

    def test_chunks_open_ideas(self):
        ideas = [_idea(5, "write a blog"), _idea(6, "learn SQL")]
        text = mod.template_inspire(ideas, None)
        assert "#5 write a blog" in text
        assert "#6 learn SQL" in text
        assert "5-minute action" in text

    def test_skips_done_ideas(self):
        ideas = [_idea(5, "write a blog", "done")]
        text = mod.template_inspire(ideas, None)
        assert "#5" not in text
        assert "No ideas yet" in text

    def test_topic_prompts(self):
        text = mod.template_inspire([], "study hacks")
        assert "Topic: study hacks" in text
        assert "5 minutes" in text


class TestInspire:
    def test_uses_llm_when_available(self):
        fake = _FakeLLM("## 🧩 Small steps\n- #5 start")
        out = asyncio.run(mod.inspire([_idea(5, "blog")], None, llm=fake))
        assert out == "## 🧩 Small steps\n- #5 start"

    def test_falls_back_when_llm_raises(self):
        fake = _FakeLLM(exc=RuntimeError("rate limit"))
        out = asyncio.run(mod.inspire([_idea(5, "blog")], None, llm=fake))
        assert "GROQ_API_KEY" in out  # the deterministic scaffold

    def test_handles_topic(self):
        fake = _FakeLLM("fresh ideas")
        out = asyncio.run(mod.inspire([], "side projects", llm=fake))
        assert out == "fresh ideas"

    def test_handles_tag(self):
        fake = _FakeLLM("chunked by tag")
        out = asyncio.run(mod.inspire([_idea(5, "blog")], None, tag="project", llm=fake))
        assert out == "chunked by tag"
