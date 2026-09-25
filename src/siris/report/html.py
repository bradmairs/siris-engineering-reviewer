from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..checks.base import fmt
from ..model import Review
from ..standards.library import load_profile

_env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"), autoescape=select_autoescape(["html", "j2"]))


def render_html(review: Review) -> str:
    return _env.get_template("report.html.j2").render(r=review, counts=review.counts(), profile=load_profile(review.settings.profile), fmt=fmt)
