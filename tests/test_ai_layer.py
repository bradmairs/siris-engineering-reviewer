"""The AI layer with a fake provider: schema handling, orchestration, evidence location."""

from siris.engine import run_review
from siris.llm import provider as prov
from siris.llm.reviewers import AIReview, SeniorReview
from siris.llm.vision import VSheet
from siris.model import Review, ReviewSettings


def test_strict_schema_is_self_contained():
    s = prov.strict_schema(AIReview)
    txt = str(s)
    assert "$ref" not in txt and "$defs" not in txt
    item = s["properties"]["findings"]["items"]
    assert item["additionalProperties"] is False
    assert set(item["required"]) == set(item["properties"])


class FakeProvider(prov.Provider):
    name = "fake"
    model = "fake-1"

    def __init__(self):
        self.calls = []

    def available(self):
        return True

    def generate(self, system, parts, schema):
        self.calls.append((system, parts, schema))
        if schema is AIReview:
            return AIReview.model_validate(
                {
                    "findings": [
                        {
                            "title": "Headwall detail reference unclear",
                            "subject": "HW1",
                            "severity": "check",
                            "category": "drafting",
                            "summary": "Note 3 refers to a headwall detail on a drawing not in the set.",
                            "evidence": [{"sheet": "C-201", "quote": "REFER DETAIL 7 ON DWG C-501 FOR HEADWALL."}],
                            "reasoning": "r",
                            "requirement": "Engineering judgement",
                            "confidence": "medium",
                            "action": "a",
                        }
                    ]
                }
            )
        if schema is SeniorReview:
            return SeniorReview(summary="Fix the cover at SWP4 first.", top_priorities=["ST-001 cover"], duplicate_ai_findings=["AI-002", "AI-003"])
        if schema is VSheet:
            return VSheet(drawing_number=None, sheet_kind="plan", structures=[], pipes=[])
        raise AssertionError(schema)


def test_ai_review_merges_and_locates(monkeypatch, sample_files):
    fake = FakeProvider()
    monkeypatch.setattr("siris.engine.get_provider", lambda s=None: fake)
    r = run_review(Review(id="ai", created="now", settings=ReviewSettings(use_ai=True)), sample_files)

    ai = [f for f in r.findings if f.origin == "ai"]
    # three specialists each returned the same finding; the senior marked two as duplicates
    assert [f.id for f in ai] == ["AI-001"]
    ev = ai[0].evidence[0]
    assert ev.sheet == "C-201" and ev.bbox is not None  # quote found on the drawing
    assert r.summary.startswith("Fix the cover")
    assert "fake" in r.ai_status

    specialist_calls = [c for c in fake.calls if c[2] is AIReview]
    assert len(specialist_calls) == 3
    # the shared context is identical across specialists (so it can be prompt-cached)
    ctx0 = specialist_calls[0][1][:-1]
    assert all(c[1][:-1] == ctx0 for c in specialist_calls)
    assert ctx0[-1].cache_after
    assert any(p.png for p in ctx0)


def test_ai_skipped_when_unavailable(sample_files):
    r = run_review(Review(id="x", created="now", settings=ReviewSettings(use_ai=True)), sample_files)
    assert all(f.origin == "deterministic" for f in r.findings)
    assert "skipped" in (r.ai_status or "")
