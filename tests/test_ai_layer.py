"""The AI layer with a fake provider: schema handling, orchestration, evidence location."""

import json

import pytest

from siris.engine import run_review
from siris.llm import provider as prov
from siris.llm.reviewers import AIReview, FastReview, SeniorReview
from siris.llm.vision import VSheet
from siris.model import Review, ReviewSettings


def test_strict_schema_is_self_contained():
    s = prov.strict_schema(AIReview)
    txt = str(s)
    assert "$ref" not in txt and "$defs" not in txt
    item = s["properties"]["findings"]["items"]
    assert item["additionalProperties"] is False
    assert set(item["required"]) == set(item["properties"])


def test_strict_schema_keeps_a_field_literally_named_title():
    """Regression test: a naive filter that strips every "title" key (to drop pydantic's own
    cosmetic title metadata) also deletes a *field* named "title" from `properties`, since that
    field's dict entry happens to use the same key. AIFinding.title must survive."""
    s = prov.strict_schema(AIReview)
    item = s["properties"]["findings"]["items"]
    assert "title" in item["properties"]
    assert item["properties"]["title"]["type"] == "string"
    assert "title" in item["required"]
    # Pydantic's own cosmetic title metadata should still be gone (no leftover schema noise).
    assert "title" not in s
    assert "title" not in item


def test_parse_salvages_findings_around_one_bad_item():
    """A small local model asked for many findings at once occasionally drops a
    required field on just one of them. That shouldn't cost every other finding
    it got right."""
    good_finding = {**FINDING, "title": "Good finding"}
    broken_finding = {k: v for k, v in FINDING.items() if k != "title"}  # missing "title"
    text = json.dumps({"summary": "s", "top_priorities": [], "findings": [good_finding, broken_finding]})

    out = prov._parse(text, FastReview)

    assert [f.title for f in out.findings] == ["Good finding"]


def test_parse_raises_when_nothing_can_be_salvaged():
    text = json.dumps({"summary": "s", "top_priorities": [], "findings": [{"title": "only"}]})  # missing every other field

    with pytest.raises(prov.LLMError, match="does not match the expected schema"):
        prov._parse(text, FastReview)


def test_parse_raises_when_the_problem_isnt_a_finding_item():
    good_finding = {**FINDING, "title": "Good finding"}
    text = json.dumps({"top_priorities": [], "findings": [good_finding]})  # "summary" missing, not a findings problem

    with pytest.raises(prov.LLMError, match="does not match the expected schema"):
        prov._parse(text, FastReview)


def test_parse_truncates_a_repetition_loop_past_the_findings_cap():
    from siris.llm.reviewers import MAX_FINDINGS_PER_CALL

    findings = [{**FINDING, "title": f"Finding {i}"} for i in range(MAX_FINDINGS_PER_CALL + 5)]
    text = json.dumps({"summary": "s", "top_priorities": [], "findings": findings})

    out = prov._parse(text, FastReview)

    assert len(out.findings) == MAX_FINDINGS_PER_CALL
    assert out.findings[0].title == "Finding 0"


FINDING = {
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


class FakeProvider(prov.Provider):
    name = "fake"
    model = "fake-1"

    def __init__(self, name="fake", parallel_ok=True):
        super().__init__()
        self.name = name
        self.parallel_ok = parallel_ok
        self.calls = []

    def available(self):
        return True

    def generate(self, system, parts, schema, label="AI call"):
        self.calls.append((system, parts, schema))
        self.stats.append(prov.CallStat(label, 1.0, 100, 10))
        if schema is FastReview:
            return FastReview(summary="Fast summary.", top_priorities=["ST-001 cover"], findings=[FINDING])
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
    monkeypatch.setenv("SIRIS_AI_MODE", "full")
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


def test_fast_mode_is_one_call_with_one_image_per_sheet(monkeypatch, sample_files):
    fake = FakeProvider(name="ollama", parallel_ok=False)  # auto mode -> fast for local models
    monkeypatch.setattr("siris.engine.get_provider", lambda s=None: fake)
    r = run_review(Review(id="f", created="now", settings=ReviewSettings(use_ai=True)), sample_files)

    assert [c[2] for c in fake.calls] == [FastReview]
    images = [p for p in fake.calls[0][1] if p.png]
    assert len(images) == 2  # two sheets, no zoomed tiles
    assert [f.id for f in r.findings if f.origin == "ai"] == ["AI-001"]
    assert r.summary.startswith("Fast summary.")
    assert "fast mode" in r.ai_status and "Combined reviewer 1s" in r.ai_status
    assert r.ai_calls[0]["label"] == "Combined reviewer"


def test_full_mode_runs_sequentially_on_a_local_gpu(monkeypatch, sample_files):
    monkeypatch.setenv("SIRIS_AI_MODE", "full")
    fake = FakeProvider(name="ollama", parallel_ok=False)
    monkeypatch.setattr("siris.engine.get_provider", lambda s=None: fake)
    monkeypatch.setattr("siris.llm.reviewers.ThreadPoolExecutor", None)  # would raise if used
    run_review(Review(id="s", created="now", settings=ReviewSettings(use_ai=True)), sample_files)
    assert [c[2] for c in fake.calls] == [AIReview, AIReview, AIReview, SeniorReview]


def test_ollama_request_and_stats(monkeypatch):
    import httpx

    from siris.config import get_settings

    seen = {}

    def handler(req):
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        seen.update(__import__("json").loads(req.content))
        return httpx.Response(200, json={
            "message": {"role": "assistant", "content": '{"findings": []}'},
            "prompt_eval_count": 1234, "eval_count": 56,
        })

    monkeypatch.setenv("SIRIS_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("SIRIS_OLLAMA_URL", "http://ollama.test:11434")
    get_settings.cache_clear()
    monkeypatch.setattr(prov, "_ollama_transport", httpx.MockTransport(handler))
    p = prov.get_provider()
    assert p.available() and p.model == "qwen3.5:9b"
    out = p.generate("sys", [prov.Part(text="hi"), prov.Part(png=b"png")], AIReview, label="Test call")
    assert out.findings == []
    assert seen["model"] == "qwen3.5:9b" and seen["think"] is False
    assert seen["options"]["num_ctx"] == 16384 and seen["keep_alive"] == "30m"
    assert seen["messages"][1]["images"] and seen["format"]["type"] == "object"
    st = p.stats[0]
    assert (st.label, st.input_tokens, st.output_tokens, st.ok) == ("Test call", 1234, 56, True)


def test_ollama_http_error_is_reported(monkeypatch):
    import httpx

    from siris.config import get_settings

    monkeypatch.setenv("SIRIS_LLM_PROVIDER", "ollama")
    get_settings.cache_clear()
    monkeypatch.setattr(prov, "_ollama_transport", httpx.MockTransport(lambda req: httpx.Response(404, text='model "qwen3.5:9b" not found')))
    p = prov.get_provider()
    import pytest

    with pytest.raises(prov.LLMError, match="not found"):
        p.generate("sys", [prov.Part(text="hi")], AIReview)
    assert p.stats[0].ok is False
