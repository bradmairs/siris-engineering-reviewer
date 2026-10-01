"""Arithmetic, geometric and standards checks on the pipe network."""

from __future__ import annotations

from ..model import Confidence, Finding, Severity, Status
from .base import Ctx, check, fmt, pipe_evidence, struct_evidence, subject_pipe


def _proposed(ctx: Ctx):
    return [p for p in ctx.net.pipes if p.status != Status.existing]


# --------------------------------------------------------------------------
# Arithmetic: do the numbers on the drawing agree with each other?
# --------------------------------------------------------------------------


@check("arithmetic.grade")
def grade_arithmetic(ctx: Ctx) -> list[Finding]:
    tol = ctx.tol("grade_pct", 0.02)
    out = []
    for p in _proposed(ctx):
        calc = p.calc_grade_pct
        if calc is None or p.grade_pct is None:
            continue
        diff = abs(calc - p.grade_pct)
        if diff <= tol:
            continue
        out.append(
            Finding(
                check="arithmetic.grade",
                category="arithmetic",
                severity=Severity.major if diff > 0.25 else Severity.check,
                title="Stated grade does not match invert levels",
                subject=subject_pipe(p, ctx.net),
                summary=f"Labelled {p.grade_pct:.2f}% but inverts and length give {calc:.2f}%.",
                evidence=pipe_evidence(p, "grade_pct", "us_invert", "ds_invert", "length_m"),
                values={"US IL": p.us_invert, "DS IL": p.ds_invert, "length (m)": p.length_m, "stated grade (%)": p.grade_pct},
                calculation=f"({fmt(p.us_invert)} − {fmt(p.ds_invert)}) / {fmt(p.length_m, 2)} × 100 = {calc:.3f}% vs stated {p.grade_pct:.3f}% (tolerance ±{tol}%)",
                reasoning="Grade, inverts and length are drawn from the same design; if they disagree one of them was edited without the others.",
                action="Recompute the grade from the design inverts and correct the label or the levels.",
            )
        )
    return out


@check("arithmetic.length")
def length_arithmetic(ctx: Ctx) -> list[Finding]:
    tol = ctx.tol("length_m", 0.5)
    out = []
    for p in _proposed(ctx):
        stated = [o for o in p.observations if o.attr == "length_m"]
        ch = [o for o in p.observations if o.attr == "chainage_length"]
        if not stated or not ch:
            continue
        s, c = float(stated[0].value), float(ch[0].value)
        if abs(s - c) <= tol:
            continue
        out.append(
            Finding(
                check="arithmetic.length",
                category="arithmetic",
                severity=Severity.check,
                title="Pipe length does not match chainages",
                subject=subject_pipe(p, ctx.net),
                summary=f"Labelled length {s:.2f} m but chainage difference is {c:.2f} m.",
                evidence=[stated[0].evidence, ch[0].evidence],
                calculation=f"|{s:.2f} − {c:.2f}| = {abs(s - c):.2f} m (tolerance {tol} m)",
                action="Confirm pipe length (and therefore grade).",
                confidence=Confidence.medium,
            )
        )
    return out


@check("arithmetic.depth")
def depth_arithmetic(ctx: Ctx) -> list[Finding]:
    tol = ctx.tol("depth_m", 0.02)
    out = []
    for s in ctx.net.structures.values():
        depth_obs = [o for o in s.observations if o.attr == "depth"]
        if not depth_obs or s.surface_level is None:
            continue
        inv = min(v for v in (s.invert_out, s.invert_in) if v is not None) if (s.invert_out is not None or s.invert_in is not None) else None
        if inv is None:
            continue
        calc = s.surface_level - inv
        stated = float(depth_obs[0].value)
        if abs(calc - stated) <= tol:
            continue
        out.append(
            Finding(
                check="arithmetic.depth",
                category="arithmetic",
                severity=Severity.check,
                title="Stated depth does not match levels",
                subject=s.label,
                summary=f"Depth shown as {stated:.2f} m but surface − invert = {calc:.2f} m.",
                evidence=struct_evidence(s, "depth", "surface_level", "invert_out"),
                calculation=f"{s.surface_level:.3f} − {inv:.3f} = {calc:.3f} m vs stated {stated:.3f} m",
                action="Check the level or the depth label.",
            )
        )
    return out


