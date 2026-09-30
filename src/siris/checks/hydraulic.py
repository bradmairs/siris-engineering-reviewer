"""Hydraulic checks (full-bore Manning) and optimisation opportunities.

V1 limitations: no HGL / pit-loss analysis. Capacity is full-bore Manning at
the pipe grade; that is a screening check, not a substitute for the design
HGL calculation.
"""

from __future__ import annotations

import math

from ..model import Confidence, Finding, Pipe, Severity, Status
from .base import Ctx, check, pipe_evidence, subject_pipe


def manning_full(d_mm: float, grade_pct: float, n: float) -> tuple[float, float]:
    """Full-bore capacity (m^3/s) and velocity (m/s) of a circular pipe."""
    d = d_mm / 1000.0
    s = grade_pct / 100.0
    area = math.pi * d * d / 4
    r = d / 4
    v = (1.0 / n) * r ** (2 / 3) * math.sqrt(s)
    return v * area, v


def _n(ctx: Ctx, p: Pipe) -> float:
    table = ctx.val("manning_n", {}) or {}
    return float(table.get((p.material or "").upper(), table.get("default", 0.013)))


def _grade(p: Pipe) -> float | None:
    g = p.calc_grade_pct if p.calc_grade_pct is not None else p.grade_pct
    return g if g and g > 0 else None


def _calc_text(p: Pipe, n: float, g: float, q: float, v: float) -> str:
    return (
        f"Manning full bore: D = {p.diameter_mm / 1000:.3f} m, S = {g:.3f}%, n = {n}\n"
        f"A = πD²/4 = {math.pi * (p.diameter_mm / 1000) ** 2 / 4:.4f} m², R = D/4 = {p.diameter_mm / 4000:.4f} m\n"
        f"V = (1/n)·R^(2/3)·S^(1/2) = {v:.2f} m/s, Q = V·A = {q * 1000:.0f} L/s"
    )


@check("hydraulic.velocity")
def velocity(ctx: Ctx) -> list[Finding]:
    rmin, rmax = ctx.rule("min_velocity_ms"), ctx.rule("max_velocity_ms")
    out = []
    for p in ctx.net.pipes:
        g = _grade(p)
        if p.status == Status.existing or not p.diameter_mm or g is None:
            continue
        n = _n(ctx, p)
        q, v = manning_full(p.diameter_mm, g, n)
        for rule, bad, word, sev in (
            (rmin, v < float(rmin.value) if rmin else False, "below self-cleansing minimum", Severity.check),
            (rmax, v > float(rmax.value) if rmax else False, "above maximum", Severity.major),
        ):
            if rule and bad and float(rule.value) > 0:
                out.append(
                    Finding(
                        check="hydraulic.velocity",
                        category="hydraulic",
                        severity=sev,
                        title=f"Full-bore velocity {word}",
                        subject=subject_pipe(p, ctx.net),
                        summary=f"DN{p.diameter_mm} at {g:.2f}% gives {v:.2f} m/s full bore ({word}: {rule.value} m/s).",
                        evidence=pipe_evidence(p, "diameter_mm", "grade_pct", "us_invert", "ds_invert"),
                        values={"DN (mm)": p.diameter_mm, "grade (%)": round(g, 3), "n": n},
                        calculation=_calc_text(p, n, g, q, v),
                        requirement=rule.requirement(),
                        action="Steepen the grade / reduce the pipe size where capacity allows." if word.startswith("below") else "Flatten the grade with drop structures, or confirm scour/energy dissipation is addressed.",
                        confidence=Confidence.medium,
                    )
                )
    return out


