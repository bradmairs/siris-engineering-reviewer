"""AI review layer: specialist reviewers plus a senior reviewer.

The deterministic checks do the arithmetic. The AI reviewers look for the
things that are hard to encode as rules - an arrangement that looks wrong,
a note that contradicts the design, a service crossing with no clearance
shown - and must tie every finding to text they can quote from a drawing.

Flow:
  1. Build a shared context (design model, deterministic findings, sheet
     text, standards profile, engineer's notes, sheet images). It is the
     same for every reviewer and sits in front of a prompt-cache breakpoint.
  2. Run the first specialist (writes the cache), then the rest in parallel.
  3. The senior reviewer reads every finding and writes the summary.
"""

from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ..config import Settings, get_settings
from ..extraction.pdf import PageText, render_for_ai
from ..model import Confidence, Evidence, Finding, Project, Requirement, ReviewSettings, Severity
from ..standards.library import Profile
from .provider import LLMError, Part, Provider

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# Output schemas
# --------------------------------------------------------------------------


class AIEvidence(BaseModel):
    sheet: str  # drawing number (or file name) the evidence is on
    quote: str  # text copied exactly as it appears on the drawing


class AIFinding(BaseModel):
    title: str
    subject: str
    severity: Literal["critical", "major", "check", "optimisation", "info"]
    category: Literal["drafting", "civil", "hydraulic", "standards", "optimisation"]
    summary: str
    evidence: list[AIEvidence]
    reasoning: str
    requirement: str  # document + clause, or "Engineering judgement"
    confidence: Literal["high", "medium", "low"]
    action: str


# A real review rarely has more than a handful of AI findings per call; this is a
# backstop against a small local model getting stuck in a repetition loop and never
# converging (observed on qwen3.5 producing 30+ near-duplicate malformed findings) -
# both a hard stop for the model's own constrained decoding and a validation cap here.
MAX_FINDINGS_PER_CALL = 25


class AIReview(BaseModel):
    findings: list[AIFinding] = Field(max_length=MAX_FINDINGS_PER_CALL)


class FastReview(BaseModel):
    """Fast mode: one call does the specialists' work and writes the summary."""

    summary: str
    top_priorities: list[str]
    findings: list[AIFinding] = Field(max_length=MAX_FINDINGS_PER_CALL)


class SeniorReview(BaseModel):
    summary: str
    top_priorities: list[str]
    duplicate_ai_findings: list[str]  # IDs of AI findings that repeat another finding


# --------------------------------------------------------------------------
# Prompts
# --------------------------------------------------------------------------

SYSTEM = """You are assisting a civil/water engineer in Victoria, Australia. They are doing a pre-review of their own \
design drawings (stormwater drainage in this version) before a colleague does the formal review. Your job is to catch \
mistakes and point out risks or optimisation opportunities so the formal review goes smoothly.

How to report:
- Every finding must be tied to evidence on the drawings: give the sheet (drawing number) and quote the exact text you \
are relying on. If a finding is about something missing, quote the nearby text that shows it is missing.
- Severity: critical = potential safety/compliance/design failure; major = needs engineering review; check = looks \
unusual (not necessarily wrong); optimisation = possible improvement; info = missing or ambiguous information.
- Confidence must be honest. Reading values off an image is error-prone; if you are relying on a value you read from \
an image rather than the extracted text, say so and lower your confidence.
- Standards: name the document and clause only if you are certain of both. Otherwise write the document name followed \
by "clause to be confirmed", or "Engineering judgement". Never invent clause numbers or requirement values.
- The deterministic checks have already been run and are listed below. Do not repeat them; you may build on them \
(e.g. explain a likely cause, or a consequence they cannot see).
- Take the engineer's context notes as true. If a note says a requirement does not apply, do not raise it.
- Report every issue you can support with evidence; the engineer would rather dismiss a weak finding than miss a \
real one. It is fine to return no findings."""