# --------------------------------------------------------------------------
# Geometry / standards
# --------------------------------------------------------------------------


@check("civil.flow_direction")
def flow_direction(ctx: Ctx) -> list[Finding]:
    out = []
    for p in _proposed(ctx):
        if p.us_invert is None or p.ds_invert is None:
            continue
        if p.ds_invert < p.us_invert:
            continue
        out.append(
            Finding(
                check="civil.flow_direction",
                category="civil",
                severity=Severity.critical,
                title="Adverse or zero grade",
                subject=subject_pipe(p, ctx.net),
                summary=f"Downstream invert {p.ds_invert:.3f} is not lower than upstream invert {p.us_invert:.3f}.",
                evidence=pipe_evidence(p, "us_invert", "ds_invert"),
                calculation=f"fall = {p.us_invert:.3f} − {p.ds_invert:.3f} = {p.us_invert - p.ds_invert:.3f} m",
                reasoning="A gravity pipe must fall in the direction of flow. Either the levels are wrong or the assumed flow direction is.",
                action="Check invert levels and flow direction.",
            )
        )
    return out


@check("standards.cover")
def cover(ctx: Ctx) -> list[Finding]:
    out = []
    for p in _proposed(ctx):
        od = ctx.pipe_od_mm(p)
        if od is None:
            continue
        rule = ctx.rule(f"min_cover_m.{p.location}") or ctx.rule("min_cover_m.road")
        if rule is None:
            continue
        min_cover = float(rule.value)
        for end, sid, inv in (("upstream", p.from_id, p.us_invert), ("downstream", p.to_id, p.ds_invert)):
            s = ctx.net.structures.get(sid or "")
            if s is None or s.surface_level is None or inv is None:
                continue
            if s.kind in ("headwall", "endwall", "outfall"):
                continue  # pipe daylights at an outlet structure; cover is not meaningful there
            crown = inv + od / 1000.0 - (od - p.diameter_mm) / 2000.0  # invert is inside; add bore + one wall
            cov = s.surface_level - crown
            if cov >= min_cover:
                continue
            short = min_cover - cov
            out.append(
                Finding(
                    check="standards.cover",
                    category="standards",
                    severity=Severity.critical if short > 0.15 else Severity.major,
                    title="Insufficient cover",
                    subject=f"{subject_pipe(p, ctx.net)} ({end} end)",
                    summary=f"DN{p.diameter_mm} {p.material or ''} has {cov * 1000:.0f} mm cover at {s.label}; {p.location.replace('_', ' ')} minimum is {min_cover * 1000:.0f} mm.",
                    evidence=pipe_evidence(p, "us_invert" if end == "upstream" else "ds_invert", "diameter_mm") + struct_evidence(s, "surface_level"),
                    values={"surface level": s.surface_level, "invert": inv, "DN (mm)": p.diameter_mm, "OD used (mm)": od, "location": p.location},
                    calculation=(
                        f"crown (outside) = IL + DN + wall = {inv:.3f} + {p.diameter_mm / 1000:.3f} + {(od - p.diameter_mm) / 2000:.3f} = {crown:.3f}\n"
                        f"cover = SL − crown = {s.surface_level:.3f} − {crown:.3f} = {cov:.3f} m"
                    ),
                    requirement=rule.requirement(),
                    reasoning="Cover is checked here at the structure, using the structure surface level. "
                    "If the pipe is not in the assumed location type, set the pipe location override and re-run.",
                    action="Lower the pipe, confirm the cover definition used by the authority, or specify protection (e.g. concrete encasement / higher class) with approval.",
                    confidence=Confidence.high if rule.verified else Confidence.medium,
                )
            )
        if f := _cover_between(ctx, p, od, rule):
            out.append(f)
    return out


