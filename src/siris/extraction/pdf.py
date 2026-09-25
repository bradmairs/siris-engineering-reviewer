"""Low-level PDF access: text lines with positions, and page rendering."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz


@dataclass
class TextLine:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    block: int
    size: float = 0.0  # font size (largest span)
    vertical: bool = False  # rotated text (common for long-section band values)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)


@dataclass
class PageText:
    file: str
    file_index: int
    page: int
    width: float
    height: float
    lines: list[TextLine]

    @property
    def full_text(self) -> str:
        return "\n".join(ln.text for ln in self.lines)


def read_pages(path: Path, file_index: int, display_name: str | None = None) -> list[PageText]:
    """Return every page's text lines (vector PDFs only; scanned pages come back empty)."""
    out: list[PageText] = []
    name = display_name or path.name
    with fitz.open(path) as doc:
        for pno, page in enumerate(doc):
            lines: list[TextLine] = []
            d = page.get_text("dict")
            for bno, block in enumerate(d.get("blocks", [])):
                for line in block.get("lines", []):
                    spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
                    if not spans:
                        continue
                    text = " ".join(s["text"].strip() for s in spans)
                    x0, y0, x1, y1 = line["bbox"]
                    dx, dy = line.get("dir", (1, 0))
                    lines.append(
                        TextLine(
                            text=text,
                            x0=x0,
                            y0=y0,
                            x1=x1,
                            y1=y1,
                            block=bno,
                            size=max(s.get("size", 0) for s in spans),
                            vertical=abs(dy) > abs(dx),
                        )
                    )
            out.append(
                PageText(
                    file=name,
                    file_index=file_index,
                    page=pno,
                    width=page.rect.width,
                    height=page.rect.height,
                    lines=lines,
                )
            )
    return out


def render_page_png(path: Path, page: int, dpi: int = 110, clip: tuple[float, float, float, float] | None = None) -> bytes:
    with fitz.open(path) as doc:
        pg = doc[page]
        rect = fitz.Rect(*clip) if clip else None
        pix = pg.get_pixmap(dpi=dpi, clip=rect)
        return pix.tobytes("png")


def page_count(path: Path) -> int:
    with fitz.open(path) as doc:
        return doc.page_count


def render_for_ai(path: Path, page: int, long_edge_px: int = 1568, tiles: bool = True) -> list[tuple[str, bytes]]:
    """Overview image of a sheet, plus 2x2 overlapping zoomed tiles for legibility of small text."""
    out: list[tuple[str, bytes]] = []
    with fitz.open(path) as doc:
        pg = doc[page]
        r = pg.rect
        zoom = long_edge_px / max(r.width, r.height)
        out.append(("overview", pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).tobytes("png")))
        if tiles:
            ov = 0.06  # overlap so labels on tile boundaries are not cut in half
            for row in range(2):
                for col in range(2):
                    x0 = r.x0 + r.width * max(0.0, col / 2 - ov)
                    x1 = r.x0 + r.width * min(1.0, (col + 1) / 2 + ov)
                    y0 = r.y0 + r.height * max(0.0, row / 2 - ov)
                    y1 = r.y0 + r.height * min(1.0, (row + 1) / 2 + ov)
                    clip = fitz.Rect(x0, y0, x1, y1)
                    z = long_edge_px / max(clip.width, clip.height)
                    name = f"tile {'top' if row == 0 else 'bottom'}-{'left' if col == 0 else 'right'}"
                    out.append((name, pg.get_pixmap(matrix=fitz.Matrix(z, z), clip=clip).tobytes("png")))
    return out
