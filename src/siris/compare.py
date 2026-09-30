"""Compare a review with an earlier review of the same design (e.g. Rev A vs Rev B).

Findings are matched by fingerprint (check + subject + title), which stays the
same across re-runs even when finding IDs change. Design values are matched by
structure / pipe id.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .model import Review

STRUCT_FIELDS = {"surface_level": "surface level", "invert_in": "IL in", "invert_out": "IL out", "depth": "depth (stated)"}
PIPE_FIELDS = {
    "diameter_mm": "DN",
    "material": "material",
    "pipe_class": "class",
    "grade_pct": "grade (stated)",
    "length_m": "length",
    "us_invert": "US IL",
    "ds_invert": "DS IL",
    "design_flow_m3s": "design flow",
}
LEVEL_TOL = 0.0005


class FindingRef(BaseModel):
    id: str
    severity: str
    title: str
    subject: str
    summary: str


class ValueChange(BaseModel):
    item: str  # "SWP3" / "Pipe SWP3-SWP4"
    field: str
    before: Any
    after: Any


class Comparison(BaseModel):
    previous_id: str
    previous_name: str
    previous_created: str
    resolved: list[FindingRef] = Field(default_factory=list)  # in previous, gone now
    new: list[FindingRef] = Field(default_factory=list)  # not in previous
    persisting: list[FindingRef] = Field(default_factory=list)
    value_changes: list[ValueChange] = Field(default_factory=list)
    added: list[str] = Field(default_factory=list)  # structures / pipes
    removed: list[str] = Field(default_factory=list)
    revisions: list[ValueChange] = Field(default_factory=list)  # per drawing number

    def headline(self) -> str:
        return (
            f"Since '{self.previous_name}': {len(self.resolved)} findings resolved, {len(self.new)} new, "
            f"{len(self.persisting)} still open; {len(self.value_changes)} design values changed."
        )


def _ref(f) -> FindingRef:
    return FindingRef(id=f.id, severity=f.severity.value, title=f.title, subject=f.subject, summary=f.summary)


def _differs(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) > LEVEL_TOL
    return a != b


def compare(previous: Review, current: Review) -> Comparison:
    cmp = Comparison(previous_id=previous.id, previous_name=previous.project.name, previous_created=previous.created)

    # findings: dismissed ones in either review don't count as open issues
    prev = {f.fingerprint: f for f in previous.findings if f.disposition != "dismissed"}
    cur = {f.fingerprint: f for f in current.findings if f.disposition != "dismissed"}
    cmp.resolved = [_ref(f) for fp, f in prev.items() if fp not in cur]
    cmp.new = [_ref(f) for fp, f in cur.items() if fp not in prev]
    cmp.persisting = [_ref(f) for fp, f in cur.items() if fp in prev]

    # design values
    pn, cn = previous.project.network, current.project.network
    for sid in sorted(set(pn.structures) | set(cn.structures)):
        a, b = pn.structures.get(sid), cn.structures.get(sid)
        if a is None:
            cmp.added.append(b.label)
            continue
        if b is None:
            cmp.removed.append(a.label)
            continue
        for fld, label in STRUCT_FIELDS.items():
            va, vb = getattr(a, fld), getattr(b, fld)
            if _differs(va, vb):
                cmp.value_changes.append(ValueChange(item=b.label, field=label, before=va, after=vb))
    pp = {p.id: p for p in pn.pipes}
    cp = {p.id: p for p in cn.pipes}
    for pid in sorted(set(pp) | set(cp)):
        a, b = pp.get(pid), cp.get(pid)
        if a is None:
            cmp.added.append(f"Pipe {pid}")
            continue
        if b is None:
            cmp.removed.append(f"Pipe {pid}")
            continue
        for fld, label in PIPE_FIELDS.items():
            va, vb = getattr(a, fld), getattr(b, fld)
            if _differs(va, vb):
                cmp.value_changes.append(ValueChange(item=f"Pipe {pid}", field=label, before=va, after=vb))

    # sheet revisions
    prev_rev = {s.number: s.revision for s in previous.project.sheets if s.number}
    for s in current.project.sheets:
        if s.number and s.number in prev_rev and prev_rev[s.number] != s.revision:
            cmp.revisions.append(ValueChange(item=s.number, field="revision", before=prev_rev[s.number], after=s.revision))
    return cmp


def carry_dispositions(previous: Review, current: Review) -> int:
    """Copy the engineer's accept/dismiss decisions from the previous review for findings
    they haven't decided on in this one. Returns how many were carried over."""
    n = 0
    for fp, d in previous.settings.dispositions.items():
        if fp not in current.settings.dispositions:
            current.settings.dispositions[fp] = dict(d)
            n += 1
    return n
