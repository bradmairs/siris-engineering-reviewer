"""Vision extraction: read structures and pipes off sheet images with the LLM.

Used for scanned sheets (no text layer) and, optionally, as a second reading
of vector sheets. Values read this way are stored as `vision` observations,
so they never silently override text-extracted values - disagreements show
up as consistency findings with low confidence.
"""

from __future__ import annotations

import logging
from pathlib import Path

from pydantic import BaseModel

from ..config import Settings, get_settings
from ..extraction.builder import resolve
from ..extraction.pdf import render_for_ai
from ..model import Evidence, Pipe, Project, normalise_id
from .provider import LLMError, Part, Provider
from .reviewers import review_mode

log = logging.getLogger(__name__)


class VStructure(BaseModel):
    id: str
    surface_level: float | None
    invert_in: float | None
    invert_out: float | None
    existing: bool


class VPipe(BaseModel):
    from_id: str
    to_id: str
    diameter_mm: int | None
    material: str | None
    pipe_class: str | None
    grade_pct: float | None
    length_m: float | None


class VSheet(BaseModel):
    drawing_number: str | None
    sheet_kind: str  # plan / long_section / details / notes / other
    structures: list[VStructure]
    pipes: list[VPipe]


PROMPT = """Read this civil drainage drawing sheet and transcribe the stormwater network data it shows.
- structures: every pit / maintenance hole / headwall label with its surface (SL/FSL/TL) and invert levels (IL) in m AHD.
- pipes: every pipe run between two labelled structures, with flow from `from_id` to `to_id`, DN in mm, material, class, grade (%), length (m).
Only transcribe values you can actually read. Use null where a value is not shown or not legible - never guess."""


def vision_extract(provider: Provider, project: Project, files: list[Path], only_textless: bool, settings: Settings | None = None, progress=lambda m: None) -> list[str]:
    settings = settings or get_settings()
    errors: list[str] = []
    for sh in project.sheets:
        if only_textless and sh.text.strip():
            continue
        if sh.kind in ("notes", "details", "cover"):
            continue
        progress(f"Vision extraction: {sh.name}")
        tiles = settings.ai_tiles and review_mode(provider, settings) == "full"
        imgs = render_for_ai(files[sh.file_index], sh.page, settings.ai_image_long_edge_px, tiles)
        parts: list[Part] = []
        for name, png in imgs:
            parts += [Part(text=f"{name}:"), Part(png=png)]
        try:
            out = provider.generate("You transcribe engineering drawings accurately.", parts + [Part(text=PROMPT)], VSheet, label=f"Vision extraction {sh.name}")
        except LLMError as e:
            errors.append(f"Vision extraction {sh.name}: {e}")
            continue
        if out.drawing_number and not sh.number:
            sh.number = out.drawing_number
        if sh.kind == "other" and out.sheet_kind in ("plan", "long_section"):
            sh.kind = out.sheet_kind
        ev = Evidence(file=sh.file, file_index=sh.file_index, page=sh.page, sheet=sh.number, source="vision", text="read from sheet image")
        net = project.network
        for vs in out.structures:
            s = net.structure(vs.id, vs.id)
            for attr in ("surface_level", "invert_in", "invert_out"):
                v = getattr(vs, attr)
                if v is not None:
                    s.observe(attr, v, ev)
            if not s.observations:
                s.observe("label", vs.id, ev)
        for vp in out.pipes:
            a, b = normalise_id(vp.from_id), normalise_id(vp.to_id)
            p = net.pipe_between(a, b)
            if p is None:
                p = Pipe(id=f"{a}-{b}", from_id=a, to_id=b)
                net.pipes.append(p)
            for attr in ("diameter_mm", "material", "pipe_class", "grade_pct", "length_m"):
                v = getattr(vp, attr)
                if v is not None:
                    p.observe(attr, v, ev)
    resolve(project)
    return errors