ROLES = {
    "drawing": (
        "Drafting and documentation checker",
        "Review the drawing set for drafting and documentation errors the automatic checks cannot see: notes that "
        "contradict the design or each other, labels that are ambiguous or missing, existing infrastructure labelled as "
        "proposed (or vice versa), flow arrows that disagree with the levels, detail/section callouts, legend and "
        "linetype issues, title block/revision/scale/north-point problems, and anything a checker would red-pen.",
    ),
    "constructability": (
        "Civil and constructability reviewer",
        "Review for civil design and constructability risks: crossings of or proximity to other services and whether "
        "clearances are shown, pits located in driveways, kerb ramps, intersections or trafficked wheel paths, "
        "maintenance access, works within easements or near trees and boundaries, deep excavations, tie-ins to "
        "existing assets (levels confirmed?), staging, and anything that will be difficult or expensive to build.",
    ),
    "standards": (
        "Standards and authority requirements reviewer",
        "Review against the Victorian authority requirements for the selected standards profile, focusing on items "
        "the automatic checks do not cover: pit/structure type and size for the connected pipe sizes and depths, pipe "
        "class for cover and loading (especially under roads), materials and jointing, bedding/backfill notes, inlet "
        "and overland flow provisions, freeboard statements, outlet/headwall treatment and scour protection, and any "
        "required notes that are missing.",
    ),
}

SENIOR = """You are the senior engineer consolidating a pre-review. You are given every finding (deterministic checks \
and the AI specialists). Write:
- summary: 120-250 words of plain prose for the design engineer: overall state of the drawings, the issues that matter \
most and why, and what to fix before sending for formal review. Refer to findings by their ID. Do not add new findings.
- top_priorities: up to 6 short items, most important first, each starting with the finding ID(s).
- duplicate_ai_findings: the IDs of AI findings (AI-xxx) that repeat a deterministic finding or another AI finding. \
Leave the list empty if there are none."""


FAST = (
    "You are the reviewing engineer, covering all three of these areas in one pass:\n\n"
    + "\n\n".join(f"{title.upper()}: {brief}" for title, brief in ROLES.values())
    + "\n\nAlso write:\n"
    "- summary: 80-180 words of plain prose on the overall state of the drawings and what to fix before formal "
    "review, referring to findings by ID (deterministic IDs as listed; your own findings by their title).\n"
    "- top_priorities: up to 5 short items, most important first.\n"
    "Do not repeat the deterministic findings as your own findings."
)


def review_mode(provider: Provider, settings: Settings) -> str:
    """'fast' or 'full' (see Settings.ai_mode)."""
    mode = (settings.ai_mode or "auto").lower()
    if mode in ("fast", "full"):
        return mode
    return "fast" if provider.name == "ollama" else "full"


# --------------------------------------------------------------------------
# Context
# --------------------------------------------------------------------------


def _model_json(project: Project) -> str:
    net = project.network
    structs = [
        {
            "id": s.label,
            "kind": s.kind,
            "status": s.status.value,
            "surface_level": s.surface_level,
            "invert_in": s.invert_in,
            "invert_out": s.invert_out,
            "depth_stated": s.depth,
            "chainage": s.chainage,
        }
        for s in net.structures.values()
    ]
    pipes = [
        {
            "id": p.id,
            "from": p.from_id,
            "to": p.to_id,
            "DN": p.diameter_mm,
            "material": p.material,
            "class": p.pipe_class,
            "grade_stated_pct": p.grade_pct,
            "grade_from_levels_pct": round(p.calc_grade_pct, 3) if p.calc_grade_pct is not None else None,
            "length_m": p.length_m,
            "us_invert": p.us_invert,
            "ds_invert": p.ds_invert,
            "design_flow_m3s": p.design_flow_m3s,
            "location": p.location,
            "status": p.status.value,
            "long_section": p.line,
        }
        for p in net.pipes
    ]
    return json.dumps({"structures": structs, "pipes": pipes}, indent=1)


def _profile_text(profile: Profile) -> str:
    lines = [f"Standards profile: {profile.name} ({profile.id})"]
    for r in sorted(profile.rules, key=lambda r: r.parameter):
        if r.parameter.startswith("tolerance."):
            continue
        src = f"{r.document or '?'}, clause {r.clause or '?'}"
        lines.append(f"- {r.title}: {r.value} [{src}; {'verified' if r.verified else 'UNVERIFIED value'}]")
    return "\n".join(lines)


