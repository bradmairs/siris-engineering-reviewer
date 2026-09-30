"""The review pipeline: PDFs -> design model -> checks -> AI review -> findings."""

from __future__ import annotations

import logging
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from .checks import finalise, run_checks
from .compare import carry_dispositions, compare
from .config import get_settings
from .extraction.builder import apply_overrides, build_project
from .extraction.pdf import read_pages
from .llm.provider import get_provider
from .llm.reviewers import review_mode, run_ai_review
from .llm.vision import vision_extract
from .model import Project, Review
from .standards.library import archive_configured, load_profile

log = logging.getLogger(__name__)


def run_review(
    review: Review,
    files: list[tuple[Path, str]],
    progress: Callable[[str], None] = lambda m: None,
    manual_model: Project | None = None,
    previous: Review | None = None,
) -> Review:
    """Run a review. `previous` is an earlier review of the same design to compare against."""
    settings = get_settings()
    rs = review.settings
    carried = carry_dispositions(previous, review) if previous else 0
    profile = load_profile(rs.profile)
    paths = [p for p, _ in files]

    progress("Reading drawings")
    if manual_model is not None:
        # The engineer has corrected the extracted model: use it as-is.
        project = manual_model
        pages = [pt for i, (p, n) in enumerate(files) for pt in read_pages(p, i, n)]
    else:
        project, pages = build_project(files, review.project.name)
    apply_overrides(project, rs.pipe_overrides)

    provider = get_provider(settings)
    ai_ready = rs.use_ai and provider.available()
    notes: list[str] = []
    if archive_configured() and profile.source != "archive":
        notes.append(
            f"Standards: the Siris Engineering Archive could not supply all of profile '{rs.profile}' "
            f"({profile.source}), so the bundled local rule values were used where needed."
        )
    if rs.use_ai and not ai_ready:
        notes.append(f"AI review skipped: provider '{provider.name}' is not configured or not reachable.")

    textless = any(not sh.text.strip() for sh in project.sheets)
    if ai_ready and manual_model is None and (rs.use_vision_extraction or textless):
        notes += vision_extract(provider, project, paths, only_textless=not rs.use_vision_extraction, settings=settings, progress=progress)

    progress("Running engineering checks")
    findings = finalise(run_checks(project, profile, rs), rs)

    summary = None
    if ai_ready:
        ai, summary, errors = run_ai_review(provider, project, findings, profile, rs, paths, pages, progress, settings)
        findings = finalise(findings + ai, rs)
        notes += errors
        mode = review_mode(provider, settings)
        total = sum(c.seconds for c in provider.stats)
        notes.insert(0, f"AI review by {provider.name} ({provider.model}, {mode} mode): {len(ai)} findings in {total:.0f}s.")
    if provider.stats:
        notes.append("AI calls: " + "; ".join(c.describe() for c in provider.stats) + ".")

    review.project = project
    review.findings = findings
    review.summary = summary
    review.ai_calls = [asdict(c) for c in provider.stats]
    review.comparison = None
    if previous:
        cmp = compare(previous, review)
        review.comparison = cmp.model_dump()
        notes.append(cmp.headline() + (f" {carried} accept/dismiss decisions carried over." if carried else ""))
    review.ai_status = " ".join(notes) or ("AI review disabled for this review." if not rs.use_ai else None)
    return review
