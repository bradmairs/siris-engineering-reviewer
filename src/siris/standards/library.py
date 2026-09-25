"""Standards library: rule values with their source document and clause.

Rules live in YAML profiles (one per authority / context). A profile can
`extend` another and override individual rules. Every rule keeps where the
value came from and whether that has been verified against the source
document, and every finding carries its rule through to the report.

Profiles come from the Siris Engineering Archive when it is configured
(SIRIS_ARCHIVE_BASE_URL + SIRIS_ARCHIVE_API_KEY), fetched live on every load.
Otherwise, and as a fallback for anything the Archive cannot provide, they
come from the built-in library (./library/profiles) plus SIRIS_STANDARDS_DIR,
a folder of your own YAML files that adds profiles or overrides built-in ones.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import yaml
from pydantic import BaseModel, Field

from ..config import get_settings
from ..model import Requirement

log = logging.getLogger(__name__)
BUILTIN_DIR = Path(__file__).parent / "library" / "profiles"


class Rule(BaseModel):
    id: str
    parameter: str  # dotted key, e.g. "min_cover_m.road"
    value: Any
    title: str
    document: str | None = None
    clause: str | None = None
    verified: bool = False
    note: str | None = None

    def requirement(self, description: str | None = None) -> Requirement:
        return Requirement(
            rule_id=self.id,
            description=description or self.title,
            value=self.value,
            document=self.document,
            clause=self.clause,
            verified=self.verified,
        )


class Profile(BaseModel):
    id: str
    name: str
    description: str = ""
    extends: str | None = None
    rules: list[Rule] = Field(default_factory=list)
    source: str = "local"  # archive / local / mixed (some of the extends chain came from each)

    def by_param(self) -> dict[str, Rule]:
        return {r.parameter: r for r in self.rules}

    def rule(self, parameter: str) -> Rule | None:
        return self.by_param().get(parameter)

    def value(self, parameter: str, default: Any = None) -> Any:
        r = self.rule(parameter)
        return r.value if r else default


# --------------------------------------------------------------------------
# Sources
#
# 1. Siris Engineering Archive (when SIRIS_ARCHIVE_BASE_URL and SIRIS_ARCHIVE_API_KEY
#    are set): profiles are fetched live on every load, parents included.
# 2. Local YAML: the built-in library plus SIRIS_STANDARDS_DIR. Always the
#    fallback, so the app still works standalone or if the Archive is down.
# --------------------------------------------------------------------------


class ArchiveError(RuntimeError):
    pass


def archive_configured() -> bool:
    s = get_settings()
    return bool(s.archive_base_url and s.archive_api_key)


_transport: httpx.BaseTransport | None = None  # tests swap in httpx.MockTransport


def _archive_client() -> httpx.Client:
    s = get_settings()
    return httpx.Client(
        base_url=str(s.archive_base_url).rstrip("/"),
        headers={"X-API-Key": s.archive_api_key or "", "Accept": "application/json"},
        timeout=s.archive_timeout_s,
        transport=_transport,
    )


def _archive_get(path: str) -> Any:
    try:
        with _archive_client() as c:
            r = c.get(path)
    except httpx.HTTPError as e:
        raise ArchiveError(f"Siris Engineering Archive unreachable: {e}") from e
    if r.status_code == 404:
        raise KeyError(path)
    if r.status_code in (401, 403):
        raise ArchiveError("Siris Engineering Archive rejected the API key (check SIRIS_ARCHIVE_API_KEY)")
    if r.status_code >= 400:
        raise ArchiveError(f"Siris Engineering Archive returned HTTP {r.status_code} for {path}")
    try:
        return r.json()
    except ValueError as e:
        raise ArchiveError(f"Siris Engineering Archive returned invalid JSON for {path}") from e


def _profile_files() -> dict[str, Path]:
    files = {p.stem: p for p in BUILTIN_DIR.glob("*.yaml")}
    extra = get_settings().standards_dir
    if extra and Path(extra).is_dir():
        files.update({p.stem: p for p in Path(extra).glob("*.yaml")})
    return files


def _load_local(pid: str) -> dict:
    files = _profile_files()
    if pid not in files:
        raise KeyError(f"Unknown standards profile '{pid}'. Available: {', '.join(sorted(files))}")
    with open(files[pid]) as fh:
        return yaml.safe_load(fh)


def _load_raw(pid: str) -> tuple[dict, str]:
    """One profile (without its parents) and where it came from: 'archive' or 'local'."""
    if archive_configured():
        try:
            return _archive_get(f"/api/external/standards/{quote(pid, safe='')}"), "archive"
        except (KeyError, ArchiveError) as e:
            if pid not in _profile_files():
                if isinstance(e, KeyError):
                    raise KeyError(f"Unknown standards profile '{pid}' (not in the Archive or the local library)") from None
                raise
            log.warning("standards profile %s: using local copy (%s)", pid, e if isinstance(e, ArchiveError) else "not in Archive")
    return _load_local(pid), "local"


def load_profile(pid: str) -> Profile:
    """Load a profile, merging its `extends` chain (child rules override parent rules by parameter)."""
    chain: list[dict] = []
    sources: list[str] = []
    seen: set[str] = set()
    cur: str | None = pid
    while cur:
        if cur in seen:
            raise ValueError(f"Circular 'extends' in standards profile {cur}")
        seen.add(cur)
        raw, src = _load_raw(cur)
        chain.append(raw)
        sources.append(src)
        cur = raw.get("extends")
    merged: dict[str, dict] = {}
    for raw in reversed(chain):
        for r in raw.get("rules") or []:
            merged[r["parameter"]] = r
    top = chain[0]
    return Profile(
        id=top.get("id") or pid,
        name=top.get("name") or pid,
        description=top.get("description") or "",
        extends=top.get("extends"),
        rules=[Rule(**{k: v for k, v in r.items() if k in Rule.model_fields}) for r in merged.values()],
        source="archive" if set(sources) == {"archive"} else "local" if set(sources) == {"local"} else "mixed",
    )


def list_profiles() -> list[dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for pid in sorted(_profile_files()):
        raw = _load_local(pid)
        if raw.get("abstract"):
            continue
        out[pid] = {"id": pid, "name": raw.get("name", pid), "description": raw.get("description", ""), "source": "local"}
    if archive_configured():
        try:
            data = _archive_get("/api/external/standards")
            items = data.get("items", []) if isinstance(data, dict) else data
        except (KeyError, ArchiveError) as e:
            log.warning("could not list Archive standards profiles, showing local ones only: %s", e)
            items = []
        for it in items:
            if it.get("abstract"):
                continue
            slug = it["slug"]
            desc = " · ".join(x for x in (it.get("category"), it.get("jurisdiction")) if x)
            out[slug] = {"id": slug, "name": it.get("name") or slug, "description": desc, "source": "archive"}
    return sorted(out.values(), key=lambda p: p["id"])
