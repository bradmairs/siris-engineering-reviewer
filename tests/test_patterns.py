import pytest

from siris.extraction import patterns as P
from siris.model import normalise_id


@pytest.mark.parametrize("raw", ["SWP4", "SWP-04", "SWP 4", "swp4", "SWP_004"])
def test_normalise_id(raw):
    assert normalise_id(raw) == "SWP4"


def test_normalise_id_keeps_suffix():
    assert normalise_id("SEP-03A") == "SEP3A"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("DN375 RCP CL2 @ 0.50%", {"diameter_mm": 375, "material": "RCP", "pipe_class": "2", "grade_pct": 0.5}),
        ("375 DIA FRC CLASS 3 1 IN 200", {"diameter_mm": 375, "material": "FRC", "pipe_class": "3", "grade_pct": 0.5}),
        ("Ø225 uPVC SN8 1.25%", {"diameter_mm": 225, "material": "UPVC", "pipe_class": "SN8", "grade_pct": 1.25}),
        ("DN450 RCP L=62.5 Q=120 L/s", {"diameter_mm": 450, "material": "RCP", "length_m": 62.5, "design_flow_m3s": 0.12}),
    ],
)
def test_parse_pipe_text(text, expected):
    got = P.parse_pipe_text(text)
    for k, v in expected.items():
        assert got[k] == pytest.approx(v) if isinstance(v, float) else got[k] == v, (k, got)


def test_invert_qualifiers():
    found = [(m.group(1), float(m.group(2))) for m in P.INVERT.finditer("IL IN 100.80  IL OUT 100.75  I/L 99.10")]
    assert found == [("IN", 100.80), ("OUT", 100.75), (None, 99.10)]


def test_surface_variants():
    for t in ("SL 102.50", "FSL 102.50", "TL 102.50", "T/L 102.50"):
        assert float(P.SURFACE.search(t).group(1)) == 102.50


def test_detail_references():
    m = P.DETAIL_REF.search("REFER DETAIL 7 ON DWG C-501 FOR HEADWALL")
    assert (m.group(1), m.group(2)) == ("7", "C-501")
    m = P.DETAIL_REF.search("SEE DETAIL A/C-502")
    assert (m.group(1), m.group(2)) == ("A", "C-502")
    assert P.DETAIL_REF.search("SEE DETAIL 3 FOR PIT CONNECTION").group(2) is None


def test_band_labels_depth_before_invert():
    kinds = [k for k, rx in P.BAND_LABELS.items() if rx.search("DEPTH TO INVERT")]
    assert kinds[0] == "depth"
