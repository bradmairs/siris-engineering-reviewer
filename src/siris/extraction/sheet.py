"""Sheet-level extraction: title block, sheet type, detail/sheet references."""

from __future__ import annotations

import re

from ..model import Evidence, Sheet
from . import patterns as P
from .pdf import PageText, TextLine

TITLE_WORDS = re.compile(r"\b(PLAN|LAYOUT|LONG(?:ITUDINAL)?\s+SECTIONS?|SECTIONS?|DETAILS?|NOTES|COVER|LOCALITY|PROFILE|SCHEDULE)\b", re.I)


def _nearest_value(lines: list[TextLine], anchor: TextLine, ok: re.Pattern[str], max_dist: float = 60) -> TextLine | None:
    """Find the value belonging to a title-block label: to the right or directly below."""
    best, best_d = None, max_dist
    for ln in lines:
        if ln is anchor or not ok.match(ln.text.strip()):
            continue
        right = ln.x0 >= anchor.x1 - 2 and abs(ln.cy - anchor.cy) < 8
        below = ln.y0 >= anchor.y1 - 2 and abs(ln.x0 - anchor.x0) < 80
        if not (right or below):
            continue
        d = abs(ln.cx - anchor.cx) + abs(ln.cy - anchor.cy)
        if d < best_d:
            best, best_d = ln, d
    return best


def _drawing_number(pt: PageText) -> tuple[str | None, TextLine | None]:
    for ln in pt.lines:
        m = P.DRAWING_NO_LABEL.search(ln.text)
        if not m:
            continue
        if m.group(1) and P.DRAWING_NO_LIKE.match(m.group(1).upper()):
            return m.group(1).upper(), ln
        v = _nearest_value(pt.lines, ln, P.DRAWING_NO_LIKE)
        if v:
            return v.text.strip().upper(), v
    return None, None


REV_VALUE = re.compile(r"^[A-Z]{0,2}\d{0,2}$")


def _revision(pt: PageText) -> str | None:
    for ln in pt.lines:
        if not re.match(r"^\s*REV(?:ISION)?\.?\b", ln.text, re.I):
            continue
        m = P.REVISION_LABEL.search(ln.text)
        if m and m.group(1) and m.group(1).upper() not in {"NO", "DATE", "BY"}:
            return m.group(1).upper()
        v = _nearest_value(pt.lines, ln, REV_VALUE, max_dist=40)
        if v and v.text.strip():
            return v.text.strip().upper()
    return None


def _title(pt: PageText) -> str | None:
    cands = [ln for ln in pt.lines if TITLE_WORDS.search(ln.text) and len(ln.text) < 80 and not P.DETAIL_REF.search(ln.text)]
    if not cands:
        return None
    return max(cands, key=lambda ln: (ln.size, -ln.y0)).text.strip()


def classify(pt: PageText, title: str | None) -> str:
    t = (title or "").upper()
    bands = {k for ln in pt.lines for k, rx in P.BAND_LABELS.items() if rx.search(ln.text) and ln.x0 < pt.width * 0.25}
    if "LONG" in t or "PROFILE" in t or {"chainage", "invert"} <= bands:
        return "long_section"
    if "DETAIL" in t:
        return "details"
    if "NOTES" in t or "COVER" in t or "LOCALITY" in t:
        return "notes"
    if "PLAN" in t or "LAYOUT" in t:
        return "plan"
    n_struct = sum(1 for ln in pt.lines if P.STRUCT_ID.search(ln.text))
    return "plan" if n_struct >= 2 else "other"


def build_sheet(pt: PageText) -> Sheet:
    number, _ = _drawing_number(pt)
    title = _title(pt)
    sheet = Sheet(
        file=pt.file,
        file_index=pt.file_index,
        page=pt.page,
        number=number,
        title=title,
        revision=_revision(pt),
        text=pt.full_text,
        width=pt.width,
        height=pt.height,
    )
    sheet.kind = classify(pt, title)

    for ln in pt.lines:
        ev = Evidence(file=pt.file, file_index=pt.file_index, page=pt.page, sheet=number, bbox=ln.bbox, text=ln.text, source="notes")
        for m in P.DETAIL_REF.finditer(ln.text):
            sheet.detail_refs.append((m.group(1).upper(), m.group(2).upper() if m.group(2) else None, ev))
        for m in P.SHEET_REF.finditer(ln.text):
            sheet.sheet_refs.append((m.group(1).upper(), ev))
        if m := P.DETAIL_TITLE.match(ln.text):
            if not P.DETAIL_REF.search(ln.text):
                sheet.details_defined.append(m.group(1).upper())
    return sheet
