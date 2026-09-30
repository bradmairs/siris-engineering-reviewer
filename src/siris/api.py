"""Web API + static UI."""

from __future__ import annotations

import base64
import logging
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import store
from .config import get_settings
from .engine import run_review
from .extraction.pdf import render_page_png
from .llm.provider import get_provider
from .model import Project, ReviewSettings
from .report.html import render_html
from .report.markup import build_markup
from .standards.library import list_profiles

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "web" / "static"
MAX_UPLOAD_MB = 200

app = FastAPI(title="Siris Engineering Reviewer", version="0.1.0")
_executor = ThreadPoolExecutor(max_workers=1)  # one review at a time; PDF work is CPU-heavy
_lock = threading.Lock()


# --------------------------------------------------------------------------
# Optional basic auth
# --------------------------------------------------------------------------


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    s = get_settings()
    if s.auth_user and s.auth_password and request.url.path != "/api/health":
        header = request.headers.get("authorization", "")
        ok = False
        if header.lower().startswith("basic "):
            try:
                user, _, pw = base64.b64decode(header[6:]).decode().partition(":")
                ok = secrets.compare_digest(user, s.auth_user) and secrets.compare_digest(pw, s.auth_password)
            except ValueError:
                ok = False
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="siris"'})
    return await call_next(request)


# --------------------------------------------------------------------------
# Background runs
# --------------------------------------------------------------------------


def _run(rid: str) -> None:
    def progress(msg: str) -> None:
        with _lock:
            r = store.load(rid)
            r.progress = msg
            store.save(r)

    try:
        with _lock:
            r = store.load(rid)
            r.status, r.error = "running", None
            store.save(r)
        r = run_review(r, store.files(rid), progress, manual_model=store.manual_model(rid), previous=_previous(r))
        r.status, r.progress = "done", ""
    except Exception as e:  # report any failure to the UI rather than leaving it 'running'
        log.exception("review %s failed", rid)
        r = store.load(rid)
        r.status, r.error, r.progress = "error", f"{type(e).__name__}: {e}", ""
    with _lock:
        store.save(r)


def _previous(r):
    """The earlier review this one is compared with, if set and still available."""
    pid = r.settings.compare_to
    if not pid or pid == r.id:
        return None
    try:
        prev = store.load(pid)
    except KeyError:
        return None
    return prev if prev.status == "done" else None


def _check_compare_to(pid: str | None, rid: str | None = None) -> None:
    if not pid:
        return
    if pid == rid:
        raise HTTPException(400, "a review cannot be compared with itself")
    try:
        store.load(pid)
    except KeyError:
        raise HTTPException(400, f"review {pid} to compare with was not found")


def _queue(rid: str) -> None:
    with _lock:
        r = store.load(rid)
        r.status, r.progress = "queued", "Waiting to start"
        store.save(r)
    _executor.submit(_run, rid)


def _get(rid: str):
    try:
        return store.load(rid)
    except KeyError:
        raise HTTPException(404, "review not found")


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------


@app.get("/api/health")
def health() -> dict[str, Any]:
    s = get_settings()
    p = get_provider(s)
    model = getattr(p, "model", None) or (s.ollama_model if p.name == "ollama" else None)
    return {"ok": True, "llm_provider": p.name, "llm_model": model, "llm_available": p.available(), "default_profile": s.default_profile}


@app.get("/api/profiles")
def profiles() -> list[dict[str, str]]:
    return list_profiles()


@app.get("/api/reviews")
def reviews() -> list[dict]:
    return store.list_reviews()


@app.post("/api/reviews")
async def create_review(
    files: list[UploadFile] = File(...),
    name: str = Form("Untitled project"),
    profile: str = Form(""),
    use_ai: bool = Form(True),
    use_vision: bool = Form(False),
    notes: str = Form(""),
    compare_to: str = Form(""),
) -> dict[str, str]:
    uploads = []
    total = 0
    for f in files:
        data = await f.read()
        total += len(data)
        if not data.startswith(b"%PDF"):
            raise HTTPException(400, f"{f.filename} is not a PDF")
        uploads.append((f.filename or "drawing.pdf", data))
    if total > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"upload larger than {MAX_UPLOAD_MB} MB")
    if not uploads:
        raise HTTPException(400, "no files")
    rs = ReviewSettings(
        profile=profile or get_settings().default_profile,
        use_ai=use_ai,
        use_vision_extraction=use_vision,
        context_notes=[n.strip() for n in notes.splitlines() if n.strip()],
        compare_to=compare_to or None,
    )
    _check_compare_to(rs.compare_to)
    if rs.profile not in {p["id"] for p in list_profiles()}:
        raise HTTPException(400, f"unknown profile {rs.profile}")
    r = store.create(name.strip() or "Untitled project", uploads, rs)
    _queue(r.id)
    return {"id": r.id}


