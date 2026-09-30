"""Generate a small synthetic stormwater drawing set with deliberate errors.

Used by the tests and by `siris demo`. The drawings mimic common 12d-style
conventions (plan labels, long-section band table with rotated values).

Planted issues (what a correct review should find):
  * SWP3 outlet IL: plan 103.35 vs long section 103.25 (100 mm discrepancy)
  * SWP2→SWP3 grade labelled 0.60% on the long section; plan and levels say 0.80%
  * SWP2→SWP3 obvert of DN450 outlet 25 mm above DN375 inlet obvert
  * SWP3→SWP4 reduces DN450 → DN375
  * SWP3→SWP4 is 110 m between structures (> 100 m)
  * SWP4 surface is too low: ~290 mm cover on the inlet pipe and ~180 mm on the outlet pipe (road)
  * SWP4 outlet obvert (DN525) 100 mm above the DN375 inlet obvert
  * SWP3→SWP4 design flow exceeds full-bore capacity
  * SWP4→HW1 labelled DN600 on the plan, DN525 on the long section
  * SWP4→HW1 labelled length 32.0 m, chainages give 30.0 m
  * SWP2 depth labelled 1.50 m, levels give 1.60 m
  * SWP6→SWP3 at 0.25% (below min grade, velocity below self-cleansing)
  * SWP1→SWP2 DN375 only ~29% utilised (possible optimisation)
  * SWP6 head of line ~1.6 m deeper than needed (possible optimisation)
  * Design flows surcharge SWP3 (HGL ~166 mm above surface) and leave SWP2 ~120 mm freeboard (< 150 mm)
  * Finished surface dips to 104.70 at CH 25 on Line A: only ~240 mm cover over SWP1->SWP2
    between the pits (CH 75 surface point is fine)
  * Plan note refers to DETAIL 3 (not in set) and DETAIL 7 on DWG C-501 (not uploaded)
"""

from __future__ import annotations

from pathlib import Path

import pymupdf as fitz

A3 = (1191, 842)


def _title_block(page: fitz.Page, title: str, number: str, rev: str) -> None:
    x0, y0 = 860, 740
    page.draw_rect(fitz.Rect(x0 - 10, y0 - 25, 1170, 830), width=0.8)
    page.insert_text((x0, y0), title, fontsize=13)
    page.insert_text((x0, y0 + 25), "PROJECT: SAMPLE ESTATE STAGE 1", fontsize=8)
    page.insert_text((x0, y0 + 50), "DRAWING No.", fontsize=7)
    page.insert_text((x0 + 60, y0 + 50), number, fontsize=10)
    page.insert_text((x0 + 160, y0 + 50), "REV", fontsize=7)
    page.insert_text((x0 + 185, y0 + 50), rev, fontsize=10)
    page.insert_text((x0, y0 + 75), "SCALE 1:500 @ A3", fontsize=7)


PLAN_PITS = {
    # id: (x, y, SL, IL, extra lines)
    "SWP1": (150, 300, "SL 105.80", "IL 104.30"),
    "SWP2": (300, 300, "SL 105.40", "IL 103.80"),
    "SWP3": (500, 300, "SL 104.90", "IL 103.35"),  # LS says 103.25
    "SWP4": (500, 560, "SL 103.40", "IL 102.65"),
    "HW1": (650, 560, "SL 103.00", "IL 102.50"),
    "SWP6": (500, 130, "SL 106.00", "IL 103.50"),
}
PLAN_PIPES = [
    ("SWP1", "SWP2", "DN375 RCP CL2 @ 1.00%"),
    ("SWP2", "SWP3", "DN450 RCP CL2 @ 0.80%"),
    ("SWP3", "SWP4", "DN375 RCP CL2 @ 0.50%"),
    ("SWP4", "HW1", "DN600 RCP CL3 @ 0.50%"),  # LS says DN525
    ("SWP6", "SWP3", "DN300 RCP CL2 @ 0.25%"),
]