def build_context(
    project: Project,
    findings: list[Finding],
    profile: Profile,
    review: ReviewSettings,
    files: list[Path],
    settings: Settings,
    tiles: bool | None = None,
) -> list[Part]:
    tiles = settings.ai_tiles if tiles is None else tiles
    parts: list[Part] = []
    sheets_txt = "\n\n".join(
        f"=== Sheet {sh.name} | {sh.title or ''} | kind: {sh.kind} | rev {sh.revision or '?'} | file {sh.file} p{sh.page + 1} ===\n{sh.text}"
        for sh in project.sheets
    )
    det = "\n".join(f"{f.id} [{f.severity.value}] {f.title} - {f.subject}: {f.summary}" for f in findings) or "(none)"
    notes = "\n".join(f"- {n}" for n in review.context_notes) or "(none)"
    warnings = "\n".join(f"- {w}" for w in project.extraction_warnings) or "(none)"
    parts.append(
        Part(
            text=(
                f"# Project: {project.name}\n\n"
                f"## Engineer's context notes\n{notes}\n\n"
                f"## {_profile_text(profile)}\n\n"
                f"## Extracted design model (from the PDF text; may be incomplete)\n{_model_json(project)}\n\n"
                f"## Extraction warnings\n{warnings}\n\n"
                f"## Deterministic check findings (already reported)\n{det}\n\n"
                f"## Text extracted from each sheet\n{sheets_txt}\n\n"
                + ("## Sheet images follow (overview, then zoomed tiles)." if tiles else "## Sheet images follow.")
            )
        )
    )
    # Images: plans and long sections first, capped for cost.
    order = {"plan": 0, "long_section": 1, "details": 2, "notes": 3, "other": 4, "cover": 5}
    budget = settings.ai_max_images
    for sh in sorted(project.sheets, key=lambda s: order.get(s.kind, 9)):
        if budget <= 0:
            break
        imgs = render_for_ai(files[sh.file_index], sh.page, settings.ai_image_long_edge_px, tiles)
        for name, png in imgs[:budget]:
            parts.append(Part(text=f"Sheet {sh.name} ({sh.title or sh.kind}) - {name}:"))
            parts.append(Part(png=png))
            budget -= 1
    parts[-1].cache_after = True  # everything above is shared by all reviewers
    return parts


# --------------------------------------------------------------------------
# Evidence location
# --------------------------------------------------------------------------


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().upper()


def locate(ev: AIEvidence, project: Project, pages: list[PageText]) -> Evidence:
    """Find the quoted text on the named sheet so the UI can highlight it."""
    q = _norm(ev.quote)
    target = _norm(ev.sheet)
    cands = [sh for sh in project.sheets if target and (target == _norm(sh.number or "") or target in _norm(sh.name) or target in _norm(sh.file))]
    sheets = cands or project.sheets
    for sh in sheets:
        pt = next((p for p in pages if p.file_index == sh.file_index and p.page == sh.page), None)
        if not pt:
            continue
        best = None
        for ln in pt.lines:
            t = _norm(ln.text)
            if len(t) >= 3 and (q in t or t in q):
                if best is None or len(t) > len(_norm(best.text)):
                    best = ln
        if best:
            return Evidence(file=sh.file, file_index=sh.file_index, page=sh.page, sheet=sh.number, bbox=best.bbox, text=ev.quote, source="vision")
    sh = cands[0] if cands else None
    return Evidence(
        file=sh.file if sh else None,
        file_index=sh.file_index if sh else None,
        page=sh.page if sh else None,
        sheet=sh.number if sh else ev.sheet,
        text=ev.quote,
        source="vision",
    )


