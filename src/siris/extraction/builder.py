"""Assemble the project design model from every page of every uploaded PDF."""

from __future__ import annotations

import math
from pathlib import Path

from ..model import Evidence, Pipe, Project, Status, Structure, SurfacePoint
from .longsection import LongSection, extract_long_sections
from .pdf import PageText, read_pages
from .plan import PlanPipeLabel, PlanStructure, extract_plan
from .sheet import build_sheet

# When the same attribute is read from several places, which source wins for the
# resolved value. (All readings are kept and compared by the consistency checks.)
SOURCE_PRIORITY = {"manual": 0, "long_section": 1, "plan": 2, "vision": 3, "derived": 4}
STRUCT_ATTRS = ("surface_level", "invert_out", "invert_in", "depth", "chainage")
PIPE_ATTRS = ("diameter_mm", "material", "pipe_class", "grade_pct", "length_m", "us_invert", "ds_invert", "design_flow_m3s")


def _pipe_id(us: str, ds: str) -> str:
    return f"{us}-{ds}"


def _get_pipe(project: Project, us: str, ds: str) -> Pipe:
    net = project.network
    p = net.pipe_between(us, ds)
    if p is None:
        p = Pipe(id=_pipe_id(us, ds), from_id=us, to_id=ds)
        net.pipes.append(p)
    return p


def _add_long_section(project: Project, ls: LongSection) -> None:
    net = project.network
    for st in ls.stations:
        s = net.structure(st.id, st.label)
        s.kind = st.kind if s.kind == "pit" else s.kind
        if st.existing:
            s.status = Status.existing
        for attr, val in (
            ("surface_level", st.surface),
            ("invert_out", st.invert_out),
            ("invert_in", st.invert_in),
            ("depth", st.depth),
            ("chainage", st.chainage),
        ):
            if val is not None:
                s.observe(attr, val, st.evidence.get(attr) or st.evidence["label"])
        if not s.observations:
            s.observations.append(_label_obs(st.evidence["label"]))
    by_id = {st.id: st for st in ls.stations}
    for seg in ls.segments:
        p = _get_pipe(project, seg.us, seg.ds)
        p.line = p.line or ls.name
        us, ds = by_id[seg.us], by_id[seg.ds]
        if us.invert_out is not None:
            p.observe("us_invert", us.invert_out, us.evidence.get("invert_out"))
        ds_inv = ds.invert_in if ds.invert_in is not None else ds.invert_out
        if ds_inv is not None:
            p.observe("ds_invert", ds_inv, ds.evidence.get("invert_in") or ds.evidence.get("invert_out"))
        for k, v in seg.attrs.items():
            p.observe(k, v, seg.evidence[k])
        if seg.surface_points and not p.surface_points:
            p.surface_points = [SurfacePoint(dist_m=d, level=lv, evidence=e) for d, lv, e in seg.surface_points]
        if us.chainage is not None and ds.chainage is not None:
            ev = Evidence(**{**(ds.evidence.get("chainage") or ds.evidence["label"]).model_dump(), "source": "derived"})
            p.observe("chainage_length", round(abs(ds.chainage - us.chainage), 3), ev)


def _label_obs(ev: Evidence):
    from ..model import Observation

    return Observation(attr="label", value=ev.text, evidence=ev)


