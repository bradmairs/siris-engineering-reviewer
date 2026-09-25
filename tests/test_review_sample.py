"""End-to-end on the synthetic drawing set: every planted error must be found,
and nothing we know to be correct should be flagged."""

import pytest

from siris.engine import run_review
from siris.extraction.builder import build_project
from siris.model import Review, ReviewSettings, Severity
from siris.report.html import render_html
from siris.report.markup import build_markup


@pytest.fixture(scope="module")
def review(sample_files):
    r = Review(id="t", created="now", settings=ReviewSettings(use_ai=False))
    r.project.name = "Sample"
    return run_review(r, sample_files)


def has(review, check, subject_part, severity=None):
    return any(
        f.check == check and subject_part in f.subject and (severity is None or f.severity == severity) for f in review.findings
    )


def test_extracts_network(sample_files):
    project, _ = build_project(sample_files)
    net = project.network
    assert set(net.structures) == {"SWP1", "SWP2", "SWP3", "SWP4", "HW1", "SWP6"}
    assert {(p.from_id, p.to_id) for p in net.pipes} == {
        ("SWP1", "SWP2"), ("SWP2", "SWP3"), ("SWP3", "SWP4"), ("SWP4", "HW1"), ("SWP6", "SWP3"),
    }
    s3 = net.structures["SWP3"]
    assert s3.surface_level == 104.90 and s3.invert_out == 103.25
    p = net.pipe_between("SWP2", "SWP3")
    assert (p.diameter_mm, p.material, p.pipe_class, p.length_m, p.us_invert, p.ds_invert) == (450, "RCP", "2", 60.0, 103.80, 103.32)
    assert p.design_flow_m3s == pytest.approx(0.16)
    assert [sh.kind for sh in project.sheets] == ["plan", "long_section"]
    assert [sh.number for sh in project.sheets] == ["C-201", "C-301"]
    assert all(sh.revision == "B" for sh in project.sheets)
    assert project.extraction_warnings == []


def test_planted_errors_found(review):
    assert has(review, "drafting.level_mismatch", "SWP3", Severity.major)
    assert has(review, "drafting.pipe_mismatch", "SWP4 → HW1")  # DN600 vs DN525
    assert has(review, "drafting.pipe_mismatch", "SWP2 → SWP3")  # grade 0.6 vs 0.8
    assert has(review, "arithmetic.grade", "SWP2 → SWP3")
    assert has(review, "arithmetic.length", "SWP4 → HW1")
    assert has(review, "arithmetic.depth", "SWP2")
    assert has(review, "civil.diameter_reduction", "SWP3")
    assert has(review, "civil.structure_drop", "SWP2")  # obvert
    assert has(review, "standards.pipe_length", "SWP3 → SWP4")
    assert has(review, "standards.cover", "SWP3 → SWP4", Severity.critical)
    assert has(review, "hydraulic.capacity", "SWP3 → SWP4", Severity.critical)
    assert has(review, "hydraulic.velocity", "SWP6 → SWP3")
    assert has(review, "standards.grade_limits", "SWP6 → SWP3")
    assert has(review, "hydraulic.capacity", "SWP1 → SWP2", Severity.optimisation)
    assert has(review, "optimisation.excess_depth", "SWP6", Severity.optimisation)
    assert has(review, "drafting.references", "Detail 3")
    assert has(review, "drafting.references", "Detail 7/C-501")


def test_no_false_positives(review):
    # exactly 0.50% must not be "below 0.5% minimum"
    assert not has(review, "standards.grade_limits", "SWP3 → SWP4")
    # a headwall is where the pipe daylights: no cover check there
    assert not any(f.check == "standards.cover" and "downstream end" in f.subject and "HW1" in f.subject for f in review.findings)
    assert not has(review, "civil.flow_direction", "")
    assert not has(review, "drafting.connectivity", "")
    assert not has(review, "drafting.duplicate_id", "")


def test_findings_are_traceable(review):
    ids = [f.id for f in review.findings]
    assert len(ids) == len(set(ids))
    for f in review.findings:
        assert f.fingerprint
        if f.category in ("standards",):
            assert f.requirement is not None and f.requirement.document
        if f.check.startswith(("standards.", "hydraulic.", "civil.", "arithmetic.", "drafting.level", "drafting.pipe")):
            assert f.evidence, f.id
            assert any(e.bbox for e in f.evidence), f.id


def test_severity_ordering(review):
    order = [s for s in Severity]
    ranks = [order.index(f.severity) for f in review.findings]
    assert ranks == sorted(ranks)


def test_dispositions_survive_rerun(sample_files, review):
    target = next(f for f in review.findings if f.check == "drafting.references")
    rs = ReviewSettings(use_ai=False, dispositions={target.fingerprint: {"status": "dismissed", "note": "on std drawing"}})
    r2 = run_review(Review(id="t2", created="now", settings=rs), sample_files)
    f2 = next(f for f in r2.findings if f.fingerprint == target.fingerprint)
    assert f2.disposition == "dismissed" and f2.disposition_note == "on std drawing"
    assert r2.counts()[target.severity.value] == review.counts()[target.severity.value] - 1


def test_location_override_changes_cover_rule(sample_files):
    rs = ReviewSettings(use_ai=False, pipe_overrides={"SWP3-SWP4": {"location": "easement"}})
    r = run_review(Review(id="t3", created="now", settings=rs), sample_files)
    f = next(f for f in r.findings if f.check == "standards.cover" and "SWP3 → SWP4" in f.subject)
    assert f.requirement.value == 0.45


def test_reports_render(review, sample_files):
    html = render_html(review)
    assert "Insufficient cover" in html and "rule unverified" in html
    pdf = build_markup(review, sample_files)
    assert pdf.startswith(b"%PDF")
