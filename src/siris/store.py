"""File-based storage: one folder per review under SIRIS_DATA_DIR/reviews.

    reviews/<id>/review.json        settings, extracted model, findings
    reviews/<id>/files/NN_<name>    uploaded PDFs (NN keeps upload order)
    reviews/<id>/manual_model.json  engineer-corrected design model (optional)
"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .config import get_settings
from .model import Project, Review, ReviewSettings


def root() -> Path:
    r = Path(get_settings().data_dir) / "reviews"
    r.mkdir(parents=True, exist_ok=True)
    return r


def review_dir(rid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", rid):
        raise KeyError(rid)
    return root() / rid


def _safe_name(name: str) -> str:
    name = Path(name).name
    return re.sub(r"[^A-Za-z0-9 ._()\-]", "_", name)[:120] or "drawing.pdf"


def create(name: str, uploads: list[tuple[str, bytes]], settings: ReviewSettings) -> Review:
    rid = uuid.uuid4().hex[:12]
    d = root() / rid
    (d / "files").mkdir(parents=True)
    for i, (fname, data) in enumerate(uploads):
        (d / "files" / f"{i:02d}_{_safe_name(fname)}").write_bytes(data)
    review = Review(id=rid, created=datetime.now(timezone.utc).isoformat(timespec="seconds"), settings=settings)
    review.project.name = name
    save(review)
    return review


def files(rid: str) -> list[tuple[Path, str]]:
    """(path, display name) in upload order."""
    return [(p, p.name[3:]) for p in sorted((review_dir(rid) / "files").glob("*.pdf"))]


def save(review: Review) -> None:
    d = review_dir(review.id)
    tmp = d / "review.json.tmp"
    tmp.write_text(review.model_dump_json())
    tmp.replace(d / "review.json")


def load(rid: str) -> Review:
    p = review_dir(rid) / "review.json"
    if not p.exists():
        raise KeyError(rid)
    return Review.model_validate_json(p.read_text())


def list_reviews() -> list[dict]:
    out = []
    for d in root().iterdir():
        p = d / "review.json"
        if not p.exists():
            continue
        try:
            r = Review.model_validate_json(p.read_text())
        except ValueError:
            continue
        out.append({"id": r.id, "name": r.project.name, "created": r.created, "status": r.status, "counts": r.counts(), "profile": r.settings.profile})
    return sorted(out, key=lambda x: x["created"], reverse=True)


def delete(rid: str) -> None:
    shutil.rmtree(review_dir(rid))


def save_manual_model(rid: str, project: Project | None) -> None:
    p = review_dir(rid) / "manual_model.json"
    if project is None:
        p.unlink(missing_ok=True)
    else:
        p.write_text(project.model_dump_json(indent=1))


def manual_model(rid: str) -> Project | None:
    p = review_dir(rid) / "manual_model.json"
    return Project.model_validate(json.loads(p.read_text())) if p.exists() else None
