"""Standards profiles fetched from the Siris Engineering Archive API (mocked)."""

import httpx
import pytest

from siris.config import get_settings
from siris.engine import run_review
from siris.model import Review, ReviewSettings
from siris.standards import library

KEY = "test-read-key"

PARENT = {
    "id": "archive-base",
    "name": "Archive base",
    "description": "",
    "extends": None,
    "abstract": True,
    "rules": [
        {"id": "AB-COVER", "parameter": "min_cover_m.road", "value": 0.6, "title": "Cover", "document": "Doc A", "clause": "1.1", "verified": True, "note": None},
        {"id": "AB-DIA", "parameter": "min_diameter_mm", "value": 300, "title": "Min DN", "document": "Doc A", "clause": "1.2", "verified": True, "note": None},
    ],
}
CHILD = {
    "id": "archive-council",
    "name": "Archive council",
    "description": "Council profile from the Archive",
    "extends": "archive-base",
    "abstract": False,
    "rules": [
        {"id": "AC-COVER", "parameter": "min_cover_m.road", "value": 0.75, "title": "Cover", "document": "Council manual v3", "clause": "7.4.2", "verified": True, "note": "below subgrade"},
    ],
}
LISTING = [
    {"slug": "archive-base", "name": "Archive base", "category": "stormwater", "jurisdiction": "VIC", "extends": None, "abstract": True},
    {"slug": "archive-council", "name": "Archive council", "category": "stormwater", "jurisdiction": "VIC", "extends": "archive-base", "abstract": False},
]


@pytest.fixture
def archive(monkeypatch):
    """Configure the Archive and serve PARENT/CHILD from a mock transport. Yields the request log."""
    seen: list[httpx.Request] = []
    profiles = {"archive-base": PARENT, "archive-council": CHILD}

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.headers.get("X-API-Key") != KEY:
            return httpx.Response(401)
        if req.url.path == "/api/external/standards":
            return httpx.Response(200, json={"items": LISTING})
        slug = req.url.path.removeprefix("/api/external/standards/")
        if slug in profiles:
            return httpx.Response(200, json=profiles[slug])
        return httpx.Response(404, json={"detail": "not found"})

    monkeypatch.setenv("SIRIS_ARCHIVE_BASE_URL", "http://archive.local:8000/")
    monkeypatch.setenv("SIRIS_ARCHIVE_API_KEY", KEY)
    monkeypatch.setattr(library, "_transport", httpx.MockTransport(handler))
    get_settings.cache_clear()
    yield seen


def test_fetch_and_parse(archive):
    p = library.load_profile("archive-council")
    assert (p.id, p.name, p.source) == ("archive-council", "Archive council", "archive")
    r = p.rule("min_cover_m.road")
    assert (r.value, r.document, r.clause, r.verified, r.note) == (0.75, "Council manual v3", "7.4.2", True, "below subgrade")
    req = archive[0]
    assert req.url.host == "archive.local" and req.url.path == "/api/external/standards/archive-council"
    assert req.headers["X-API-Key"] == KEY


def test_extends_chain_resolved_from_archive(archive):
    p = library.load_profile("archive-council")
    assert p.value("min_cover_m.road") == 0.75  # child overrides parent
    assert p.value("min_diameter_mm") == 300  # inherited from the Archive-hosted parent
    assert [r.url.path for r in archive] == ["/api/external/standards/archive-council", "/api/external/standards/archive-base"]


def test_list_profiles_merges_archive_and_local(archive):
    by_id = {p["id"]: p for p in library.list_profiles()}
    assert by_id["archive-council"]["source"] == "archive"
    assert "archive-base" not in by_id  # abstract
    assert by_id["vic-council-idm"]["source"] == "local"  # bundled profiles still offered


def test_local_profile_used_when_not_in_archive(archive):
    p = library.load_profile("melbourne-water")
    assert p.source == "local" and p.value("min_diameter_mm") == 375


def test_unknown_everywhere_raises(archive):
    with pytest.raises(KeyError):
        library.load_profile("nope")


def test_archive_down_falls_back_to_local(monkeypatch, archive):
    def boom(req):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(library, "_transport", httpx.MockTransport(boom))
    p = library.load_profile("vic-council-idm")
    assert p.source == "local" and p.value("min_cover_m.road") == 0.60
    assert all(x["source"] == "local" for x in library.list_profiles())
    with pytest.raises(library.ArchiveError):
        library.load_profile("archive-council")  # Archive-only profile cannot be served


def test_bad_key_is_reported(monkeypatch, archive):
    monkeypatch.setenv("SIRIS_ARCHIVE_API_KEY", "wrong")
    get_settings.cache_clear()
    with pytest.raises(library.ArchiveError, match="API key"):
        library.load_profile("archive-council")


def test_fallback_to_bundled_yaml_when_unconfigured(monkeypatch):
    def fail(req):
        raise AssertionError("Archive must not be called when it is not configured")

    monkeypatch.setenv("SIRIS_ARCHIVE_BASE_URL", "")
    monkeypatch.setenv("SIRIS_ARCHIVE_API_KEY", "")
    monkeypatch.setattr(library, "_transport", httpx.MockTransport(fail))
    get_settings.cache_clear()
    assert not library.archive_configured()
    p = library.load_profile("vic-council-idm")
    assert p.source == "local" and p.value("min_cover_m.road") == 0.60
    assert {x["id"] for x in library.list_profiles()} >= {"vic-council-idm", "melbourne-water", "private-as3500"}


def test_review_uses_archive_rules(archive, sample_files):
    r = run_review(Review(id="a", created="now", settings=ReviewSettings(profile="archive-council", use_ai=False)), sample_files)
    cover = [f for f in r.findings if f.check == "standards.cover"]
    assert cover and all(f.requirement.value == 0.75 and f.requirement.clause == "7.4.2" and f.requirement.verified for f in cover)
    assert "Standards:" not in (r.ai_status or "")


def test_review_notes_local_fallback(monkeypatch, archive, sample_files):
    monkeypatch.setattr(library, "_transport", httpx.MockTransport(lambda req: httpx.Response(503)))
    r = run_review(Review(id="b", created="now", settings=ReviewSettings(profile="vic-council-idm", use_ai=False)), sample_files)
    assert "bundled local rule values" in r.ai_status