def make_plan(path: Path, rev: str = "B", pits=None, pipes=None) -> None:
    PLAN_PITS = pits or globals()["PLAN_PITS"]  # noqa: N806
    PLAN_PIPES = pipes or globals()["PLAN_PIPES"]  # noqa: N806
    doc = fitz.open()
    page = doc.new_page(width=A3[0], height=A3[1])
    for a, b, text in PLAN_PIPES:
        xa, ya = PLAN_PITS[a][:2]
        xb, yb = PLAN_PITS[b][:2]
        page.draw_line((xa, ya), (xb, yb), width=1.5)
        mx, my = (xa + xb) / 2, (ya + yb) / 2
        if ya == yb:
            page.insert_text((mx - 50, my - 6), text, fontsize=6)
        else:
            page.insert_text((mx + 8, my), text, fontsize=6)
    for pid, (x, y, sl, il) in PLAN_PITS.items():
        page.draw_rect(fitz.Rect(x - 5, y - 5, x + 5, y + 5), width=1)
        tw = fitz.TextWriter(page.rect)
        tw.append((x + 8, y - 34), pid, fontsize=7)
        tw.append((x + 8, y - 26), sl, fontsize=6)
        tw.append((x + 8, y - 18), il, fontsize=6)
        tw.write_text(page)
    notes = [
        "NOTES:",
        "1. ALL LEVELS ARE TO AUSTRALIAN HEIGHT DATUM.",
        "2. SEE DETAIL 3 FOR PIT CONNECTION.",
        "3. REFER DETAIL 7 ON DWG C-501 FOR HEADWALL.",
        "4. REFER LONG SECTIONS DWG C-301.",
    ]
    for i, n in enumerate(notes):
        page.insert_text((860, 80 + i * 12), n, fontsize=7)
    _title_block(page, "STORMWATER DRAINAGE PLAN", "C-201", rev)
    doc.save(path)


# Long section data: (id, chainage, SL, [IL values in flow order], depth label)
LINE_A = [
    ("SWP1", 0.0, 105.80, [104.30], "1.50"),
    ("SWP2", 45.0, 105.40, [103.85, 103.80], "1.50"),  # real depth 1.60
    ("SWP3", 105.0, 104.90, [103.32, 103.25], "1.65"),
    ("SWP4", 215.0, 103.40, [102.70, 102.65], "0.75"),
    ("HW1", 245.0, 103.00, [102.50], "0.50"),
]
LINE_A_PIPES = [
    ("DN375 RCP CL2 Q=50 L/s", "1.00%", "45.0"),
    ("DN450 RCP CL2 Q=160 L/s", "0.60%", "60.0"),  # levels give 0.80%
    ("DN375 RCP CL2 Q=210 L/s", "0.50%", "110.0"),
    ("DN525 RCP CL3 Q=260 L/s", "0.50%", "32.0"),  # chainage gives 30.0
]
LINE_B = [
    ("SWP6", 0.0, 106.00, [103.50], "2.50"),
    ("SWP3", 40.0, 104.90, [103.40], "1.50"),
]
LINE_B_PIPES = [("DN300 RCP CL2 Q=40 L/s", "0.25%", "40.0")]

BANDS = ["PIPE DETAILS", "GRADE", "LENGTH", "FINISHED SURFACE LEVEL", "INVERT LEVEL", "DEPTH TO INVERT", "CHAINAGE"]


# Finished surface printed between structures: (chainage, level)
LINE_A_SURFACE = [(25.0, 104.70), (75.0, 105.10)]  # ch 25 is a dip over SWP1->SWP2 (~240 mm cover)


