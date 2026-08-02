import asyncio
from types import SimpleNamespace

from agents import explainer
from logic.attendance import AttendanceSnapshot, RiskTier


def snap(tier, pct, present, total, bunk=0, recover=0, cliff=0):
    return AttendanceSnapshot(
        present=present,
        total=total,
        target=75.0,
        percentage=pct,
        tier=tier,
        bunk_allowance=bunk,
        recovery_classes=recover,
        recovery_if_skip_next=cliff,
    )


class FakeLLM:
    def __init__(self, text="Attend it — you're at risk."):
        self.text = text
        self.captured = None

    async def ainvoke(self, messages):
        self.captured = messages
        return SimpleNamespace(content=self.text)


class RaisingLLM:
    async def ainvoke(self, messages):
        raise RuntimeError("rate limited")


class TestTemplateExplanation:
    def test_safe(self):
        text = explainer.template_explanation("DSA", snap(RiskTier.SAFE, 90.0, 36, 40, bunk=8))
        assert "90.0%" in text and "skip up to 8" in text

    def test_warning(self):
        text = explainer.template_explanation("DBMS", snap(RiskTier.WARNING, 75.0, 30, 40, bunk=0))
        assert "WARNING" in text and "at most 0" in text

    def test_critical_cliff(self):
        text = explainer.template_explanation(
            "Networks", snap(RiskTier.CRITICAL, 50.0, 20, 40, recover=40, cliff=43)
        )
        assert "43 straight classes" in text and "attend the next class" in text

    def test_critical_no_cliff(self):
        text = explainer.template_explanation(
            "Japanese", snap(RiskTier.CRITICAL, 75.0, 15, 20, recover=5, cliff=9)
        )
        assert "9 straight classes" in text


class TestBuildFacts:
    def test_includes_only_computed_numbers(self):
        facts = explainer.build_facts(
            "DBMS", snap(RiskTier.WARNING, 75.0, 30, 40, bunk=0, recover=0, cliff=3)
        )
        assert "DBMS" in facts
        assert "75.0%" in facts
        assert "skip the next class: 3" in facts


class TestExplainAttendance:
    def test_uses_llm_response(self):
        llm = FakeLLM("Attend it.")
        out = asyncio.run(explainer.explain_attendance("DBMS", snap(RiskTier.WARNING, 75.0, 30, 40), llm=llm))
        assert out == "Attend it."
        human_text = llm.captured[1][1]  # ("human", text)
        assert "DBMS" in human_text and "75.0%" in human_text and "WARNING" in human_text

    def test_falls_back_to_template_without_key(self, monkeypatch):
        monkeypatch.setattr(explainer.settings, "GROQ_API_KEY", None)
        out = asyncio.run(explainer.explain_attendance("DSA", snap(RiskTier.SAFE, 90.0, 36, 40, bunk=8)))
        assert "90.0%" in out
        assert "skip up to 8" in out

    def test_falls_back_to_template_on_llm_error(self):
        out = asyncio.run(
            explainer.explain_attendance(
                "DBMS", snap(RiskTier.WARNING, 75.0, 30, 40), llm=RaisingLLM()
            )
        )
        assert "WARNING" in out
        assert "at most 0" in out
