import pytest

from siris.checks.hydraulic import manning_full
from siris.standards.library import list_profiles, load_profile


def test_manning_full_bore():
    # DN300 at 1% with n=0.013: V ≈ 1.37 m/s, Q ≈ 97 L/s (hand calc)
    q, v = manning_full(300, 1.0, 0.013)
    assert v == pytest.approx(1.367, abs=0.005)
    assert q == pytest.approx(0.0966, abs=0.0005)


def test_profiles_load_and_inherit():
    ids = {p["id"] for p in list_profiles()}
    assert {"vic-council-idm", "melbourne-water", "private-as3500"} <= ids
    assert "base-vic-stormwater" not in ids  # abstract
    mw = load_profile("melbourne-water")
    assert mw.value("min_diameter_mm") == 375  # overridden
    assert mw.value("min_cover_m.road") == 0.60  # inherited
    assert mw.rule("min_diameter_mm").document.startswith("Melbourne Water")


def test_every_rule_has_a_source():
    for p in list_profiles():
        for r in load_profile(p["id"]).rules:
            assert r.document, (p["id"], r.id)


def test_user_profile_dir_overrides(tmp_path, monkeypatch):
    from siris.config import get_settings

    (tmp_path / "my-council.yaml").write_text(
        "id: my-council\nname: My council\nextends: vic-council-idm\nrules:\n"
        "  - {id: MC-COVER, parameter: min_cover_m.road, value: 0.75, title: Cover, document: My manual, clause: '4.2', verified: true}\n"
    )
    monkeypatch.setenv("SIRIS_STANDARDS_DIR", str(tmp_path))
    get_settings.cache_clear()
    p = load_profile("my-council")
    r = p.rule("min_cover_m.road")
    assert (r.value, r.clause, r.verified) == (0.75, "4.2", True)
    assert p.value("min_diameter_mm") == 300
