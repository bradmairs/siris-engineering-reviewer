"""Command line: review PDFs without the web UI, generate the demo set, or run the server."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path


def _review(args) -> int:
    from .engine import run_review
    from .model import Review, ReviewSettings
    from .report.html import render_html
    from .report.markup import build_markup

    files = [(Path(p), Path(p).name) for p in args.pdfs]
    for p, _ in files:
        if not p.exists():
            print(f"not found: {p}", file=sys.stderr)
            return 2
    rs = ReviewSettings(profile=args.profile, use_ai=not args.no_ai, use_vision_extraction=args.vision, context_notes=args.note or [])
    review = Review(id="cli", created=datetime.now(timezone.utc).isoformat(timespec="seconds"), settings=rs)
    review.project.name = args.name
    previous = Review.model_validate_json(Path(args.compare).read_text()) if args.compare else None
    run_review(review, files, progress=lambda m: print(f"… {m}", file=sys.stderr), previous=previous)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.html").write_text(render_html(review))
    (out / "marked-up.pdf").write_bytes(build_markup(review, files))
    (out / "review.json").write_text(review.model_dump_json(indent=1))

    c = review.counts()
    print(f"\n{review.project.name}: {c['critical']} critical, {c['major']} major, {c['check']} check, {c['optimisation']} optimisation, {c['info']} info")
    for f in review.findings:
        print(f"  {f.id:8} {f.severity.value:12} {f.title} — {f.subject}")
    if review.ai_status:
        print(f"\n{review.ai_status}")
    print(f"\nReport: {out / 'report.html'}\nMarked-up PDF: {out / 'marked-up.pdf'}")
    return 0


def _demo(args) -> int:
    from .sample import make_sample_set

    for p in make_sample_set(Path(args.out), args.revision):
        print(p)
    return 0


def _profiles(args) -> int:
    from .standards.library import list_profiles

    for p in list_profiles():
        print(f"{p['id']:22} {p['name']}")
    return 0


def _serve(args) -> int:
    import uvicorn

    uvicorn.run("siris.api:app", host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="siris", description="Pre-review civil/water engineering drawings against Victorian standards.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("review", help="review one or more PDFs")
    r.add_argument("pdfs", nargs="+")
    r.add_argument("--name", default="Untitled project")
    r.add_argument("--profile", default="vic-council-idm")
    r.add_argument("--out", default="siris-review")
    r.add_argument("--no-ai", action="store_true", help="deterministic checks only")
    r.add_argument("--vision", action="store_true", help="also read every sheet with the vision model")
    r.add_argument("--note", action="append", help="context note for the AI reviewers (repeatable)")
    r.add_argument("--compare", metavar="REVIEW_JSON", help="review.json of an earlier revision to compare against")
    r.set_defaults(fn=_review)

    d = sub.add_parser("demo", help="write a sample drawing set with planted errors")
    d.add_argument("--out", default="sample")
    d.add_argument("--revision", default="B", choices=["B", "C"], help="C = next issue with three errors fixed (try review comparison)")
    d.set_defaults(fn=_demo)

    p = sub.add_parser("profiles", help="list standards profiles")
    p.set_defaults(fn=_profiles)

    s = sub.add_parser("serve", help="run the web UI")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8080)
    s.set_defaults(fn=_serve)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