def _cover_between(ctx: Ctx, p, od: float, rule) -> Finding | None:
    """Cover at surface levels shown between the structures (long-section surface band).

    The pipe invert at each point is interpolated linearly between the two end inverts.
    One finding per pipe, at the point with the least cover.
    """
    if not p.surface_points or p.us_invert is None or p.ds_invert is None:
        return None
    a, b = ctx.net.structures.get(p.from_id or ""), ctx.net.structures.get(p.to_id or "")
    span = abs(b.chainage - a.chainage) if a and b and a.chainage is not None and b.chainage is not None else p.length_m
    if not span:
        return None
    min_cover = float(rule.value)
    wall = (od - p.diameter_mm) / 2000.0
    rows, worst = [], None
    for pt in p.surface_points:
        inv = p.us_invert - (p.us_invert - p.ds_invert) * min(pt.dist_m / span, 1.0)
        crown = inv + p.diameter_mm / 1000.0 + wall
        cov = pt.level - crown
        if cov < min_cover:
            rows.append((pt, inv, crown, cov))
            if worst is None or cov < worst[3]:
                worst = (pt, inv, crown, cov)
    if worst is None:
        return None
    pt, inv, crown, cov = worst
    short = min_cover - cov
    where = f"{pt.dist_m:.1f} m downstream of {a.label if a else p.from_id}"
    others = f" ({len(rows)} of {len(p.surface_points)} surface points along the pipe are below minimum)" if len(rows) > 1 else ""
    return Finding(
        check="standards.cover",
        category="standards",
        severity=Severity.critical if short > 0.15 else Severity.major,
        title="Insufficient cover between structures",
        subject=f"{subject_pipe(p, ctx.net)} (along pipe)",
        summary=f"DN{p.diameter_mm} {p.material or ''} has {cov * 1000:.0f} mm cover {where}; "
        f"{p.location.replace('_', ' ')} minimum is {min_cover * 1000:.0f} mm{others}.",
        evidence=[e for e in [pt.evidence] if e] + pipe_evidence(p, "us_invert", "ds_invert"),
        values={"surface level": pt.level, "distance from upstream (m)": pt.dist_m, "interpolated invert": round(inv, 3), "DN (mm)": p.diameter_mm, "OD used (mm)": od},
        calculation=(
            f"invert at {pt.dist_m:.1f} m = {p.us_invert:.3f} − ({p.us_invert:.3f} − {p.ds_invert:.3f}) × {pt.dist_m:.1f}/{span:.1f} = {inv:.3f}\n"
            f"crown (outside) = {inv:.3f} + {p.diameter_mm / 1000:.3f} + {wall:.3f} = {crown:.3f}\n"
            f"cover = SL − crown = {pt.level:.3f} − {crown:.3f} = {cov:.3f} m"
        ),
        requirement=rule.requirement(),
        reasoning="The surface level comes from the long-section finished surface band between the structures. "
        "The invert is assumed to grade uniformly between the structure inverts.",
        action="Lower the pipe through the low point, adjust the finished surface, or specify protection with approval.",
        confidence=Confidence.high if rule.verified else Confidence.medium,
    )


def _cover_range(ctx: Ctx, p, od: float):
    """(least, greatest) cover along a pipe, each as (cover, where), from the structure ends and
    any long-section surface points between them. Ends at outlet structures are skipped."""
    wall = (od - p.diameter_mm) / 2000.0
    pts = []
    for sid, inv in ((p.from_id, p.us_invert), (p.to_id, p.ds_invert)):
        s = ctx.net.structures.get(sid or "")
        if s is None or s.surface_level is None or inv is None or s.kind in ("headwall", "endwall", "outfall"):
            continue
        pts.append((s.surface_level - (inv + p.diameter_mm / 1000.0 + wall), f"at {s.label}"))
    a, b = ctx.net.structures.get(p.from_id or ""), ctx.net.structures.get(p.to_id or "")
    span = abs(b.chainage - a.chainage) if a and b and a.chainage is not None and b.chainage is not None else p.length_m
    if p.surface_points and span and p.us_invert is not None and p.ds_invert is not None:
        for pt in p.surface_points:
            inv = p.us_invert - (p.us_invert - p.ds_invert) * min(pt.dist_m / span, 1.0)
            pts.append((pt.level - (inv + p.diameter_mm / 1000.0 + wall), f"{pt.dist_m:.1f} m downstream of {a.label if a else p.from_id}"))
    if not pts:
        return None
    return min(pts), max(pts)


