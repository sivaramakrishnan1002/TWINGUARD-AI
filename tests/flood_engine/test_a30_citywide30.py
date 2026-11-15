"""A30: citywide 30 m support - memory-mapped frame spill (identical results) and grid selection."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, Path(__file__).resolve().parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from services.flood_engine import hires, hires_torch, scenario  # noqa: E402
from test_a25 import _grid, static_root  # noqa: E402,F401

CUDA, _ = hires_torch.available()


def test_alloc_frames_spills_only_above_threshold(tmp_path, monkeypatch):
    small = hires.alloc_frames((2, 3, 4), np.uint16, 7, tmp_path / "s")
    assert not isinstance(small, np.memmap) and (small == 7).all()
    monkeypatch.setattr(hires, "SPILL_BYTES", 10)
    big = hires.alloc_frames((2, 3, 4), np.int16, -5, tmp_path / "s", "flow_u")
    assert isinstance(big, np.memmap) and (big == -5).all() and (tmp_path / "s" / "flow_u.npy").exists()
    assert not isinstance(hires.alloc_frames((2, 3, 4), np.int16, 0, None), np.memmap)  # no spill_dir -> RAM


def test_spilled_cpu_run_identical_to_ram(tmp_path, monkeypatch):
    g = _grid()
    ram = hires.run(g, [40.0, 60.0, 5.0], 3600, 3 * 3600, 1800)
    monkeypatch.setattr(hires, "SPILL_BYTES", 1)
    spill = hires.run(g, [40.0, 60.0, 5.0], 3600, 3 * 3600, 1800, spill_dir=tmp_path / "sp")
    assert isinstance(spill.frames_cm, np.memmap) and isinstance(spill.flow_u, np.memmap)
    np.testing.assert_array_equal(ram.frames_cm, spill.frames_cm)
    np.testing.assert_array_equal(ram.flow_wse, spill.flow_wse)


@pytest.mark.skipif(not CUDA, reason="CUDA unavailable")
def test_spilled_gpu_run_identical_to_ram(tmp_path, monkeypatch):
    g = _grid()
    ram = hires_torch.run(g, [40.0, 60.0, 5.0], 3600, 3 * 3600, 1800)
    monkeypatch.setattr(hires, "SPILL_BYTES", 1)
    spill = hires_torch.run(g, [40.0, 60.0, 5.0], 3600, 3 * 3600, 1800, spill_dir=tmp_path / "sp")
    assert isinstance(spill.frames_cm, np.memmap)
    np.testing.assert_array_equal(ram.frames_cm, spill.frames_cm)
    np.testing.assert_array_equal(ram.flow_v, spill.flow_v)


def test_scenario_with_spill_matches_and_cleans_up(static_root, tmp_path, monkeypatch):
    a = scenario.run_scenario(static_root, tmp_path / "a", mode="event", event_key="2015-12-01", duration_hours=6)
    monkeypatch.setattr(hires, "SPILL_BYTES", 1)
    b = scenario.run_scenario(static_root, tmp_path / "b", mode="event", event_key="2015-12-01", duration_hours=6)
    assert a["summary"] == b["summary"]
    for name in ("frames.npz", "flow.npz"):
        with np.load(tmp_path / "a" / a["run_id"] / name) as x, np.load(tmp_path / "b" / b["run_id"] / name) as y:
            for k in x.files:
                np.testing.assert_array_equal(x[k], y[k])
    assert not list((tmp_path / "b").glob(".spill-*")), "spill directory must be removed after the run"


def test_grid_name_selects_citywide_resolutions():
    assert scenario.grid_name("citywide", None, 30) == "citywide_30m"
    assert scenario.grid_name("citywide", None, 60) == "citywide_60m"
    assert scenario.grid_name("citywide", None) == "citywide_120m"
    assert scenario.grid_name("focus", "VELACHERY", 30) == "focus_30m_VELACHERY"
