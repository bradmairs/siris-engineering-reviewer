"""'Dumb mistakes': drawing-set consistency and completeness."""

from __future__ import annotations

from collections import defaultdict

from ..model import Confidence, Finding, Severity, Status
from .base import Ctx, check, fmt, pipe_evidence, struct_evidence, subject_pipe

LEVEL_ATTRS = {"surface_level": "surface level", "invert_out": "outlet invert level"}
PIPE_ATTRS = {"diameter_mm": "diameter", "material": "material", "pipe_class": "pipe class", "grade_pct": "grade"}


def _conf(obs) -> Confidence:
    """A disagreement involving a value read from an image may just be a misread."""
    return Confidence.low if any(o.evidence.source == "vision" for o in obs) else Confidence.high


@check("drafting.level_mismatch")
def level_mismatch(ctx: Ctx) -> list[Finding]:
    """The same structure level shown differently in two places (plan vs long section, or two sheets)."""
    tol = ctx.tol("level_m", 0.005)
    out = []
    for s in ctx.net.structures.values():
        for attr, label in LEVEL_ATTRS.items():
            obs = [o for o in s.observations if o.attr == attr]
            vals = sorted({round(float(o.value), 3) for o in obs})
            if len(vals) < 2 or vals[-1] - vals[0] <= tol:
                continue
            diff = vals[-1] - vals[0]
            readings = "; ".join(f"{o.evidence.label()}: {o.value:.3f}" for o in obs)
            out.append(
                Finding(
                    check="drafting.level_mismatch",
                    category="drafting",
                    severity=Severity.major if diff >= 0.05 else Severity.check,
                    title=f"{label.capitalize()} differs between sheets",
                    subject=s.label,
                    summary=f"{s.label} {label} is shown as {', '.join(f'{v:.3f}' for v in vals)} — a {diff * 1000:.0f} mm discrepancy.",
                    evidence=[o.evidence for o in obs],
                    values={o.evidence.label(): o.value for o in obs},
                    calculation=f"max − min = {vals[-1]:.3f} − {vals[0]:.3f} = {diff:.3f} m (tolerance {tol:.3f} m)",
                    reasoning=f"Readings: {readings}. The same physical level should be identical on every sheet.",
                    action="Confirm the correct level and update the drawing(s) that are wrong. Check any downstream grades/covers computed from it.",
                    confidence=_conf(obs),
                )
            )
    return out


@check("drafting.pipe_mismatch")
def pipe_mismatch(ctx: Ctx) -> list[Finding]:
    """Pipe size / material / class / grade labelled differently in two places."""
    out = []
    gtol = ctx.tol("grade_pct", 0.02)
    for p in ctx.net.pipes:
        for attr, label in PIPE_ATTRS.items():
            obs = [o for o in p.observations if o.attr == attr]
            vals = {o.value for o in obs}
            if len(vals) < 2:
                continue
            if attr == "grade_pct" and max(vals) - min(vals) <= gtol:
                continue
            out.append(
                Finding(
                    check="drafting.pipe_mismatch",
                    category="drafting",
                    severity=Severity.major if attr in ("diameter_mm", "pipe_class") else Severity.check,
                    title=f"Pipe {label} differs between sheets",
                    subject=subject_pipe(p, ctx.net),
                    summary=f"{subject_pipe(p, ctx.net)} {label} is labelled {' / '.join(str(v) for v in sorted(vals, key=str))}.",
                    evidence=[o.evidence for o in obs],
                    values={o.evidence.label(): o.value for o in obs},
                    reasoning="The plan and long section (or two sheets) describe the same pipe differently.",
                    action=f"Confirm the intended {label} and correct the inconsistent label.",
                    confidence=_conf(obs),
                )
            )
    return out


@check("drafting.duplicate_id")
def duplicate_id(ctx: Ctx) -> list[Finding]:
    out = []
    for s in ctx.net.structures.values():
        per_page = defaultdict(list)
        for o in s.observations:
            if o.attr == "plan_label":
                per_page[(o.evidence.file_index, o.evidence.page)].append(o)
        for obs in per_page.values():
            if len(obs) > 1:
                out.append(
                    Finding(
                        check="drafting.duplicate_id",
                        category="drafting",
                        severity=Severity.major,
                        title="Structure number used more than once",
                        subject=s.label,
                        summary=f"{s.label} is labelled {len(obs)} times on {obs[0].evidence.label()}.",
                        evidence=[o.evidence for o in obs],
                        reasoning="Two labels with the same number on one plan usually means a copy/paste error or a missed renumber.",
                        action="Confirm whether these are the same structure; renumber if not.",
                        confidence=Confidence.medium,
                    )
                )
    return out


