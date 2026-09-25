"""Regular expressions for the labelling conventions common on Victorian
civil drawings (12d / Civil 3D output, council and water-authority styles).

These are deliberately tolerant. When a drawing uses a convention these do
not cover, add a pattern here (and a test) rather than special-casing the
parsers.
"""

from __future__ import annotations

import re

NUM = r"(-?\d{1,4}\.\d{1,3})"

# Structure identifiers: SWP4, SWP-04, MH 12, SEP3A, HW1, JP2 ...
STRUCT_PREFIXES = r"SWMH|SWP|SWJP|SEP|GSP|GP|JP|MH|HW|EW|PIT|OF|JB|IP|DP|SP"
STRUCT_ID = re.compile(rf"\b({STRUCT_PREFIXES})\s?[-_]?\s?(\d{{1,3}}[A-Z]?)\b")

SURFACE = re.compile(rf"\b(?:F?S\.?L\.?|DSL|T\.?L\.?|T/L|TOP|COVER(?:\s+LEVEL)?|LID)\s*[:=]?\s*{NUM}", re.I)
INVERT = re.compile(
    rf"\b(?:I\.?L\.?|I/L|INV(?:ERT)?(?:\s+LEVEL)?)\s*(?:\(?\s*(IN|OUT|US|DS|U/S|D/S)\s*\)?)?\s*[:=]?\s*{NUM}",
    re.I,
)
DEPTH = re.compile(rf"\b(?:DEPTH|D)\s*[:=]\s*{NUM}", re.I)

DIAMETER = re.compile(r"(?:\bDN\s?(\d{2,4})\b|\b(\d{2,4})\s?(?:mm\s?)?(?:DIA\b|Ø|NB\b)|Ø\s?(\d{2,4})\b)", re.I)
MATERIAL = re.compile(r"\b(RCP|RRJ|FRC|UPVC|PVC-U|PVC|HDPE|PE100|PE|PP|DICL|VC|GRP|RC|CONC|CI)\b", re.I)
PIPE_CLASS = re.compile(r"\b(?:CL(?:ASS)?\.?\s?(\d)|(SN\s?\d{1,2}))\b", re.I)
GRADE_PCT = re.compile(r"(?:@|GRADE|GR\.?|S\s?=)?\s*(-?\d{1,2}(?:\.\d{1,3})?)\s*%")
GRADE_1_IN = re.compile(r"\b1\s?(?:IN|:)\s?(\d{1,4}(?:\.\d+)?)\b", re.I)
LENGTH = re.compile(r"(?:\bL\s?=\s?|\bLENGTH\s*[:=]?\s*)(\d{1,4}(?:\.\d{1,3})?)\s*M?\b|\b(\d{1,4}\.\d{1,3})\s?m\b", re.I)
FLOW = re.compile(r"\bQ\s*(?:\d{1,3}\s*)?[:=]?\s*(\d+(?:\.\d+)?)\s*(m3/s|m³/s|l/s|L/s|cumecs)", re.I)
CHAINAGE = re.compile(r"\bCH\.?\s*(\d{1,5}(?:\.\d{1,3})?)\b", re.I)
PLAIN_NUMBER = re.compile(r"^\s*-?\d{1,5}(?:\.\d{1,3})?\s*$")

DRAWING_NO_LABEL = re.compile(r"\b(?:DRAWING|DWG|DRG|SHEET)\.?\s*(?:NO\.?|NUMBER|#)\s*[:.]?\s*([A-Z0-9][A-Z0-9\-_.]{1,20})?", re.I)
REVISION_LABEL = re.compile(r"\bREV(?:ISION)?\.?\s*[:.]?\s*([A-Z0-9]{1,3})?\b", re.I)
DRAWING_NO_LIKE = re.compile(r"^[A-Z]{0,4}[-_]?\d{2,5}[A-Z]?(?:[-_]\d{1,3})?$")