def _seg_distance(pt: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    """Perpendicular distance from pt to segment ab, and the projection parameter t."""
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return math.dist(pt, a), 0.0
    t = ((pt[0] - ax) * dx + (pt[1] - ay) * dy) / L2
    tc = min(max(t, 0.0), 1.0)
    proj = (ax + tc * dx, ay + tc * dy)
    return math.dist(pt, proj), t


def _add_plan(project: Project, structs: list[PlanStructure], labels: list[PlanPipeLabel]) -> None:
    net = project.network
    anchors: dict[str, tuple[float, float]] = {}
    for ps in structs:
        # If an id is labelled twice on one sheet both readings are kept (plan_label
        # observations) and the duplicate-id check reports it.
        anchors.setdefault(ps.id, ps.anchor)
        s = net.structure(ps.id, ps.label)
        if s.kind == "pit":
            s.kind = ps.kind
        if ps.existing:
            s.status = Status.existing
        s.observe("plan_label", ps.label, ps.evidence)
        for attr, val in (("surface_level", ps.surface), ("invert_out", ps.invert_out), ("invert_in", ps.invert_in), ("depth", ps.depth)):
            if val is not None:
                s.observe(attr, val, ps.level_evidence.get(attr) or ps.evidence)

    for lab in labels:
        pipe: Pipe | None = None
        if lab.endpoints:
            a, b = lab.endpoints
            pipe = net.pipe_between(a, b) or _get_pipe(project, a, b)
        else:
            # Associate the label with the pipe whose end structures it sits between.
            # When long sections defined the pipe runs, only snap onto those; otherwise
            # (plan-only set) consider every pair of structures on this sheet.
            best, best_d = None, float("inf")
            known = [(p.from_id, p.to_id) for p in net.pipes]
            candidates = known or [(a, b) for a in anchors for b in anchors if a < b]
            for a, b in candidates:
                if a not in anchors or b not in anchors:
                    continue
                d, t = _seg_distance(lab.anchor, anchors[a], anchors[b])
                seg_len = math.dist(anchors[a], anchors[b])
                # anchors are label positions, not pit centres, so be generous with offset
                if not (0.05 < t < 0.95) or d > max(40.0, 0.3 * seg_len):
                    continue
                score = d + 0.01 * seg_len  # tie-break towards the shortest run (colinear pits)
                if score < best_d:
                    best, best_d = (a, b), score
            if best is None:
                project.extraction_warnings.append(f"Pipe label '{lab.text}' on {lab.evidence.label()} could not be associated with a pipe run.")
                continue
            a, b = best
            pipe = net.pipe_between(a, b)
            if pipe is None:
                # Plan-only pipe: orient from higher to lower invert when we can.
                ia, ib = _any_invert(net.structures.get(a)), _any_invert(net.structures.get(b))
                if ia is not None and ib is not None and ib > ia:
                    a, b = b, a
                pipe = _get_pipe(project, a, b)
                pipe.observe("orientation_inferred", True, lab.evidence.model_copy(update={"source": "derived"}))
        for k, v in lab.attrs.items():
            pipe.observe(k, v, lab.evidence)


def _any_invert(s: Structure | None) -> float | None:
    if not s:
        return None
    vals = [o.value for o in s.observations if o.attr in ("invert_out", "invert_in")]
    return min(vals) if vals else None


def resolve(project: Project) -> None:
    """Set each attribute from its highest-priority observation."""

    def pick(obs, attr):
        cands = [o for o in obs if o.attr == attr]
        if not cands:
            return None
        return min(cands, key=lambda o: SOURCE_PRIORITY.get(o.evidence.source, 9)).value

    net = project.network
    for s in net.structures.values():
        for attr in STRUCT_ATTRS:
            v = pick(s.observations, attr)
            if v is not None:
                setattr(s, attr, v)
    for p in net.pipes:
        for attr in PIPE_ATTRS:
            v = pick(p.observations, attr)
            if v is not None:
                setattr(p, attr, v)
        # fall back to structure levels for plan-only pipes
        if p.us_invert is None and p.from_id in net.structures:
            p.us_invert = net.structures[p.from_id].invert_out
        if p.ds_invert is None and p.to_id in net.structures:
            s = net.structures[p.to_id]
            p.ds_invert = s.invert_in if s.invert_in is not None else s.invert_out
        if p.length_m is None:
            p.length_m = pick(p.observations, "chainage_length")
        us = net.structures.get(p.from_id or "")
        if us and us.status == Status.existing and all(
            net.structures.get(x) is not None and net.structures[x].status == Status.existing for x in (p.from_id, p.to_id)
        ):
            p.status = Status.existing
    for s in net.structures.values():
        s.is_outfall = not net.outgoing(s.id) and bool(net.incoming(s.id))


def apply_overrides(project: Project, overrides: dict[str, dict]) -> None:
    by_id = {p.id: p for p in project.network.pipes}
    for pid, vals in overrides.items():
        p = by_id.get(pid)
        if not p:
            continue
        for k, v in vals.items():
            if k in Pipe.model_fields and v not in (None, ""):
                setattr(p, k, v)
                p.observe(k, v, Evidence(source="manual", text="engineer override"))


def build_project(files: list[tuple[Path, str]], name: str = "Untitled project") -> tuple[Project, list[PageText]]:
    project = Project(name=name, files=[n for _, n in files])
    all_pages: list[PageText] = []
    plan_items = []
    for fi, (path, display) in enumerate(files):
        for pt in read_pages(path, fi, display):
            all_pages.append(pt)
            sheet = build_sheet(pt)
            if not pt.lines:
                project.extraction_warnings.append(
                    f"{display} p{pt.page + 1} has no extractable text (scanned?). Enable AI vision extraction or add the values manually."
                )
            sections = extract_long_sections(pt, sheet.number)
            if any(len(s.stations) >= 2 for s in sections):
                sheet.kind = "long_section"
            for ls in sections:
                project.extraction_warnings.extend(ls.warnings)
                _add_long_section(project, ls)
            if sheet.kind in ("plan", "other"):
                plan_items.append(extract_plan(pt, sheet.number))
            project.sheets.append(sheet)
    # Plans after long sections so pipe labels can snap onto known pipe runs.
    for structs, labels in plan_items:
        _add_plan(project, structs, labels)
    resolve(project)
    return project, all_pages
