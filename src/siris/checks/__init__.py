from __future__ import annotations

import logging

from ..model import SEVERITY_ORDER, Finding, Project, ReviewSettings, Severity
from ..standards.library import Profile
from . import consistency, geometry, hydraulic  # noqa: F401  (register checks)
from .base import REGISTRY, Ctx

log = logging.getLogger(__name__)

ID_PREFIX = {
    "drafting": "DR",
    "arithmetic": "AR",
    "civil": "CV",
    "standards": "ST",
    "hydraulic": "HY",
    "optimisation": "OPT",
    "ai": "AI",
}


def run_checks(project: Project, profile: Profile, settings: ReviewSettings) -> list[Finding]:
    ctx = Ctx(project=project, profile=profile, settings=settings)
    findings: list[Finding] = []
    for name, fn in REGISTRY.items():
        try:
            findings.extend(fn(ctx))
        except Exception as e:  # a broken check must not sink the review
            log.exception("check %s failed", name)
            findings.append(
                Finding(
                    check=name,
                    category="drafting",
                    severity=Severity.info,
                    title="Check failed to run",
                    subject=name,
                    summary=f"Internal error in check {name}: {e}",
                    confidence="low",
                )
            )
    return findings


def finalise(findings: list[Finding], settings: ReviewSettings) -> list[Finding]:
    """Sort, number (findings without an id), fingerprint, and apply the engineer's saved dispositions."""
    rank = {s: i for i, s in enumerate(SEVERITY_ORDER)}
    findings.sort(key=lambda f: (rank[f.severity], f.category, f.subject))
    counters: dict[str, int] = {}
    for f in findings:
        if not f.id:  # AI findings arrive already numbered (AI-xxx)
            prefix = "OPT" if f.severity == Severity.optimisation else ID_PREFIX.get(f.category, "GN")
            counters[prefix] = counters.get(prefix, 0) + 1
            f.id = f"{prefix}-{counters[prefix]:03d}"
        f.fingerprint = f.fingerprint or f.make_fingerprint()
        d = settings.dispositions.get(f.fingerprint)
        if d:
            f.disposition = d.get("status", "open")  # type: ignore[assignment]
            f.disposition_note = d.get("note")
    return findings
