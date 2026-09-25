"""Check registry and shared helpers.

A check is a plain function `(ctx) -> list[Finding]` registered with
@check("category.name"). Checks must only read the design model and the
standards profile, and must cite evidence and the rule they apply.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..model import Evidence, Finding, Pipe, Project, ReviewSettings, Structure
from ..standards.library import Profile, Rule

CheckFn = Callable[["Ctx"], list[Finding]]
REGISTRY: dict[str, CheckFn] = {}


def check(name: str) -> Callable[[CheckFn], CheckFn]:
    def deco(fn: CheckFn) -> CheckFn:
        REGISTRY[name] = fn
        return fn

    return deco


@dataclass
class Ctx:
    project: Project
    profile: Profile
    settings: ReviewSettings

    @property
    def net(self):
        return self.project.network

    def rule(self, parameter: str) -> Rule | None:
        return self.profile.rule(parameter)

    def val(self, parameter: str, default=None):
        return self.profile.value(parameter, default)

    def tol(self, name: str, default: float) -> float:
        return float(self.profile.value(f"tolerance.{name}", default))

    def pipe_od_mm(self, p: Pipe) -> float | None:
        if not p.diameter_mm:
            return None
        table = self.val(f"pipe_od_mm.{(p.material or '').upper()}")
        if isinstance(table, dict):
            if p.diameter_mm in table:
                return float(table[p.diameter_mm])
            if str(p.diameter_mm) in table:
                return float(table[str(p.diameter_mm)])
        return p.diameter_mm * 1.1


def subject_pipe(p: Pipe, net) -> str:
    a = net.structures.get(p.from_id or "")
    b = net.structures.get(p.to_id or "")
    return f"Pipe {a.label if a else p.from_id} → {b.label if b else p.to_id}"


def subject_struct(s: Structure) -> str:
    return s.label


def pipe_evidence(p: Pipe, *attrs: str) -> list[Evidence]:
    ev: list[Evidence] = []
    for a in attrs or ("diameter_mm",):
        ev.extend(p.evidence_for(a))
    if not ev and (fe := p.first_evidence()):
        ev.append(fe)
    return _dedupe(ev)


def struct_evidence(s: Structure, *attrs: str) -> list[Evidence]:
    ev: list[Evidence] = []
    for a in attrs:
        ev.extend(s.evidence_for(a))
    if not ev and (fe := s.first_evidence()):
        ev.append(fe)
    return _dedupe(ev)


def _dedupe(evs: list[Evidence]) -> list[Evidence]:
    seen, out = set(), []
    for e in evs:
        k = (e.file_index, e.page, e.bbox, e.text)
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out


def fmt(v, nd=3) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)