def _class_number(pipe_class: str | None) -> int | None:
    digits = "".join(ch for ch in (pipe_class or "") if ch.isdigit())
    return int(digits) if digits and not (pipe_class or "").upper().startswith("SN") else None


@check("standards.pipe_class")
def pipe_class(ctx: Ctx) -> list[Finding]:
    """Screening check of reinforced concrete pipe load class against cover (AS/NZS 3725 style).

    The profile gives, per location, bands of [min cover, max cover, minimum class]. Cover
    outside every band (very deep) asks for specific structural design.
    """
    rule = ctx.rule("pipe_class.rcp_min_class")
    if rule is None or not isinstance(rule.value, dict):
        return []
    out = []
    for p in _proposed(ctx):
        if (p.material or "").upper() not in ("RCP", "FRC") or not p.diameter_mm:
            continue
        bands = rule.value.get(p.location) or rule.value.get("default")
        od = ctx.pipe_od_mm(p)
        rng = _cover_range(ctx, p, od) if bands and od else None
        if rng is None:
            continue
        have = _class_number(p.pipe_class)
        need, why = 0, None
        for cov, where in rng:
            band = next(((lo, hi, c) for lo, hi, c in bands if lo <= cov < hi), None)
            if band is None and cov < min(lo for lo, _, _ in bands):
                band = min(bands)  # cover below the table (or negative): shallowest band applies
            if band is None:
                if cov >= max(hi for _, hi, _ in bands):
                    out.append(
                        Finding(
                            check="standards.pipe_class",
                            category="standards",
                            severity=Severity.check,
                            title="Cover beyond the pipe class table – specific design needed",
                            subject=subject_pipe(p, ctx.net),
                            summary=f"{cov:.2f} m cover {where} is deeper than the profile's class table covers "
                            f"({max(hi for _, hi, _ in bands):.1f} m).",
                            evidence=pipe_evidence(p, "pipe_class", "diameter_mm", "us_invert", "ds_invert"),
                            values={"cover (m)": round(cov, 3), "class": p.pipe_class, "location": p.location},
                            requirement=rule.requirement(),
                            action="Confirm the pipe class and installation type by structural design to AS/NZS 3725.",
                            confidence=Confidence.medium,
                        )
                    )
                continue
            if band[2] > need:
                need, why = band[2], (cov, where, band)
        if not need or (have is not None and have >= need):
            continue
        cov, where, (lo, hi, c) = why
        table = "; ".join(f"{lo:.2f}–{hi:.2f} m → class {c}" for lo, hi, c in bands)
        out.append(
            Finding(
                check="standards.pipe_class",
                category="standards",
                severity=Severity.major if have is not None else Severity.info,
                title="Pipe class not specified" if have is None else "Pipe class may be too low for the cover",
                subject=subject_pipe(p, ctx.net),
                summary=(f"DN{p.diameter_mm} {p.material} " + (f"class {p.pipe_class}" if have is not None else "has no class shown")
                         + f"; {cov:.2f} m cover {where} in {p.location.replace('_', ' ')} calls for at least class {need}."),
                evidence=pipe_evidence(p, "pipe_class", "diameter_mm", "us_invert", "ds_invert"),
                values={"class shown": p.pipe_class, "governing cover (m)": round(cov, 3), "location": p.location,
                        "least / greatest cover (m)": f"{rng[0][0]:.2f} / {rng[1][0]:.2f}"},
                calculation=f"cover {cov:.3f} m is in band {lo:.2f}–{hi:.2f} m → minimum class {c}\nclass table ({p.location}): {table}",
                requirement=rule.requirement(),
                reasoning="A screening table of minimum load class by cover and location stands in for the AS/NZS 3725 "
                "load calculation (traffic loading governs at shallow cover, soil load when deep). It assumes the "
                "standard installation support type; the project's structural design governs.",
                action="Increase the pipe class, or confirm the class by AS/NZS 3725 calculation for the installation type specified.",
                confidence=Confidence.high if rule.verified else Confidence.medium,
            )
        )
    return out


