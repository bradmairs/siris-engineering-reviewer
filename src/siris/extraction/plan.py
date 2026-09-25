"""Plan-view extraction: structure label groups and pipe labels.

A typical plan label looks like one of:

    SWP 4                MH-04  FSL 108.42        SEP3
    SL 102.50            IL 107.52                TL 101.95
    IL 101.20                                     IL IN 100.80
                                                  IL OUT 100.75
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..model import Evidence, normalise_id
from . import patterns as P
from .pdf import PageText, TextLine


@dataclass
class PlanStructure:
    id: str
    label: str
    kind: str
    existing: bool
    surface: float | None = None
    invert_in: float | None = None
    invert_out: float | None = None
    depth: float | None = None
    anchor: tuple[float, float] = (0.0, 0.0)
    evidence: Evidence | None = None
    level_evidence: dict[str, Evidence] = field(default_factory=dict)


@dataclass
class PlanPipeLabel:
    attrs: dict
    text: str
    anchor: tuple[float, float]
    evidence: Evidence
    pipe_id: str | None = None
    endpoints: tuple[str, str] | None = None  # explicit "SWP3-SWP4" style


def structure_kind(prefix: str) -> str:
    p = prefix.upper()
    if p in {"MH", "SWMH"}:
        return "mh"
    if p == "HW":
        return "headwall"
    if p == "EW":
        return "endwall"
    if p == "OF":
        return "outfall"
    if p in {"JP", "SWJP", "JB"}:
        return "junction"
    return "pit"


def _is_label_line(ln: TextLine) -> bool:
    """A structure label line is short and starts with (or is) the id - not a note sentence."""
    t = ln.text.strip()
    m = P.STRUCT_ID.search(t)
    if not m:
        return False
    before = t[: m.start()].strip().upper().rstrip(".")
    return len(t) <= 40 and before in {"", "EX", "EXIST", "EXISTING", "PROP", "PROPOSED", "NEW"}


def _group(pt: PageText, anchor: TextLine, label_lines: set[int]) -> list[TextLine]:
    h = max(anchor.y1 - anchor.y0, 4)
    group = [anchor]
    for i, ln in enumerate(pt.lines):
        if ln is anchor or i in label_lines:
            continue
        same_block = ln.block == anchor.block
        below = anchor.y0 - 1 <= ln.y0 <= anchor.y1 + 4.5 * h
        right = abs(ln.cy - anchor.cy) < h * 0.6 and anchor.x1 <= ln.x0 <= anchor.x1 + 12 * h
        overlap = ln.x0 < anchor.x1 + 3 * h and ln.x1 > anchor.x0 - 3 * h
        if same_block or (below and overlap) or right:
            group.append(ln)
    return group


def extract_plan(pt: PageText, sheet_no: str | None) -> tuple[list[PlanStructure], list[PlanPipeLabel]]:
    label_idx = {i for i, ln in enumerate(pt.lines) if _is_label_line(ln)}
    structures: list[PlanStructure] = []
    for i in sorted(label_idx):
        ln = pt.lines[i]
        m = P.STRUCT_ID.search(ln.text)
        assert m
        raw = f"{m.group(1)}{m.group(2)}"
        existing = bool(ln.text.upper().lstrip().startswith("EX"))
        ev = Evidence(file=pt.file, file_index=pt.file_index, page=pt.page, sheet=sheet_no, bbox=ln.bbox, text=ln.text, source="plan")
        ps = PlanStructure(id=normalise_id(raw), label=raw, kind=structure_kind(m.group(1)), existing=existing, anchor=(ln.cx, ln.cy), evidence=ev)
        # levels can share the label line ("MH-04 FSL 108.42 IL 107.52")
        grp = _group(pt, ln, label_idx - {i})
        for g in grp:
            gev = Evidence(file=pt.file, file_index=pt.file_index, page=pt.page, sheet=sheet_no, bbox=g.bbox, text=g.text, source="plan")
            if (sm := P.SURFACE.search(g.text)) and ps.surface is None:
                ps.surface = float(sm.group(1))
                ps.level_evidence["surface_level"] = gev
            for im in P.INVERT.finditer(g.text):
                qual = (im.group(1) or "").upper().replace("/", "")
                v = float(im.group(2))
                if qual in {"IN", "US"}:
                    ps.invert_in = v if ps.invert_in is None else min(ps.invert_in, v)
                    ps.level_evidence["invert_in"] = gev
                elif qual in {"OUT", "DS"}:
                    ps.invert_out = v
                    ps.level_evidence["invert_out"] = gev
                elif ps.invert_out is None:
                    ps.invert_out = v
                    ps.level_evidence["invert_out"] = gev
            if (dm := P.DEPTH.search(g.text)) and ps.depth is None:
                ps.depth = float(dm.group(1))
            if "EXIST" in g.text.upper():
                ps.existing = True
        structures.append(ps)

    pipes: list[PlanPipeLabel] = []
    for i, ln in enumerate(pt.lines):
        if i in label_idx:
            continue
        attrs = P.parse_pipe_text(ln.text)
        if "diameter_mm" not in attrs or len(ln.text) > 70:
            continue
        ev = Evidence(file=pt.file, file_index=pt.file_index, page=pt.page, sheet=sheet_no, bbox=ln.bbox, text=ln.text, source="plan")
        ids = [normalise_id(f"{a}{b}") for a, b in P.STRUCT_ID.findall(ln.text)]
        pipes.append(
            PlanPipeLabel(
                attrs=attrs,
                text=ln.text,
                anchor=(ln.cx, ln.cy),
                evidence=ev,
                endpoints=(ids[0], ids[1]) if len(ids) >= 2 else None,
            )
        )
    return structures, pipes
