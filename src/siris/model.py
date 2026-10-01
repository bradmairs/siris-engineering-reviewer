"""The engineering design model.

This is the structured representation that sits between the PDFs and the
checkers. Extraction populates it; checks read it. Nothing downstream of
extraction should need to look at pixels or raw PDF text again, except to
cite evidence.

Units throughout:
    levels (RL)      metres AHD
    diameters        millimetres (nominal, DN)
    lengths/chainage metres
    grades           percent (positive = falls in direction of flow)
    flows            m^3/s
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------
# Evidence: where on which drawing a value came from
# --------------------------------------------------------------------------

SourceKind = Literal["plan", "long_section", "title_block", "notes", "vision", "manual", "derived"]


class Evidence(BaseModel):
    file: str | None = None  # uploaded file name
    file_index: int | None = None  # index into Project.files
    page: int | None = None  # 0-based page index within the file
    sheet: str | None = None  # drawing number if known
    bbox: tuple[float, float, float, float] | None = None  # PDF points, x0,y0,x1,y1
    text: str | None = None  # the raw text the value was read from
    source: SourceKind = "plan"

    def label(self) -> str:
        where = self.sheet or self.file or "?"
        page = f" p{self.page + 1}" if self.page is not None else ""
        return f"{where}{page} ({self.source.replace('_', ' ')})"


class Observation(BaseModel):
    """One reading of one attribute from one place in the drawing set.

    The same attribute (e.g. invert level of SWP4) is frequently shown on
    several sheets. Keeping every reading lets us detect discrepancies
    instead of silently picking one.
    """

    attr: str
    value: Any
    evidence: Evidence


# --------------------------------------------------------------------------
# Network objects
# --------------------------------------------------------------------------

_ID_RE = re.compile(r"^([A-Z]+)[\s\-_/.]*0*(\d+)([A-Z]?)$")


def normalise_id(raw: str) -> str:
    """Normalise a structure/pipe identifier so 'SWP-04', 'SWP 4' and 'swp4' match."""
    s = raw.strip().upper()
    m = _ID_RE.match(s)
    if not m:
        return re.sub(r"[\s\-_]+", "", s)
    prefix, num, suffix = m.groups()
    return f"{prefix}{int(num)}{suffix}"


class Status(str, Enum):
    proposed = "proposed"
    existing = "existing"
    unknown = "unknown"


class Structure(BaseModel):
    """A pit, maintenance hole, junction, headwall or other network node."""

    id: str  # normalised
    label: str  # as written on the drawing
    kind: str = "pit"  # pit / mh / headwall / endwall / junction / outfall
    status: Status = Status.proposed
    surface_level: float | None = None
    invert_in: float | None = None  # lowest incoming invert (if distinct)
    invert_out: float | None = None  # outlet invert
    depth: float | None = None  # stated depth to invert, if shown
    chainage: float | None = None  # along the long section it appears on
    is_outfall: bool = False
    hgl: float | None = None  # design-event water level from the HGL screening check
    observations: list[Observation] = Field(default_factory=list)

    def observe(self, attr: str, value: Any, evidence: Evidence) -> None:
        self.observations.append(Observation(attr=attr, value=value, evidence=evidence))

    def evidence_for(self, attr: str) -> list[Evidence]:
        return [o.evidence for o in self.observations if o.attr == attr]

    def first_evidence(self) -> Evidence | None:
        return self.observations[0].evidence if self.observations else None


class SurfacePoint(BaseModel):
    """Finished surface level at a point along a pipe, between its structures."""

    dist_m: float  # from the upstream structure
    level: float
    evidence: Evidence | None = None


class Pipe(BaseModel):
    id: str
    from_id: str | None = None  # upstream structure (normalised id)
    to_id: str | None = None  # downstream structure
    diameter_mm: int | None = None
    material: str | None = None  # RCP, FRC, uPVC, PE, ...
    pipe_class: str | None = None  # e.g. "2", "3", "SN8"
    grade_pct: float | None = None  # stated grade
    length_m: float | None = None  # stated length
    us_invert: float | None = None
    ds_invert: float | None = None
    design_flow_m3s: float | None = None
    location: str = "road"  # road / nature_strip / easement / open_space - drives cover rules
    status: Status = Status.proposed
    line: str | None = None  # long-section line name
    surface_points: list[SurfacePoint] = Field(default_factory=list)
    observations: list[Observation] = Field(default_factory=list)

    def observe(self, attr: str, value: Any, evidence: Evidence) -> None:
        self.observations.append(Observation(attr=attr, value=value, evidence=evidence))

    def evidence_for(self, attr: str) -> list[Evidence]:
        return [o.evidence for o in self.observations if o.attr == attr]

    def first_evidence(self) -> Evidence | None:
        return self.observations[0].evidence if self.observations else None

    @property
    def calc_grade_pct(self) -> float | None:
        if self.us_invert is None or self.ds_invert is None or not self.length_m:
            return None
        return (self.us_invert - self.ds_invert) / self.length_m * 100.0


class Network(BaseModel):
    structures: dict[str, Structure] = Field(default_factory=dict)
    pipes: list[Pipe] = Field(default_factory=list)

    def structure(self, sid: str, label: str | None = None) -> Structure:
        nid = normalise_id(sid)
        if nid not in self.structures:
            self.structures[nid] = Structure(id=nid, label=label or sid)
        return self.structures[nid]

    def pipe_between(self, a: str, b: str) -> Pipe | None:
        for p in self.pipes:
            if {p.from_id, p.to_id} == {a, b}:
                return p
        return None

    def incoming(self, sid: str) -> list[Pipe]:
        return [p for p in self.pipes if p.to_id == sid]

    def outgoing(self, sid: str) -> list[Pipe]:
        return [p for p in self.pipes if p.from_id == sid]


# --------------------------------------------------------------------------
# Sheets and project
# --------------------------------------------------------------------------


class Sheet(BaseModel):
    file: str
    file_index: int
    page: int
    number: str | None = None  # drawing number e.g. C-204
    title: str | None = None
    revision: str | None = None
    kind: str = "other"  # plan / long_section / details / notes / cover / other
    text: str = ""  # full page text, kept for the AI reviewers
    detail_refs: list[tuple[str, str | None, Evidence]] = Field(default_factory=list)  # (detail, sheet, ev)
    details_defined: list[str] = Field(default_factory=list)
    sheet_refs: list[tuple[str, Evidence]] = Field(default_factory=list)
    width: float = 0
    height: float = 0

    @property
    def name(self) -> str:
        return self.number or f"{self.file} p{self.page + 1}"


class Project(BaseModel):
    name: str = "Untitled project"
    files: list[str] = Field(default_factory=list)
    sheets: list[Sheet] = Field(default_factory=list)
    network: Network = Field(default_factory=Network)
    design_notes: list[str] = Field(default_factory=list)
    extraction_warnings: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Findings
# --------------------------------------------------------------------------


class Severity(str, Enum):
    critical = "critical"  # potential safety / compliance / design issue
    major = "major"  # requires engineering review
    check = "check"  # something looks unusual
    optimisation = "optimisation"  # possible improvement
    info = "info"  # missing / ambiguous information


SEVERITY_ORDER = [Severity.critical, Severity.major, Severity.check, Severity.optimisation, Severity.info]


class Confidence(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"


class Requirement(BaseModel):
    rule_id: str
    description: str
    value: Any = None
    document: str | None = None
    clause: str | None = None
    verified: bool = False  # has the rule value been checked against the source document


class Finding(BaseModel):
    id: str = ""  # assigned after all checks run, e.g. DR-014
    check: str  # check id that produced it, e.g. geometry.cover
    category: str  # drafting / arithmetic / hydraulic / civil / standards / ai
    severity: Severity
    title: str
    subject: str  # e.g. "Pipe SWP3-SWP4" / "SWP4"
    summary: str
    evidence: list[Evidence] = Field(default_factory=list)
    values: dict[str, Any] = Field(default_factory=dict)  # extracted values used
    calculation: str | None = None  # human-readable working
    requirement: Requirement | None = None
    reasoning: str | None = None
    confidence: Confidence = Confidence.high
    action: str | None = None
    origin: Literal["deterministic", "ai"] = "deterministic"
    fingerprint: str = ""  # stable key used for dispositions across reruns
    disposition: Literal["open", "accepted", "dismissed"] = "open"
    disposition_note: str | None = None

    def make_fingerprint(self) -> str:
        return f"{self.check}|{self.subject}|{self.title}"


class ReviewSettings(BaseModel):
    """Per-review inputs the engineer controls. Changing these and re-running
    is how you tell the reviewer 'that rule doesn't apply here'."""

    profile: str = "vic-council-idm"
    context_notes: list[str] = Field(default_factory=list)
    pipe_overrides: dict[str, dict[str, Any]] = Field(default_factory=dict)  # pipe id -> {location, design_flow_m3s, ...}
    dispositions: dict[str, dict[str, str]] = Field(default_factory=dict)  # fingerprint -> {status, note}
    use_ai: bool = True
    use_vision_extraction: bool = False
    compare_to: str | None = None  # id of an earlier review of the same design (previous revision)


class Review(BaseModel):
    id: str
    created: str
    status: Literal["queued", "running", "done", "error"] = "queued"
    progress: str = ""
    error: str | None = None
    settings: ReviewSettings = Field(default_factory=ReviewSettings)
    project: Project = Field(default_factory=Project)
    findings: list[Finding] = Field(default_factory=list)
    summary: str | None = None  # senior reviewer narrative
    ai_status: str | None = None
    ai_calls: list[dict[str, Any]] = Field(default_factory=list)  # per-call timings (label, seconds, tokens)
    comparison: dict[str, Any] | None = None  # siris.compare.Comparison vs settings.compare_to

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in SEVERITY_ORDER}
        for f in self.findings:
            if f.disposition != "dismissed":
                out[f.severity.value] += 1
        return out
