"""Standards library: rule values with their source document and clause.

Rules live in YAML profiles (one per authority / context). A profile can
`extend` another and override individual rules. Every rule keeps where the
value came from and whether that has been verified against the source
document, and every finding carries its rule through to the report.

Built-in profiles ship in ./library/profiles. Point SIRIS_STANDARDS_DIR at a
folder of your own YAML files to add profiles or override built-in ones.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from ..config import get_settings
from ..model import Requirement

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

    def by_param(self) -> dict[str, Rule]:
        return {r.parameter: r for r in self.rules}

    def rule(self, parameter: str) -> Rule | None:
        return self.by_param().get(parameter)

    def value(self, parameter: str, default: Any = None) -> Any:
        r = self.rule(parameter)
        return r.value if r else default


def _profile_files() -> dict[str, Path]:
    files = {p.stem: p for p in BUILTIN_DIR.glob("*.yaml")}
    extra = get_settings().standards_dir
    if extra and Path(extra).is_dir():
        files.update({p.stem: p for p in Path(extra).glob("*.yaml")})
    return files


def _load_raw(pid: str) -> dict:
    files = _profile_files()
    if pid not in files:
        raise KeyError(f"Unknown standards profile '{pid}'. Available: {', '.join(sorted(files))}")
    with open(files[pid]) as fh:
        return yaml.safe_load(fh)


def load_profile(pid: str) -> Profile:
    """Load a profile, merging its `extends` chain (child rules override parent rules by parameter)."""
    chain: list[dict] = []
    seen: set[str] = set()
    cur: str | None = pid
    while cur:
        if cur in seen:
            raise ValueError(f"Circular 'extends' in standards profile {cur}")
        seen.add(cur)
        raw = _load_raw(cur)
        chain.append(raw)
        cur = raw.get("extends")
    merged: dict[str, dict] = {}
    for raw in reversed(chain):
        for r in raw.get("rules", []):
            merged[r["parameter"]] = r
    top = chain[0]
    return Profile(
        id=top["id"],
        name=top.get("name", top["id"]),
        description=top.get("description", ""),
        extends=top.get("extends"),
        rules=[Rule(**r) for r in merged.values()],
    )


def list_profiles() -> list[dict[str, str]]:
    out = []
    for pid in sorted(_profile_files()):
        raw = _load_raw(pid)
        if raw.get("abstract"):
            continue
        out.append({"id": pid, "name": raw.get("name", pid), "description": raw.get("description", "")})
    return out
