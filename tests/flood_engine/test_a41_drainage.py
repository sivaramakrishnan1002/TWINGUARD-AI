"""A41: drainage sink A41-DRAIN-LC-v1 (ASSUMPTION), off by default."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, Path(__file__).resolve().parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from services.flood_engine import drainage, hires, scenario  # noqa: E402
from test_a25 import _grid, static_root  # noqa: E402,F401


def _digest(run_dir: Path, name: str) -> str:
    h = hashlib.sha256()
    with np.load(run_dir / name, allow_pickle=False) as z:
        for k in sorted(z.files):
            h.update(k.encode())
            h.update(np.ascontiguousarray(z[k]).tobytes())
    return h.hexdigest()


def test_params_off_by_default(monkeypatch):
    monkeypatch.delenv(drainage.ENV, raising=False)
    assert drainage.params(None) is None and drainage.params(False) is None
    p = drainage.params({"urban_mm_h": 20, "rural_mm_h": 3})
    assert p == {"rule_id": drainage.RULE_ID, "urban_mm_h": 20.0, "rural_mm_h": 3.0, "basis": "ASSUMPTION"}
    monkeypatch.setenv(drainage.ENV, "1")
    assert drainage.params(None)["rule_id"] == drainage.RULE_ID
    with pytest.raises(ValueError):
        drainage.params({"urban_mm_h": -1})


def test_capacity_by_land_cover():
    lc = np.array([[50, 40, 80], [10, 50, 60]], np.int16)
    act = np.array([[1, 1, 1], [1, 0, 1]], bool)
    cap = drainage.capacity_mm_h(lc, act, {"urban_mm_h": 25.0, "rural_mm_h": 4.0})
    np.testing.assert_array_equal(cap, np.array([[25, 4, 0], [4, 0, 4]], np.float32))


def test_apply_adds_to_loss_and_keeps_mass_balance():
    g = _grid()
    lc = np.full(g.z.shape, 40, np.int16)
    base = hires.run(g, [40.0, 60.0, 5.0], 3600, 6 * 3600, 1800)
    gd = drainage.apply(g, lc, drainage.params({"urban_mm_h": 0, "rural_mm_h": 10}))
    assert drainage.apply(g, lc, None) is g
    np.testing.assert_allclose(gd.infiltration_mm_h[g.active], np.asarray(g.infiltration_mm_h)[g.active] + 10, rtol=1e-6)
    dr = hires.run(gd, [40.0, 60.0, 5.0], 3600, 6 * 3600, 1800)
    assert np.nansum(dr.peak_m) < np.nansum(base.peak_m)  # drains remove water
    assert dr.diagnostics["infiltration_m3"] > base.diagnostics["infiltration_m3"]
    assert abs(dr.diagnostics["mass_balance_relative_error"]) < 1e-3


def test_scenario_off_is_unchanged_and_on_is_recorded(static_root, tmp_path, monkeypatch):
    monkeypatch.delenv(drainage.ENV, raising=False)
    a = scenario.run_scenario(static_root, tmp_path / "a", mode="event", event_key="2015-12-01", duration_hours=6, use_cache=False)
    b = scenario.run_scenario(static_root, tmp_path / "b", mode="event", event_key="2015-12-01", duration_hours=6, use_cache=False)
    assert a["drainage"] is None and "drainage" not in a["request"]
    for name in ("frames.npz", "peak.npz"):  # deterministic and unchanged when off
        assert _digest(tmp_path / "a" / a["run_id"], name) == _digest(tmp_path / "b" / b["run_id"], name)
    c = scenario.run_scenario(static_root, tmp_path / "c", mode="event", event_key="2015-12-01", duration_hours=6, use_cache=False,
                              drainage={"urban_mm_h": 30, "rural_mm_h": 5})
    assert c["drainage"]["basis"] == "ASSUMPTION" and c["request"]["drainage"]["urban_mm_h"] == 30.0
    assert c["run_id"].split("-")[-1] != a["run_id"].split("-")[-1]  # different request key
    assert c["summary"]["flooded_area_km2"] <= a["summary"]["flooded_area_km2"]
