"""Long-section extraction.

Long sections produced by 12d / Civil 3D share a common layout: a profile
graphic with structure labels above, and a band table below with a label
column on the left ("CHAINAGE", "FINISHED SURFACE LEVEL", "INVERT LEVEL",
"PIPE DETAILS", "GRADE" ...) and values positioned horizontally at the
chainage they apply to (point values) or between structures (pipe values).

The parser:
  1. finds band label lines and clusters them into band tables (one per
     long section on the page),
  2. finds structure labels above each band table and uses their x
     position as the station for each structure,
  3. assigns point values (levels, chainage, depth) to the nearest station,
     and segment values (pipe, grade, length) to the gap between stations.

It is heuristic. Anything it cannot resolve is reported as an extraction
warning so the engineer knows to check the model, not silently guessed.
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field

from ..model import Evidence, normalise_id
from . import patterns as P
from .pdf import PageText, TextLine
from .plan import structure_kind

NUM_IN_TEXT = re.compile(r"-?\d{1,5}\.\d{1,3}")
POINT_BANDS = ("chainage", "surface", "existing", "invert", "depth")
SEGMENT_BANDS = ("pipe", "grade", "length", "flow")
LS_TITLE = re.compile(r"\b(LONG(?:ITUDINAL)?\s+SECTION|PROFILE)\b.*|\bLINE\s+[A-Z0-9]+\b", re.I)


@dataclass
class Station:
    id: str
    label: str
    kind: str
    x: float
    existing: bool = False
    chainage: float | None = None
    surface: float | None = None
    existing_surface: float | None = None
    invert_in: float | None = None
    invert_out: float | None = None
    depth: float | None = None
    evidence: dict[str, Evidence] = field(default_factory=dict)


@dataclass
class Segment:
    us: str
    ds: str
    attrs: dict = field(default_factory=dict)
    evidence: dict[str, Evidence] = field(default_factory=dict)
    # finished surface between the structures: (distance from upstream structure m, level, evidence)
    surface_points: list[tuple[float, float, Evidence]] = field(default_factory=list)


@dataclass
class LongSection:
    name: str
    stations: list[Station]  # ordered upstream -> downstream
    segments: list[Segment]
    warnings: list[str] = field(default_factory=list)


@dataclass
class _Band:
    kind: str
    line: TextLine


def _band_labels(pt: PageText) -> list[_Band]:
    out = []
    for ln in pt.lines:
        t = ln.text.strip()
        if len(t) > 45 or P.PLAIN_NUMBER.match(t) or NUM_IN_TEXT.search(t) or ln.vertical:
            continue
        for kind, rx in P.BAND_LABELS.items():
            if rx.search(t):
                out.append(_Band(kind, ln))
                break
    return out


def _cluster(bands: list[_Band]) -> list[list[_Band]]:
    """Group band labels into tables: same left edge, vertically adjacent."""
    bands = sorted(bands, key=lambda b: (round(b.line.x0 / 40), b.line.y0))
    clusters: list[list[_Band]] = []
    for b in bands:
        for c in clusters:
            last = c[-1].line
            if abs(c[0].line.x0 - b.line.x0) < 40 and 0 <= b.line.y0 - last.y0 < 70:
                c.append(b)
                break
        else:
            clusters.append([b])
    return [c for c in clusters if {"chainage", "invert"} <= {b.kind for b in c} or len(c) >= 3]


def _numbers(text: str) -> list[float]:
    return [float(x) for x in NUM_IN_TEXT.findall(text)]


def extract_long_sections(pt: PageText, sheet_no: str | None) -> list[LongSection]:
    clusters = _cluster(_band_labels(pt))
    clusters.sort(key=lambda c: c[0].line.y0)
    sections: list[LongSection] = []

    def ev(ln: TextLine) -> Evidence:
        return Evidence(file=pt.file, file_index=pt.file_index, page=pt.page, sheet=sheet_no, bbox=ln.bbox, text=ln.text, source="long_section")

    for ci, cluster in enumerate(clusters):
        warnings: list[str] = []
        ys = [b.line.cy for b in cluster]
        spacing = statistics.median([b - a for a, b in zip(ys, ys[1:])]) if len(ys) > 1 else 20.0
        spacing = max(spacing, 6.0)
        top = min(ys) - spacing / 2
        bottom = max(ys) + spacing / 2
        x_left = max(b.line.x1 for b in cluster)
        # right edge: the next table to the right at an overlapping height, else page edge
        x_right = pt.width
        for other in clusters:
            if other is cluster:
                continue
            ox = other[0].line.x0
            oys = [b.line.cy for b in other]
            if ox > x_left and min(oys) < bottom and max(oys) > top:
                x_right = min(x_right, ox)
        # the profile graphic sits above the band table, below the previous table on the page
        above_limit = 0.0
        for other in clusters:
            oy = max(b.line.cy for b in other)
            ox = other[0].line.x0
            if oy < top and abs(ox - cluster[0].line.x0) < 40:
                above_limit = max(above_limit, oy + spacing)

        # --- stations from structure labels ---------------------------------
        stations: dict[str, Station] = {}
        for ln in pt.lines:
            if not (x_left < ln.cx < x_right and above_limit <= ln.cy <= bottom):
                continue
            for m in P.STRUCT_ID.finditer(ln.text):
                if len(ln.text) > 40:
                    continue
                raw = f"{m.group(1)}{m.group(2)}"
                sid = normalise_id(raw)
                if sid in stations:
                    continue
                st = Station(id=sid, label=raw, kind=structure_kind(m.group(1)), x=ln.cx, existing="EX" in ln.text.upper().split(raw.upper())[0])
                st.evidence["label"] = ev(ln)
                stations[sid] = st
        ordered = sorted(stations.values(), key=lambda s: s.x)
        name = next((ln.text.strip() for ln in sorted(pt.lines, key=lambda l: l.y0) if above_limit <= ln.cy < top and x_left - 200 < ln.cx < x_right and LS_TITLE.search(ln.text)), f"Long section {ci + 1}")
        if len(ordered) < 2:
            warnings.append(f"{sheet_no or pt.file} p{pt.page + 1}: long section '{name}' band table found but fewer than two structure labels could be located above it.")
            sections.append(LongSection(name=name, stations=ordered, segments=[], warnings=warnings))
            continue

        xs = [s.x for s in ordered]
        gaps = [b - a for a, b in zip(xs, xs[1:])]
        tol = max(min(12.0, min(gaps) * 0.3), 4.0)

        def band_of(ln: TextLine) -> str | None:
            best, best_d = None, spacing * 0.6
            for b in cluster:
                d = abs(ln.cy - b.line.cy)
                if d < best_d:
                    best, best_d = b.kind, d
            return best

        # --- values in the band table --------------------------------------
        point_vals: dict[str, dict[str, list[tuple[float, float, TextLine]]]] = {s.id: {} for s in ordered}
        # surface levels / chainages printed between structures (grade breaks, regular intervals)
        between: dict[str, list[tuple[float, float, TextLine]]] = {"surface": [], "chainage": []}
        seg_vals: dict[int, dict[str, list[TextLine]]] = {i: {} for i in range(len(ordered) - 1)}
        for ln in pt.lines:
            if not (x_left + 1 < ln.cx < x_right and top <= ln.cy <= bottom):
                continue
            kind = band_of(ln)
            if kind is None or kind == "structure":
                continue
            nearest = min(ordered, key=lambda s: abs(s.x - ln.cx))
            at_station = abs(nearest.x - ln.cx) <= tol
            if kind in POINT_BANDS:
                if not at_station:
                    if kind in between:
                        between[kind] += [(v, ln.cx, ln) for v in _numbers(ln.text)[:1]]
                    continue
                for v in _numbers(ln.text):
                    point_vals[nearest.id].setdefault(kind, []).append((v, ln.cx, ln))
            else:
                if at_station and kind != "pipe":
                    continue
                i = next((k for k in range(len(xs) - 1) if xs[k] < ln.cx < xs[k + 1]), None)
                if i is not None:
                    seg_vals[i].setdefault(kind, []).append(ln)

        # pipe labels drawn on the profile graphic (between structures, above the bands)
        for ln in pt.lines:
            if not (xs[0] < ln.cx < xs[-1] and above_limit <= ln.cy < top):
                continue
            if "diameter_mm" not in P.parse_pipe_text(ln.text) or P.STRUCT_ID.search(ln.text):
                continue
            i = next((k for k in range(len(xs) - 1) if xs[k] < ln.cx < xs[k + 1]), None)
            if i is not None:
                seg_vals[i].setdefault("pipe", []).append(ln)

        # --- flow direction from inverts -----------------------------------
        def any_inv(sid: str) -> float | None:
            vals = [v for v, _, _ in point_vals[sid].get("invert", [])]
            return min(vals) if vals else None

        first, last = any_inv(ordered[0].id), any_inv(ordered[-1].id)
        left_to_right = True
        if first is not None and last is not None:
            left_to_right = first >= last
        else:
            warnings.append(f"{name}: could not determine flow direction from inverts; assumed left to right.")

        flow_order = ordered if left_to_right else list(reversed(ordered))
        for pos, st in enumerate(flow_order):
            pv = point_vals[st.id]
            for kind, attr in (("chainage", "chainage"), ("surface", "surface"), ("existing", "existing_surface"), ("depth", "depth")):
                if kind in pv:
                    v, _, ln = pv[kind][0]
                    setattr(st, attr, v)
                    st.evidence[attr] = ev(ln)
            invs = sorted(pv.get("invert", []), key=lambda t: t[1])
            if len(invs) == 1:
                # A single value is the pipe invert at that end: outlet at the head of the line,
                # inlet at the downstream end, and both at a straight-through structure.
                v, e = invs[0][0], ev(invs[0][2])
                if pos < len(flow_order) - 1:
                    st.invert_out, st.evidence["invert_out"] = v, e
                if pos > 0:
                    st.invert_in, st.evidence["invert_in"] = v, e
            elif len(invs) >= 2:
                if abs(invs[0][1] - invs[-1][1]) < 2:  # stacked in one column: order unknown
                    hi, lo = max(invs, key=lambda t: t[0]), min(invs, key=lambda t: t[0])
                    up, down = hi, lo
                    warnings.append(f"{name}: two inverts stacked at {st.label}; assumed higher is incoming.")
                else:
                    up, down = (invs[0], invs[-1]) if left_to_right else (invs[-1], invs[0])
                st.invert_in, st.invert_out = up[0], down[0]
                st.evidence["invert_in"], st.evidence["invert_out"] = ev(up[2]), ev(down[2])

        segments: list[Segment] = []
        for i in range(len(ordered) - 1):
            a, b = ordered[i], ordered[i + 1]
            us, ds = (a, b) if left_to_right else (b, a)
            seg = Segment(us=us.id, ds=ds.id)
            sv = seg_vals[i]
            for ln in sv.get("pipe", []):
                for k, v in P.parse_pipe_text(ln.text).items():
                    if k not in seg.attrs:
                        seg.attrs[k] = v
                        seg.evidence[k] = ev(ln)
            for ln in sv.get("grade", []):
                parsed = P.parse_pipe_text(ln.text)
                g = parsed.get("grade_pct")
                if g is None and (nums := _numbers(ln.text) or [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", ln.text)]):
                    g = nums[0]
                if g is not None:
                    seg.attrs["grade_pct"] = g
                    seg.evidence["grade_pct"] = ev(ln)
            for ln in sv.get("length", []):
                nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", ln.text)]
                if nums:
                    seg.attrs["length_m"] = nums[0]
                    seg.evidence["length_m"] = ev(ln)
            for ln in sv.get("flow", []):
                parsed = P.parse_pipe_text(ln.text)
                if "design_flow_m3s" in parsed:
                    seg.attrs["design_flow_m3s"] = parsed["design_flow_m3s"]
                    seg.evidence["design_flow_m3s"] = ev(ln)
            seg.surface_points = _surface_between(a, b, us, between, tol)
            segments.append(seg)

        sections.append(LongSection(name=name, stations=flow_order, segments=segments, warnings=warnings))
    return sections


def _surface_between(a: Station, b: Station, us: Station, between: dict, tol: float) -> list[tuple[float, float, Evidence]]:
    """Surface levels printed between two stations, as distance from the upstream structure.

    Chainage comes from a chainage value printed in the same column when there is one,
    otherwise it is interpolated from the x position (long sections are drawn to a
    uniform horizontal scale). Needs both stations' chainages.
    """
    if a.chainage is None or b.chainage is None or b.x == a.x:
        return []
    out = []
    for level, x, ln in between["surface"]:
        if not (a.x + tol < x < b.x - tol):
            continue
        ch = next((c for c, cx, _ in between["chainage"] if abs(cx - x) <= tol), None)
        if ch is None:
            ch = a.chainage + (b.chainage - a.chainage) * (x - a.x) / (b.x - a.x)
        dist = abs(ch - us.chainage)
        e = us.evidence.get("label")
        ev_pt = Evidence(**{**e.model_dump(), "bbox": ln.bbox, "text": ln.text}) if e else None
        out.append((round(dist, 3), level, ev_pt))
    return sorted(out, key=lambda t: t[0])