@check("hydraulic.capacity")
def capacity(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("max_capacity_utilisation")
    low = float(ctx.val("optimisation.low_utilisation", 0.35))
    out = []
    for p in ctx.net.pipes:
        g = _grade(p)
        if p.status == Status.existing or not p.diameter_mm or g is None or not p.design_flow_m3s:
            continue
        n = _n(ctx, p)
        q, v = manning_full(p.diameter_mm, g, n)
        util = p.design_flow_m3s / q
        calc = _calc_text(p, n, g, q, v) + f"\nutilisation = Qdesign / Qfull = {p.design_flow_m3s * 1000:.0f} / {q * 1000:.0f} = {util:.0%}"
        if rule and util > float(rule.value):
            out.append(
                Finding(
                    check="hydraulic.capacity",
                    category="hydraulic",
                    severity=Severity.critical if util > 1.2 else Severity.major,
                    title="Design flow exceeds full-bore capacity",
                    subject=subject_pipe(p, ctx.net),
                    summary=f"Design flow {p.design_flow_m3s * 1000:.0f} L/s vs full-bore capacity {q * 1000:.0f} L/s ({util:.0%}).",
                    evidence=pipe_evidence(p, "design_flow_m3s", "diameter_mm", "grade_pct"),
                    calculation=calc,
                    requirement=rule.requirement(),
                    reasoning="The pipe will surcharge in the design event. This may be acceptable only if the HGL analysis shows adequate freeboard at every pit.",
                    action="Upsize/regrade, or confirm the HGL calculation shows the surcharge is acceptable.",
                    confidence=Confidence.medium,
                )
            )
        elif util < low and p.diameter_mm > float(ctx.val("min_diameter_mm", 0) or 0):
            smaller = _smallest_adequate(p, g, n, ctx)
            if smaller and smaller < p.diameter_mm:
                out.append(
                    Finding(
                        check="hydraulic.capacity",
                        category="optimisation",
                        severity=Severity.optimisation,
                        title="Pipe may be oversized",
                        subject=subject_pipe(p, ctx.net),
                        summary=f"Only {util:.0%} of full-bore capacity used; DN{smaller} would carry {p.design_flow_m3s * 1000:.0f} L/s at this grade.",
                        evidence=pipe_evidence(p, "design_flow_m3s", "diameter_mm"),
                        calculation=calc,
                        reasoning="A smaller pipe reduces material and excavation cost.",
                        action=f"Verify with the HGL analysis, minimum-size rules and 'no reduction downstream' before downsizing to DN{smaller}.",
                        confidence=Confidence.low,
                    )
                )
    return out


STANDARD_DN = [225, 300, 375, 450, 525, 600, 675, 750, 825, 900, 1050, 1200, 1350, 1500, 1650, 1800]


def _smallest_adequate(p: Pipe, g: float, n: float, ctx: Ctx) -> int | None:
    dmin = float(ctx.val("min_diameter_mm", 0) or 0)
    # never smaller than the largest pipe discharging into it
    ups = [u.diameter_mm for u in ctx.net.incoming(p.from_id or "") if u.diameter_mm]
    floor = max([dmin] + ups)
    for dn in STANDARD_DN:
        if dn >= floor and manning_full(dn, g, n)[0] >= (p.design_flow_m3s or 0):
            return dn
    return None


@check("optimisation.excess_depth")
def excess_depth(ctx: Ctx) -> list[Finding]:
    """Head-of-line pipes with far more cover than needed."""
    margin = float(ctx.val("optimisation.excess_cover_m", 1.0))
    out = []
    net = ctx.net
    for p in net.pipes:
        if p.status == Status.existing or net.incoming(p.from_id or "") or not p.diameter_mm or p.us_invert is None:
            continue
        s = net.structures.get(p.from_id or "")
        rule = ctx.rule(f"min_cover_m.{p.location}") or ctx.rule("min_cover_m.road")
        if not s or s.surface_level is None or not rule:
            continue
        od = ctx.pipe_od_mm(p) or p.diameter_mm
        crown = p.us_invert + (od + p.diameter_mm) / 2000
        cov = s.surface_level - crown
        excess = cov - float(rule.value)
        if excess > margin:
            out.append(
                Finding(
                    check="optimisation.excess_depth",
                    category="optimisation",
                    severity=Severity.optimisation,
                    title="Head of line may be deeper than necessary",
                    subject=s.label,
                    summary=f"{s.label} (top of line) has {cov:.2f} m cover, {excess:.2f} m more than the {rule.value} m minimum.",
                    evidence=pipe_evidence(p, "us_invert") + [e for e in s.evidence_for("surface_level")],
                    calculation=f"cover = {s.surface_level:.3f} − {crown:.3f} = {cov:.3f} m; excess over minimum = {excess:.3f} m",
                    requirement=rule.requirement(),
                    reasoning="Unless the depth is needed to serve future/upstream connections, to clear services, or to grade under an obstacle, raising the head of the line reduces excavation and structure depth.",
                    action="Check whether upstream property connections, service crossings or future extensions need this depth; if not, consider raising the line.",
                    confidence=Confidence.low,
                )
            )
    return out


G = 9.81


@check("hydraulic.hgl")
def hgl(ctx: Ctx) -> list[Finding]:
    """Hydraulic grade line (standard backwater method, screening level).

    Starting at each outfall with the tailwater at the outlet pipe obvert (or a set design
    tailwater, whichever is higher), work upstream:
      pipe friction   hf = Sf x L, Sf = (Q n / (A R^(2/3)))^2         (full-pipe Manning)
      pipe upstream   HGL = max(HGL at downstream structure + hf, upstream obvert)
      structure loss  water level = pipe-upstream HGL + k x V^2/2g of its outlet pipe
    then compare each structure's water level with its surface level (freeboard).
    Needs design flows on every pipe from the structure down to the outfall.
    """
    net = ctx.net
    kmap = ctx.val("hgl.pit_loss_k", {}) or {}
    fb_rule = ctx.rule("hgl.min_freeboard_m")
    tw_value = ctx.val("hgl.tailwater", "obvert")
    levels: dict[str, float] = {}
    steps: dict[str, str] = {}
    for o in (s for s in net.structures.values() if s.is_outfall):
        obverts = [p.ds_invert + p.diameter_mm / 1000 for p in net.incoming(o.id) if p.ds_invert is not None and p.diameter_mm]
        if not obverts:
            continue
        tw = max(obverts)
        tw_note = "outlet obvert"
        if isinstance(tw_value, (int, float)) and float(tw_value) > tw:
            tw, tw_note = float(tw_value), "design tailwater"
        levels[o.id] = tw
        steps[o.id] = f"{o.label}: tailwater = {tw_note} = {tw:.3f}"
        stack = [o.id]
        while stack:
            sid = stack.pop()
            for p in net.incoming(sid):
                us = net.structures.get(p.from_id or "")
                if us is None or us.id in levels:
                    continue
                if not (p.design_flow_m3s and p.diameter_mm and p.length_m and p.us_invert is not None):
                    continue  # no flow / geometry: this branch can't be computed further upstream
                d = p.diameter_mm / 1000
                area, r = math.pi * d * d / 4, d / 4
                n = _n(ctx, p)
                sf = (p.design_flow_m3s * n / (area * r ** (2 / 3))) ** 2
                hf = sf * p.length_m
                pipe_us = max(levels[sid] + hf, p.us_invert + d)
                v = p.design_flow_m3s / area
                hv = v * v / (2 * G)
                n_in = len(net.incoming(us.id))
                kind = "head" if n_in == 0 else "junction" if n_in > 1 else "through"
                k = float(kmap.get(kind, 1.0))
                wl = pipe_us + k * hv
                levels[us.id] = wl
                steps[us.id] = (
                    f"{p.id}: Q = {p.design_flow_m3s * 1000:.0f} L/s, DN{p.diameter_mm}, n = {n}, L = {p.length_m:.1f} m\n"
                    f"  Sf = (Qn / (A R^2/3))² = {sf * 100:.3f}%, hf = Sf × L = {hf:.3f} m\n"
                    f"  HGL at {us.label} end of pipe = max({levels[sid]:.3f} + {hf:.3f}, obvert {p.us_invert + d:.3f}) = {pipe_us:.3f}\n"
                    f"  {us.label} ({kind}): k = {k}, V = {v:.2f} m/s, k·V²/2g = {k * hv:.3f} m → water level {wl:.3f}"
                )
                stack.append(us.id)

    out: list[Finding] = []
    min_fb = float(fb_rule.value) if fb_rule else 0.0
    for sid, wl in levels.items():
        s = net.structures[sid]
        s.hgl = round(wl, 3)
        if s.is_outfall or s.kind in ("headwall", "endwall", "outfall") or s.surface_level is None or s.status == Status.existing:
            continue
        fb = s.surface_level - wl
        if fb >= min_fb:
            continue
        above = fb < 0
        out.append(
            Finding(
                check="hydraulic.hgl",
                category="hydraulic",
                severity=Severity.critical if above else Severity.major,
                title="HGL above surface level" if above else "Insufficient freeboard to HGL",
                subject=s.label,
                summary=(
                    f"Design-event water level {wl:.3f} is {abs(fb) * 1000:.0f} mm above the surface level {s.surface_level:.3f} at {s.label} — the structure would surcharge."
                    if above
                    else f"Design-event water level {wl:.3f} leaves {fb * 1000:.0f} mm freeboard to the surface level {s.surface_level:.3f} at {s.label}; minimum is {min_fb * 1000:.0f} mm."
                ),
                evidence=[e for e in s.evidence_for("surface_level")[:1]] + [e for p in net.outgoing(sid) for e in pipe_evidence(p, "design_flow_m3s")[:1]],
                values={"surface level": s.surface_level, "water level": round(wl, 3), "freeboard (m)": round(fb, 3)},
                calculation=_chain(sid, net, steps) + f"\nfreeboard = {s.surface_level:.3f} − {wl:.3f} = {fb:.3f} m",
                requirement=fb_rule.requirement() if fb_rule else None,
                reasoning="Screening HGL by the standard backwater method with full-pipe friction and simple pit-loss "
                "coefficients (see the standards profile). It does not replace the project's HGL analysis (e.g. with "
                "Missouri-chart pit losses and the design tailwater).",
                action="Increase pipe sizes / grades downstream, lower the HGL at the outfall, or raise the surface; confirm with the design HGL analysis.",
                confidence=Confidence.medium,
            )
        )
    missing = [s.label for s in net.structures.values() if s.id not in levels and (net.incoming(s.id) or net.outgoing(s.id)) and s.status != Status.existing]
    if levels and missing:
        out.append(
            Finding(
                check="hydraulic.hgl",
                category="hydraulic",
                severity=Severity.info,
                title="HGL not computed for some structures",
                subject="HGL",
                summary=f"No HGL for {', '.join(missing)}: a pipe between them and the outfall has no design flow (or length / invert).",
                action="Add design flows in the Design model tab (or show them on the long section) and re-run.",
                confidence=Confidence.high,
            )
        )
    return out


def _chain(sid: str, net, steps: dict[str, str]) -> str:
    """The calculation lines from the outfall up to this structure, in order."""
    lines, cur, seen = [], sid, set()
    while cur and cur not in seen:
        seen.add(cur)
        lines.append(steps.get(cur, ""))
        outs = net.outgoing(cur)
        cur = outs[0].to_id if outs else None
    return "\n".join(reversed([ln for ln in lines if ln]))