@check("drafting.missing_data")
def missing_data(ctx: Ctx) -> list[Finding]:
    out = []
    for s in ctx.net.structures.values():
        if s.status == Status.existing:
            continue
        missing = []
        if s.surface_level is None:
            missing.append("surface level")
        if s.invert_out is None and s.invert_in is None:
            missing.append("invert level")
        if missing:
            out.append(
                Finding(
                    check="drafting.missing_data",
                    category="drafting",
                    severity=Severity.info,
                    title="Structure missing levels",
                    subject=s.label,
                    summary=f"No {' or '.join(missing)} found for {s.label}.",
                    evidence=struct_evidence(s, "plan_label", "label"),
                    reasoning="Either the drawing does not show it or extraction could not read it.",
                    action="Check the drawing shows the level; if it does, add it in the model editor so the geometric checks can run.",
                    confidence=Confidence.medium,
                )
            )
    for p in ctx.net.pipes:
        if p.status == Status.existing:
            continue
        missing = [n for n, v in (("diameter", p.diameter_mm), ("material", p.material), ("grade", p.grade_pct)) if v is None]
        if missing:
            out.append(
                Finding(
                    check="drafting.missing_data",
                    category="drafting",
                    severity=Severity.info,
                    title="Pipe missing attributes",
                    subject=subject_pipe(p, ctx.net),
                    summary=f"No {', '.join(missing)} shown for {subject_pipe(p, ctx.net)}.",
                    evidence=pipe_evidence(p, "us_invert", "ds_invert", "diameter_mm"),
                    action="Label the pipe fully (size, material, class, grade) on the plan and long section.",
                    confidence=Confidence.medium,
                )
            )
    return out


@check("drafting.plan_vs_longsection")
def plan_vs_longsection(ctx: Ctx) -> list[Finding]:
    """Structures that appear on the long sections but not on any plan, or vice versa."""
    has_plan = any(sh.kind == "plan" for sh in ctx.project.sheets)
    has_ls = any(sh.kind == "long_section" for sh in ctx.project.sheets)
    if not (has_plan and has_ls):
        return []
    out = []
    for s in ctx.net.structures.values():
        srcs = {o.evidence.source for o in s.observations}
        if "long_section" in srcs and "plan" not in srcs:
            what, where = "long section", "plan"
        elif "plan" in srcs and "long_section" not in srcs and s.status != Status.existing and (ctx.net.incoming(s.id) or ctx.net.outgoing(s.id)):
            what, where = "plan", "long section"
        else:
            continue
        out.append(
            Finding(
                check="drafting.plan_vs_longsection",
                category="drafting",
                severity=Severity.check,
                title=f"Structure on {what} but not found on {where}",
                subject=s.label,
                summary=f"{s.label} is shown on the {what} but could not be found on any {where} in the set.",
                evidence=struct_evidence(s, "label", "plan_label"),
                reasoning="Every proposed structure in the network would normally appear on both the plan and a long section.",
                action=f"Confirm {s.label} is labelled on the {where} (or that it has been deliberately omitted).",
                confidence=Confidence.medium,
            )
        )
    return out


@check("drafting.references")
def references(ctx: Ctx) -> list[Finding]:
    """Detail and drawing references that point at something not in the set."""
    out = []
    defined = {d for sh in ctx.project.sheets for d in sh.details_defined}
    numbers = {sh.number for sh in ctx.project.sheets if sh.number}
    for sh in ctx.project.sheets:
        for detail, on_sheet, ev in sh.detail_refs:
            if on_sheet and numbers and on_sheet not in numbers:
                out.append(
                    Finding(
                        check="drafting.references",
                        category="drafting",
                        severity=Severity.info,
                        title="Detail references a drawing not in the uploaded set",
                        subject=f"Detail {detail}/{on_sheet}",
                        summary=f"{sh.name} refers to detail {detail} on {on_sheet}, which is not in this upload.",
                        evidence=[ev],
                        action=f"Upload {on_sheet} to check it, or confirm the drawing number is correct.",
                        confidence=Confidence.medium,
                    )
                )
            elif (not on_sheet or on_sheet in numbers) and detail not in defined:
                out.append(
                    Finding(
                        check="drafting.references",
                        category="drafting",
                        severity=Severity.check,
                        title="Referenced detail not found",
                        subject=f"Detail {detail}",
                        summary=f"{sh.name} refers to detail {detail}{' on ' + on_sheet if on_sheet else ''}, but no detail {detail} was found in the set.",
                        evidence=[ev],
                        reasoning=f"Details defined in the set: {', '.join(sorted(defined)) or 'none found'}.",
                        action="Add the detail or correct the reference.",
                        confidence=Confidence.medium,
                    )
                )
        for ref, ev in sh.sheet_refs:
            if numbers and ref not in numbers:
                out.append(
                    Finding(
                        check="drafting.references",
                        category="drafting",
                        severity=Severity.info,
                        title="Referenced drawing not in uploaded set",
                        subject=f"Drawing {ref}",
                        summary=f"{sh.name} refers to drawing {ref}, which is not in this upload.",
                        evidence=[ev],
                        action=f"Confirm {ref} exists in the full set and the number is correct.",
                        confidence=Confidence.low,
                    )
                )
    return out