# "SEE DETAIL 5", "REFER DETAIL A/C-501", "DETAIL 3 (C-501)"
DETAIL_REF = re.compile(
    r"\b(?:SEE|REFER(?:\s+TO)?|AS\s+PER|REF\.?)\s+(?:TYPICAL\s+)?DETAIL\s+([A-Z0-9]{1,3})(?:\s*(?:/|ON|\(|DWG|DRAWING)\s*(?:DWG\.?|DRAWING)?\s*([A-Z]{0,4}[-_]?\d{2,5}))?",
    re.I,
)
DETAIL_TITLE = re.compile(r"^\s*(?:TYPICAL\s+)?DETAIL\s+([A-Z0-9]{1,3})\b", re.I)
SHEET_REF = re.compile(r"\b(?:SEE|REFER(?:\s+TO)?)\s+(?:DWG|DRAWING|DRG|SHEET)\.?\s*(?:NO\.?\s*)?([A-Z]{0,4}[-_]?\d{2,5})\b", re.I)

# Long-section band labels (left-hand column of the band table)
BAND_LABELS: dict[str, re.Pattern[str]] = {
    # order matters: first match wins ("DEPTH TO INVERT" is a depth band, not an invert band)
    "depth": re.compile(r"\bDEPTH\b", re.I),
    "chainage": re.compile(r"\bCHAINAGE\b|^\s*CH\.?\s*$", re.I),
    "surface": re.compile(r"\b(?:FINISHED|DESIGN|PROPOSED)\s+(?:SURFACE|LEVEL)|\bF\.?S\.?L\b|\bDSL\b|\bSURFACE\s+LEVEL\b(?!.*EXIST)", re.I),
    "existing": re.compile(r"\bEXISTING\s+(?:SURFACE|LEVEL|GROUND)|\bNATURAL\s+(?:SURFACE|GROUND)|\bN\.?S\.?L\b|\bE\.?S\.?L\b", re.I),
    "invert": re.compile(r"\bINVERT\b|\bI\.?L\.?\s*$", re.I),
    "pipe": re.compile(r"\bPIPE\s*(?:SIZE|DETAILS|DIA|TYPE)?\b|\bDIAMETER\b", re.I),
    "grade": re.compile(r"\bGRADE\b|\bSLOPE\b", re.I),
    "length": re.compile(r"\bLENGTH\b", re.I),
    "structure": re.compile(r"\b(?:PIT|STRUCTURE|MH|MAINTENANCE\s+HOLE)\s*(?:NO\.?|NUMBER|NAME|ID)\b", re.I),
    "flow": re.compile(r"\bFLOW\b|\bDESIGN\s+Q\b", re.I),
}


def to_float(s: str | None) -> float | None:
    if s is None:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_pipe_text(text: str) -> dict:
    """Pull whatever pipe attributes a label contains: 'DN375 RCP CL2 @ 0.50%'."""
    out: dict = {}
    if m := DIAMETER.search(text):
        d = next(g for g in m.groups() if g)
        out["diameter_mm"] = int(d)
    if m := MATERIAL.search(text):
        mat = m.group(1).upper()
        out["material"] = {"PVC-U": "UPVC", "PVC": "UPVC", "RRJ": "RCP", "CONC": "RCP", "RC": "RCP"}.get(mat, mat)
    if m := PIPE_CLASS.search(text):
        out["pipe_class"] = (m.group(1) or m.group(2) or "").replace(" ", "").upper()
    if m := GRADE_1_IN.search(text):
        v = float(m.group(1))
        if v > 0:
            out["grade_pct"] = round(100.0 / v, 4)
    elif m := GRADE_PCT.search(text):
        out["grade_pct"] = float(m.group(1))
    if m := LENGTH.search(text):
        out["length_m"] = float(m.group(1) or m.group(2))
    if m := FLOW.search(text):
        q = float(m.group(1))
        unit = m.group(2).lower()
        out["design_flow_m3s"] = q / 1000.0 if unit == "l/s" else q
    return out
