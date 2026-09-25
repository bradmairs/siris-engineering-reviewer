"""Marked-up PDF: every open finding drawn on the drawings at its evidence."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import pymupdf as fitz

from ..model import Review, Severity

COLOURS = {
    Severity.critical: (0.85, 0.1, 0.1),
    Severity.major: (0.95, 0.5, 0.0),
    Severity.check: (0.85, 0.7, 0.0),
    Severity.optimisation: (0.1, 0.4, 0.9),
    Severity.info: (0.45, 0.45, 0.45),
}


def build_markup(review: Review, files: list[tuple[Path, str]]) -> bytes:
    """One combined PDF of every uploaded sheet, with findings annotated."""
    out = fitz.open()
    offsets: dict[int, int] = {}
    for i, (p, _) in enumerate(files):
        offsets[i] = out.page_count
        with fitz.open(p) as src:
            out.insert_pdf(src)

    marks: dict[tuple[int, int], list] = defaultdict(list)
    for f in review.findings:
        if f.disposition == "dismissed":
            continue
        for ev in f.evidence:
            if ev.file_index is None or ev.page is None or ev.bbox is None or ev.file_index not in offsets:
                continue
            marks[(offsets[ev.file_index] + ev.page, id(f))].append((f, ev))

    labelled: set[tuple[int, str]] = set()
    for (pno, _), items in marks.items():
        page = out[pno]
        for f, ev in items:
            col = COLOURS[f.severity]
            r = fitz.Rect(ev.bbox) + (-2, -2, 2, 2)
            a = page.add_rect_annot(r)
            a.set_colors(stroke=col)
            a.set_border(width=1.2)
            a.set_info(title=f"Siris {f.id}", content=f"{f.id} [{f.severity.value}] {f.title}\n{f.summary}\n\nAction: {f.action or '-'}")
            a.update()
            if (pno, f.id) in labelled:
                continue
            labelled.add((pno, f.id))
            # small ID tag beside the box (freetext annots display their content, so keep it to the ID)
            tag = fitz.Rect(r.x1 + 1, r.y0 - 9, r.x1 + 4 + 4 * len(f.id), r.y0)
            page.add_freetext_annot(tag, f.id, fontsize=6, text_color=col, fill_color=(1, 1, 1))
    return out.tobytes(garbage=3, deflate=True)