def _long_section(page: fitz.Page, top: float, name: str, stations, pipes, surface=()) -> None:
    x_of = lambda ch: 200 + ch * 3.5  # noqa: E731
    band_top = top + 190
    row = 22
    page.insert_text((200, top + 12), name, fontsize=10)
    # band table
    for i, label in enumerate(BANDS):
        y = band_top + i * row
        page.draw_line((30, y - 14), (1100, y - 14), width=0.3)
        page.insert_text((34, y), label, fontsize=6)
    # profile + structure labels
    prev = None
    for sid, ch, sl, ils, _ in stations:
        x = x_of(ch)
        page.insert_text((x - 10, top + 40), sid, fontsize=7)
        page.draw_line((x, top + 50), (x, band_top - 20), width=0.3)
        if prev:
            page.draw_line(prev, (x, band_top - 60), width=1)
        prev = (x, band_top - 60)
    # values
    for i, (sid, ch, sl, ils, depth) in enumerate(stations):
        x = x_of(ch)
        ys = {label: band_top + j * row for j, label in enumerate(BANDS)}
        page.insert_text((x + 3, ys["FINISHED SURFACE LEVEL"] + 4), f"{sl:.2f}", fontsize=5, rotate=90)
        if len(ils) == 1:
            page.insert_text((x + 3, ys["INVERT LEVEL"] + 4), f"{ils[0]:.2f}", fontsize=5, rotate=90)
        else:
            page.insert_text((x - 3, ys["INVERT LEVEL"] + 4), f"{ils[0]:.2f}", fontsize=5, rotate=90)
            page.insert_text((x + 8, ys["INVERT LEVEL"] + 4), f"{ils[1]:.2f}", fontsize=5, rotate=90)
        page.insert_text((x + 3, ys["DEPTH TO INVERT"] + 4), depth, fontsize=5, rotate=90)
        page.insert_text((x + 3, ys["CHAINAGE"] + 4), f"{ch:.2f}", fontsize=5, rotate=90)
    for ch, sl in surface:
        x = x_of(ch)
        ys = {label: band_top + j * row for j, label in enumerate(BANDS)}
        page.insert_text((x + 3, ys["FINISHED SURFACE LEVEL"] + 4), f"{sl:.2f}", fontsize=5, rotate=90)
        page.insert_text((x + 3, ys["CHAINAGE"] + 4), f"{ch:.2f}", fontsize=5, rotate=90)
    for (a, b), (desc, grade, length) in zip(zip(stations, stations[1:]), pipes):
        mx = (x_of(a[1]) + x_of(b[1])) / 2
        ys = {label: band_top + j * row for j, label in enumerate(BANDS)}
        page.insert_text((mx - 35, ys["PIPE DETAILS"]), desc, fontsize=5)
        page.insert_text((mx - 8, ys["GRADE"]), grade, fontsize=5)
        page.insert_text((mx - 8, ys["LENGTH"]), length, fontsize=5)


def make_long_sections(path: Path, rev: str = "B", line_a_pipes=None) -> None:
    doc = fitz.open()
    page = doc.new_page(width=A3[0], height=A3[1])
    _long_section(page, 20, "LONG SECTION - LINE A", LINE_A, line_a_pipes or LINE_A_PIPES, LINE_A_SURFACE)
    _long_section(page, 400, "LONG SECTION - LINE B", LINE_B, LINE_B_PIPES)
    _title_block(page, "STORMWATER LONG SECTIONS", "C-301", rev)
    doc.save(path)


def make_sample_set(out_dir: Path, revision: str = "B") -> list[Path]:
    """Revision "B" has every planted issue. Revision "C" is the designer's next issue with
    three of them fixed (for trying out review comparison):
      * SWP3 plan IL corrected to 103.25 (matches the long section)
      * SWP4->HW1 plan label corrected to DN525
      * SWP2->SWP3 long-section grade label corrected to 0.80%
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    plan, ls = out_dir / "C-201 Drainage Plan.pdf", out_dir / "C-301 Long Sections.pdf"
    if revision == "B":
        make_plan(plan)
        make_long_sections(ls)
    elif revision == "C":
        pits = {**PLAN_PITS, "SWP3": (500, 300, "SL 104.90", "IL 103.25")}
        pipes = [(a, b, "DN525 RCP CL3 @ 0.50%" if (a, b) == ("SWP4", "HW1") else t) for a, b, t in PLAN_PIPES]
        ls_pipes = [(d, "0.80%" if d.startswith("DN450") else g, ln) for d, g, ln in LINE_A_PIPES]
        make_plan(plan, "C", pits, pipes)
        make_long_sections(ls, "C", ls_pipes)
    else:
        raise ValueError(f"unknown sample revision {revision!r} (B or C)")
    return [plan, ls]


if __name__ == "__main__":
    import sys

    for p in make_sample_set(Path(sys.argv[1] if len(sys.argv) > 1 else "sample"), sys.argv[2] if len(sys.argv) > 2 else "B"):
        print(p)
