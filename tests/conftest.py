from pathlib import Path

import pytest

from siris.sample import make_sample_set


@pytest.fixture(scope="session")
def sample_files(tmp_path_factory) -> list[tuple[Path, str]]:
    paths = make_sample_set(tmp_path_factory.mktemp("sample"))
    return [(p, p.name) for p in paths]


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    """Every test gets its own data dir and no real LLM."""
    from siris.config import get_settings

    monkeypatch.setenv("SIRIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SIRIS_LLM_PROVIDER", "none")
    # empty (not unset) so a developer's .env can't point tests at a real Archive
    monkeypatch.setenv("SIRIS_ARCHIVE_BASE_URL", "")
    monkeypatch.setenv("SIRIS_ARCHIVE_API_KEY", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
