"""Cover between structures, and comparing a review with an earlier revision."""

import pytest
from fastapi.testclient import TestClient

from siris.api import app
from siris.engine import run_review
from siris.model import Review, ReviewSettings
from siris.report.html import render_html
from siris.sample import make_sample_set


@pytest.fixture(scope="module")
def rev_c(tmp_path_factory):
    return [(p, p.name) for p in make_sample_set(tmp_path_factory.mktemp("rev_c"), "C")]


def _review(files, **settings):
    return run_review(Review(id="r", created="2026-01-01T00:00:00", settings=ReviewSettings(use_ai=False, **settings)), files)


def test_cover_between_structures(sample_files):
    r = _review(sample_files)
    p = next(p for p in r.project.network.pipes if p.id == "SWP1-SWP2")
    assert [(s.dist_m, s.level) for s in p.surface_points] == [(25.0, 104.70)]
    assert p.surface_points[0].evidence.bbox is not None
    f = next(f for f in r.findings if f.check == "standards.cover" and "along pipe" in f.subject)
    assert "SWP1 → SWP2" in f.subject and "240 mm" in f.summary and f.severity.value == "critical"
    assert "104.050" in f.calculation  # interpolated invert 25 m along a 45 m pipe
    # the CH 75 surface point over SWP2->SWP3 has plenty of cover
    assert not any("along pipe" in f.subject and "SWP2 → SWP3" in f.subject for f in r.findings)


def test_compare_revisions(sample_files, rev_c):
    rev_b = _review(sample_files)
    rev_b.id = "aaaaaaaaaaaa"
    cur = run_review(Review(id="c", created="now", settings=ReviewSettings(use_ai=False)), rev_c, previous=rev_b)
    c = cur.comparison
    resolved = {(f["title"], f["subject"]) for f in c["resolved"]}
    assert resolved == {
        ("Pipe diameter differs between sheets", "Pipe SWP4 → HW1"),
        ("Outlet invert level differs between sheets", "SWP3"),
        ("Stated grade does not match invert levels", "Pipe SWP2 → SWP3"),
        ("Pipe grade differs between sheets", "Pipe SWP2 → SWP3"),
    }
    assert c["new"] == []
    assert len(c["persisting"]) == len([f for f in rev_b.findings]) - 4
    assert c["value_changes"] == [{"item": "Pipe SWP2-SWP3", "field": "grade (stated)", "before": 0.6, "after": 0.8}]
    assert {(x["item"], x["before"], x["after"]) for x in c["revisions"]} == {("C-201", "B", "C"), ("C-301", "B", "C")}
    assert "4 findings resolved" in cur.ai_status
    assert "Changes since" in render_html(cur)


def test_dismissals_carry_over_to_next_revision(sample_files, rev_c):
    rev_b = _review(sample_files)
    target = next(f for f in rev_b.findings if f.check == "drafting.references")
    rev_b.settings.dispositions[target.fingerprint] = {"status": "dismissed", "note": "on standard drawing"}
    cur = run_review(Review(id="c", created="now", settings=ReviewSettings(use_ai=False)), rev_c, previous=rev_b)
    f = next(f for f in cur.findings if f.fingerprint == target.fingerprint)
    assert f.disposition == "dismissed" and f.disposition_note == "on standard drawing"
    assert "1 accept/dismiss decisions carried over" in cur.ai_status


def _wait(client, rid):
    import time

    for _ in range(150):
        r = client.get(f"/api/reviews/{rid}").json()
        if r["status"] in ("done", "error"):
            return r
        time.sleep(0.2)
    raise TimeoutError


def test_api_compare(sample_files, rev_c):
    client = TestClient(app)

    def upload(files, **data):
        payload = [("files", (n, p.read_bytes(), "application/pdf")) for p, n in files]
        return client.post("/api/reviews", data={"name": "x", "use_ai": "false", **data}, files=payload)

    first = upload(sample_files).json()["id"]
    assert _wait(client, first)["comparison"] is None
    assert upload(rev_c, compare_to="ffffffffffff").status_code == 400
    second = upload(rev_c, compare_to=first).json()["id"]
    r = _wait(client, second)
    assert r["status"] == "done" and len(r["comparison"]["resolved"]) == 4
    assert r["settings"]["compare_to"] == first
    # clearing the comparison on re-run
    assert client.post(f"/api/reviews/{second}/rerun", json={"compare_to": ""}).status_code == 200
    assert _wait(client, second)["comparison"] is None
    assert client.post(f"/api/reviews/{second}/rerun", json={"compare_to": second}).status_code == 400


def test_hgl_and_freeboard(sample_files):
    r = _review(sample_files)
    s = r.project.network.structures
    assert s["HW1"].hgl == pytest.approx(103.025)  # tailwater = DN525 outlet obvert
    assert s["SWP3"].hgl == pytest.approx(105.066, abs=0.002)
    f = next(f for f in r.findings if f.check == "hydraulic.hgl" and f.subject == "SWP3")
    assert f.severity.value == "critical" and "166 mm above" in f.summary
    assert "Sf = (Qn / (A R^2/3))² = 1.435%" in f.calculation  # DN375 carrying 210 L/s
    g = next(f for f in r.findings if f.check == "hydraulic.hgl" and f.subject == "SWP2")
    assert g.severity.value == "major" and g.requirement.value == 0.15
    # SWP4 has ~190 mm freeboard: no finding
    assert not any(f.check == "hydraulic.hgl" and f.subject == "SWP4" for f in r.findings)


def test_hgl_needs_flows(sample_files):
    from siris.checks import run_checks
    from siris.standards.library import load_profile

    project = _review(sample_files).project
    for p in project.network.pipes:
        p.design_flow_m3s = None
    fs = [f for f in run_checks(project, load_profile("vic-council-idm"), ReviewSettings(use_ai=False)) if f.check == "hydraulic.hgl"]
    # only the outfall tailwater is known: no freeboard findings, one note saying why
    assert [f.severity.value for f in fs] == ["info"]
    assert "no design flow" in fs[0].summary and "SWP3" in fs[0].summary


def test_pipe_class_vs_cover(sample_files):
    from siris.checks.geometry import _class_number

    assert _class_number("3") == 3 and _class_number("CL4") == 4 and _class_number("SN8") is None and _class_number(None) is None
    r = _review(sample_files)
    found = {f.subject: f for f in r.findings if f.check == "standards.pipe_class"}
    assert set(found) == {"Pipe SWP1 → SWP2", "Pipe SWP3 → SWP4", "Pipe SWP4 → HW1"}
    f = found["Pipe SWP1 → SWP2"]
    assert f.severity.value == "major" and "class 2" in f.summary and "at least class 4" in f.summary
    assert "25.0 m downstream of SWP1" in f.summary  # governed by the surface point between the pits
    assert f.requirement and f.requirement.verified is False
    # a nature-strip location uses the non-trafficked bands: 0.24 m still needs class 3, not 4
    r = _review(sample_files, pipe_overrides={"SWP1-SWP2": {"location": "nature_strip"}})
    f = next(f for f in r.findings if f.check == "standards.pipe_class" and f.subject == "Pipe SWP1 → SWP2")
    assert "at least class 3" in f.summary