def _to_finding(f: AIFinding, role: str, project: Project, pages: list[PageText]) -> Finding:
    return Finding(
        check=f"ai.{role}",
        category="ai" if f.category != "optimisation" else "optimisation",
        severity=Severity(f.severity),
        title=f.title,
        subject=f.subject,
        summary=f.summary,
        evidence=[locate(e, project, pages) for e in f.evidence],
        reasoning=f.reasoning,
        requirement=Requirement(rule_id="AI", description=f.requirement, document=f.requirement, verified=False),
        confidence=Confidence(f.confidence),
        action=f.action,
        origin="ai",
        values={"ai_category": f.category, "reviewer": ROLES[role][0] if role in ROLES else "Combined reviewer"},
    )


# --------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------


def run_ai_review(
    provider: Provider,
    project: Project,
    findings: list[Finding],
    profile: Profile,
    review: ReviewSettings,
    files: list[Path],
    pages: list[PageText],
    progress=lambda msg: None,
    settings: Settings | None = None,
) -> tuple[list[Finding], str | None, list[str]]:
    """Returns (ai_findings, senior_summary, errors)."""
    settings = settings or get_settings()
    mode = review_mode(provider, settings)
    progress("Preparing drawings for AI review")
    context = build_context(project, findings, profile, review, files, settings, tiles=settings.ai_tiles and mode == "full")
    if mode == "fast":
        return _run_fast(provider, project, pages, context, progress)

    errors: list[str] = []
    results: dict[str, list[Finding]] = {}

    def run(role: str) -> None:
        title, brief = ROLES[role]
        prompt = f"You are the {title}.\n\n{brief}"
        try:
            out = provider.generate(SYSTEM, context + [Part(text=prompt)], AIReview, label=title)
            results[role] = [_to_finding(f, role, project, pages) for f in out.findings]
        except LLMError as e:
            errors.append(f"{title}: {e}")

    roles = list(ROLES)
    progress(f"AI review: {ROLES[roles[0]][0]}")
    run(roles[0])  # first call writes the prompt cache for the shared context
    if provider.parallel_ok:
        progress("AI review: " + ", ".join(ROLES[r][0] for r in roles[1:]))
        with ThreadPoolExecutor(max_workers=len(roles) - 1) as ex:
            list(ex.map(run, roles[1:]))
    else:  # one GPU: running calls at once is no faster and multiplies memory use
        for r in roles[1:]:
            progress(f"AI review: {ROLES[r][0]}")
            run(r)

    ai = [f for r in roles for f in results.get(r, [])]
    for i, f in enumerate(ai, 1):
        f.id = f"AI-{i:03d}"
    summary = None
    if ai or findings:
        progress("AI review: senior reviewer")
        listing = "\n".join(f"{f.id} [{f.severity.value}] {f.title} - {f.subject}: {f.summary}" for f in findings)
        ai_listing = "\n".join(f"{f.id} ({f.values.get('reviewer')}) [{f.severity.value}] {f.title} - {f.subject}: {f.summary}" for f in ai)
        try:
            sr = provider.generate(
                SENIOR,
                [Part(text=f"# Project: {project.name}\n\n## Deterministic findings\n{listing or '(none)'}\n\n## AI findings\n{ai_listing or '(none)'}")],
                SeniorReview,
                label="Senior reviewer",
            )
            dup = set(sr.duplicate_ai_findings)
            ai = [f for f in ai if f.id not in dup]
            summary = _summary(sr.summary, sr.top_priorities)
        except LLMError as e:
            errors.append(f"Senior reviewer: {e}")
    return ai, summary, errors


def _summary(text: str, priorities: list[str]) -> str:
    return text + ("\n\nPriorities:\n" + "\n".join(f"• {p}" for p in priorities) if priorities else "")


def _run_fast(provider: Provider, project: Project, pages: list[PageText], context: list[Part], progress) -> tuple[list[Finding], str | None, list[str]]:
    progress("AI review (fast mode): reviewing drawings")
    try:
        out = provider.generate(SYSTEM, context + [Part(text=FAST)], FastReview, label="Combined reviewer")
    except LLMError as e:
        return [], None, [f"AI reviewer: {e}"]
    ai = [_to_finding(f, "combined", project, pages) for f in out.findings]
    for i, f in enumerate(ai, 1):
        f.id = f"AI-{i:03d}"
    return ai, _summary(out.summary, out.top_priorities), []