@check("drafting.title_block")
def title_block(ctx: Ctx) -> list[Finding]:
    out = []
    by_number = defaultdict(list)
    for sh in ctx.project.sheets:
        if sh.number:
            by_number[sh.number].append(sh)
    for num, sheets in by_number.items():
        if len(sheets) > 1:
            out.append(
                Finding(
                    check="drafting.title_block",
                    category="drafting",
                    severity=Severity.check,
                    title="Drawing number used on more than one sheet",
                    subject=num,
                    summary=f"Drawing number {num} appears on {len(sheets)} sheets: {', '.join(f'{s.file} p{s.page + 1}' for s in sheets)}.",
                    action="Check the title blocks.",
                    confidence=Confidence.medium,
                )
            )
    revs = {sh.revision for sh in ctx.project.sheets if sh.revision}
    missing = [sh for sh in ctx.project.sheets if sh.kind in ("plan", "long_section", "details") and not sh.revision]
    if missing:
        out.append(
            Finding(
                check="drafting.title_block",
                category="drafting",
                severity=Severity.info,
                title="Revision not found in title block",
                subject="Title blocks",
                summary=f"No revision could be read on: {', '.join(sh.name for sh in missing)}.",
                reasoning=f"Revisions found elsewhere in the set: {', '.join(sorted(revs)) or 'none'}.",
                action="Confirm each sheet carries the current revision.",
                confidence=Confidence.low,
            )
        )
    return out


@check("drafting.connectivity")
def connectivity(ctx: Ctx) -> list[Finding]:
    """Network topology problems: loops, structures with more than one outlet, orphan structures."""
    net = ctx.net
    out = []
    for s in net.structures.values():
        outs = net.outgoing(s.id)
        if len(outs) > 1:
            out.append(
                Finding(
                    check="drafting.connectivity",
                    category="drafting",
                    severity=Severity.check,
                    title="Structure has more than one outlet pipe",
                    subject=s.label,
                    summary=f"{s.label} discharges to {', '.join(net.structures[p.to_id].label for p in outs if p.to_id in net.structures)}.",
                    evidence=struct_evidence(s, "invert_out", "label", "plan_label"),
                    reasoning="Stormwater networks are normally dendritic (one outlet per structure). Two outlets can mean a flow-direction or labelling error, or an intentional split/overflow that needs design justification.",
                    action="Confirm flow direction of the connected pipes.",
                    confidence=Confidence.medium,
                )
            )
        if not outs and not net.incoming(s.id) and s.status != Status.existing:
            out.append(
                Finding(
                    check="drafting.connectivity",
                    category="drafting",
                    severity=Severity.info,
                    title="Structure not connected to any pipe",
                    subject=s.label,
                    summary=f"No pipe could be associated with {s.label}.",
                    evidence=struct_evidence(s, "plan_label", "label"),
                    reasoning="Either the structure is genuinely unconnected, or extraction could not link its pipes (e.g. no long section and unlabelled pipes).",
                    action="Check the connection is shown and labelled.",
                    confidence=Confidence.low,
                )
            )
    # loops
    adj = defaultdict(list)
    for p in net.pipes:
        if p.from_id and p.to_id:
            adj[p.from_id].append(p.to_id)
    state: dict[str, int] = {}
    cycles: list[list[str]] = []

    def dfs(u: str, path: list[str]):
        state[u] = 1
        path.append(u)
        for v in adj[u]:
            if state.get(v) == 1:
                cycles.append(path[path.index(v):] + [v])
            elif v not in state:
                dfs(v, path)
        path.pop()
        state[u] = 2

    for u in list(adj):
        if u not in state:
            dfs(u, [])
    for cyc in cycles:
        labels = [net.structures[x].label if x in net.structures else x for x in cyc]
        out.append(
            Finding(
                check="drafting.connectivity",
                category="drafting",
                severity=Severity.major,
                title="Flow path forms a loop",
                subject=" → ".join(labels),
                summary=f"Following pipes downstream returns to the start: {' → '.join(labels)}.",
                reasoning="A gravity network cannot flow in a circle; at least one pipe has its direction or levels wrong.",
                action="Check invert levels / flow arrows around the loop.",
            )
        )
    return out