@check("standards.min_diameter")
def min_diameter(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("min_diameter_mm")
    if not rule:
        return []
    out = []
    for p in _proposed(ctx):
        if p.diameter_mm and p.diameter_mm < float(rule.value):
            out.append(
                Finding(
                    check="standards.min_diameter",
                    category="standards",
                    severity=Severity.major,
                    title="Pipe smaller than minimum diameter",
                    subject=subject_pipe(p, ctx.net),
                    summary=f"DN{p.diameter_mm} is below the {rule.value} mm minimum.",
                    evidence=pipe_evidence(p, "diameter_mm"),
                    requirement=rule.requirement(),
                    action="Upsize, or confirm the pipe is a property connection / exempt from the minimum.",
                    confidence=Confidence.high if rule.verified else Confidence.medium,
                )
            )
    return out


@check("standards.grade_limits")
def grade_limits(ctx: Ctx) -> list[Finding]:
    rmin, rmax = ctx.rule("min_grade_pct"), ctx.rule("max_grade_pct")
    out = []
    for p in _proposed(ctx):
        g = p.calc_grade_pct if p.calc_grade_pct is not None else p.grade_pct
        if g is None or g <= 0:
            continue  # adverse grade is reported by civil.flow_direction
        g = round(g, 3)  # 0.55 m over 110 m is 0.5%, not 0.4999...%
        for rule, bad, word in ((rmin, lambda g, v: g < v, "below minimum"), (rmax, lambda g, v: g > v, "above maximum")):
            if rule and bad(g, float(rule.value)):
                out.append(
                    Finding(
                        check="standards.grade_limits",
                        category="standards",
                        severity=Severity.check,
                        title=f"Grade {word}",
                        subject=subject_pipe(p, ctx.net),
                        summary=f"Grade {g:.2f}% is {word} ({rule.value}%).",
                        evidence=pipe_evidence(p, "grade_pct", "us_invert", "ds_invert"),
                        requirement=rule.requirement(),
                        calculation=f"grade from inverts = {fmt(p.calc_grade_pct, 3)}%, stated = {fmt(p.grade_pct, 3)}%",
                        action="Confirm grade is acceptable (velocity check) or regrade." if word == "below minimum" else "Consider anchor blocks / drop structures, or regrade.",
                        confidence=Confidence.high if rule.verified else Confidence.medium,
                    )
                )
    return out


@check("standards.pipe_length")
def pipe_length(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("max_pipe_length_m")
    if not rule:
        return []
    out = []
    for p in _proposed(ctx):
        if p.length_m and p.length_m > float(rule.value):
            out.append(
                Finding(
                    check="standards.pipe_length",
                    category="standards",
                    severity=Severity.major,
                    title="Distance between access structures exceeds maximum",
                    subject=subject_pipe(p, ctx.net),
                    summary=f"{p.length_m:.1f} m between structures; maximum {rule.value} m.",
                    evidence=pipe_evidence(p, "length_m", "chainage_length"),
                    requirement=rule.requirement(),
                    action="Add an intermediate access structure or confirm the authority accepts the spacing for this pipe size.",
                    confidence=Confidence.high if rule.verified else Confidence.medium,
                )
            )
    return out


@check("civil.diameter_reduction")
def diameter_reduction(ctx: Ctx) -> list[Finding]:
    out = []
    net = ctx.net
    for p in _proposed(ctx):
        if not p.diameter_mm:
            continue
        for up in net.incoming(p.from_id or ""):
            if up.diameter_mm and up.diameter_mm > p.diameter_mm:
                s = net.structures.get(p.from_id or "")
                out.append(
                    Finding(
                        check="civil.diameter_reduction",
                        category="civil",
                        severity=Severity.major,
                        title="Pipe size reduces downstream",
                        subject=s.label if s else p.from_id or "",
                        summary=f"DN{up.diameter_mm} upstream discharges into DN{p.diameter_mm} downstream at {s.label if s else p.from_id}.",
                        evidence=pipe_evidence(up, "diameter_mm") + pipe_evidence(p, "diameter_mm"),
                        reasoning="Reducing pipe size downstream creates a blockage risk and is not normally accepted, even where the smaller pipe has adequate capacity on a steeper grade.",
                        action="Confirm the sizes; maintain or increase size downstream unless specifically approved.",
                    )
                )
    return out


@check("civil.structure_drop")
def structure_drop(ctx: Ctx) -> list[Finding]:
    """Outlet higher than inlet, and obvert (crown) alignment when pipe size increases."""
    out = []
    net = ctx.net
    for s in net.structures.values():
        outs = net.outgoing(s.id)
        if len(outs) != 1:
            continue
        o = outs[0]
        if o.us_invert is None:
            continue
        for i in net.incoming(s.id):
            if i.ds_invert is None or i.status == Status.existing and o.status == Status.existing:
                continue
            if o.us_invert > i.ds_invert + 0.001:
                out.append(
                    Finding(
                        check="civil.structure_drop",
                        category="civil",
                        severity=Severity.critical,
                        title="Outlet invert higher than inlet invert",
                        subject=s.label,
                        summary=f"At {s.label} the outlet IL {o.us_invert:.3f} is {1000 * (o.us_invert - i.ds_invert):.0f} mm above the inlet IL {i.ds_invert:.3f}.",
                        evidence=pipe_evidence(i, "ds_invert") + pipe_evidence(o, "us_invert"),
                        calculation=f"drop = inlet IL − outlet IL = {i.ds_invert:.3f} − {o.us_invert:.3f} = {i.ds_invert - o.us_invert:.3f} m",
                        reasoning="Water would pond in the structure below the outlet.",
                        action="Check levels at the structure.",
                    )
                )
            elif o.diameter_mm and i.diameter_mm and o.diameter_mm > i.diameter_mm and ctx.val("obvert_match_required", True):
                in_obv = i.ds_invert + i.diameter_mm / 1000
                out_obv = o.us_invert + o.diameter_mm / 1000
                if out_obv > in_obv + 0.001:
                    rule = ctx.rule("obvert_match_required")
                    out.append(
                        Finding(
                            check="civil.structure_drop",
                            category="civil",
                            severity=Severity.check,
                            title="Outlet obvert above inlet obvert",
                            subject=s.label,
                            summary=f"Pipe size increases DN{i.diameter_mm} → DN{o.diameter_mm} at {s.label} but the outlet obvert is {1000 * (out_obv - in_obv):.0f} mm higher than the inlet obvert.",
                            evidence=pipe_evidence(i, "ds_invert", "diameter_mm") + pipe_evidence(o, "us_invert", "diameter_mm"),
                            calculation=f"inlet obvert = {i.ds_invert:.3f} + {i.diameter_mm / 1000:.3f} = {in_obv:.3f}; outlet obvert = {o.us_invert:.3f} + {o.diameter_mm / 1000:.3f} = {out_obv:.3f}",
                            requirement=rule.requirement() if rule else None,
                            reasoning="Matching obverts (crowns) avoids the larger outlet backing water up the smaller inlet.",
                            action=f"Consider dropping the outlet invert by {1000 * (out_obv - in_obv):.0f} mm, or confirm with an HGL check.",
                            confidence=Confidence.medium,
                        )
                    )
    return out


@check("civil.structure_depth")
def structure_depth(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("max_structure_depth_m")
    if not rule:
        return []
    out = []
    for s in ctx.net.structures.values():
        if s.status == Status.existing or s.surface_level is None:
            continue
        invs = [v for v in (s.invert_out, s.invert_in) if v is not None]
        if not invs:
            continue
        d = s.surface_level - min(invs)
        if d > float(rule.value):
            out.append(
                Finding(
                    check="civil.structure_depth",
                    category="civil",
                    severity=Severity.check,
                    title="Deep structure",
                    subject=s.label,
                    summary=f"{s.label} is {d:.2f} m deep (surface to invert).",
                    evidence=struct_evidence(s, "surface_level", "invert_out", "invert_in"),
                    calculation=f"{s.surface_level:.3f} − {min(invs):.3f} = {d:.3f} m",
                    requirement=rule.requirement(),
                    action="Confirm structure design (step irons/landings, structural class), constructability and whether the line could be shallower.",
                    confidence=Confidence.medium,
                )
            )
    return out