@app.get("/api/reviews/{rid}")
def get_review(rid: str) -> JSONResponse:
    r = _get(rid)
    data = r.model_dump(mode="json")
    for sh in data["project"]["sheets"]:
        sh.pop("text", None)  # large and not needed by the UI
    for s in data["project"]["network"]["structures"].values():
        s.pop("observations", None)
    for p in data["project"]["network"]["pipes"]:
        p.pop("observations", None)
    data["counts"] = r.counts()
    data["has_manual_model"] = store.manual_model(rid) is not None
    return JSONResponse(data)


class RerunBody(BaseModel):
    profile: str | None = None
    context_notes: list[str] | None = None
    pipe_overrides: dict[str, dict[str, Any]] | None = None
    use_ai: bool | None = None
    use_vision_extraction: bool | None = None
    compare_to: str | None = None  # "" clears it


@app.post("/api/reviews/{rid}/rerun")
def rerun(rid: str, body: RerunBody) -> dict[str, str]:
    r = _get(rid)
    if r.status in ("queued", "running"):
        raise HTTPException(409, "review is already running")
    upd = body.model_dump(exclude_none=True)
    if "profile" in upd and upd["profile"] not in {p["id"] for p in list_profiles()}:
        raise HTTPException(400, "unknown profile")
    if "compare_to" in upd:
        upd["compare_to"] = upd["compare_to"] or None
        _check_compare_to(upd["compare_to"], rid)
    r.settings = r.settings.model_copy(update=upd)
    with _lock:
        store.save(r)
    _queue(rid)
    return {"id": rid}


class DispositionBody(BaseModel):
    status: Literal["open", "accepted", "dismissed"]
    note: str | None = None


@app.post("/api/reviews/{rid}/findings/{fid}/disposition")
def disposition(rid: str, fid: str, body: DispositionBody) -> dict[str, str]:
    with _lock:
        r = _get(rid)
        f = next((f for f in r.findings if f.id == fid), None)
        if not f:
            raise HTTPException(404, "finding not found")
        f.disposition, f.disposition_note = body.status, body.note
        if body.status == "open" and not body.note:
            r.settings.dispositions.pop(f.fingerprint, None)
        else:
            r.settings.dispositions[f.fingerprint] = {"status": body.status, "note": body.note or ""}
        store.save(r)
    return {"ok": "saved"}


@app.get("/api/reviews/{rid}/model")
def get_model(rid: str) -> JSONResponse:
    r = _get(rid)
    return JSONResponse(r.project.model_dump(mode="json"), headers={"Content-Disposition": f'attachment; filename="{rid}-model.json"'})


@app.put("/api/reviews/{rid}/model")
def put_model(rid: str, project: Project) -> dict[str, str]:
    _get(rid)
    store.save_manual_model(rid, project)
    _queue(rid)
    return {"id": rid}


@app.delete("/api/reviews/{rid}/model")
def delete_model(rid: str) -> dict[str, str]:
    _get(rid)
    store.save_manual_model(rid, None)
    _queue(rid)
    return {"id": rid}


@app.get("/api/reviews/{rid}/report.html", response_class=HTMLResponse)
def report(rid: str) -> str:
    return render_html(_get(rid))


@app.get("/api/reviews/{rid}/markup.pdf")
def markup(rid: str) -> Response:
    r = _get(rid)
    return Response(
        build_markup(r, store.files(rid)),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{r.project.name} - pre-review.pdf"'},
    )


@app.get("/api/reviews/{rid}/page/{file_index}/{page}.png")
def page_png(rid: str, file_index: int, page: int, dpi: int = 100) -> Response:
    files = store.files(rid) if _get(rid) else []
    if not 0 <= file_index < len(files):
        raise HTTPException(404, "file not found")
    try:
        png = render_page_png(files[file_index][0], page, dpi=max(40, min(dpi, 200)))
    except (IndexError, ValueError):
        raise HTTPException(404, "page not found")
    return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=3600"})


@app.delete("/api/reviews/{rid}")
def delete_review(rid: str) -> dict[str, str]:
    _get(rid)
    store.delete(rid)
    return {"ok": "deleted"}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
