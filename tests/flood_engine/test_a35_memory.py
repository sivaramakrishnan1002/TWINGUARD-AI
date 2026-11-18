"""A35: low-memory forecast forcing must be bit-identical to the original full-field float64 path."""
from __future__ import annotations

import hashlib
import json
import warnings

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, Path(__file__).resolve().parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from services.flood_engine import forcing as fm, hires, hires_torch  # noqa: E402
from test_a25 import _grid  # noqa: E402

CUDA, _ = hires_torch.available()


def _model(rng, name, n_pts, hours, nan_pts=()):
    lat = rng.uniform(12.8, 13.3, n_pts)
    lon = rng.uniform(80.0, 80.35, n_pts)
    vals = rng.gamma(0.6, 3.0, (n_pts, hours)) * (rng.random((n_pts, hours)) < 0.4)
    vals = np.round(vals, 1)
    for p in nan_pts:
        vals[p, rng.integers(0, hours)] = np.nan
    return fm.ModelForcing(model=name, label=name, nominal_km=9.0, url="", response_sha256=name, times_utc=[str(i) for i in range(hours)],
                           point_lat=lat, point_lon=lon, native_lat=lat, native_lon=lon, values_mm=vals)


def _old(models, lat, lon, mask, active, start, choice):
    """The pre-A35 scenario.build_forcing forecast path, verbatim in its numerics."""
    fields, stats = [], []
    for m in models:
        fld = fm.map_to_grid(m, lat, lon, mask)[start:]
        cover = float(np.isfinite(fld[:, active]).all(axis=0).mean())
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            stats.append((cover, float(np.nanmean(np.nansum(fld, axis=0)[active]))))
        fields.append(fld)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        field = np.nanmean(np.stack(fields), axis=0) if choice == "ensemble_mean" else fields[choice]
    ok = bool(np.isfinite(field[:, active]).all())
    field = np.where(np.isfinite(field), field, 0.0).astype(np.float32)
    return field, stats, ok


@pytest.fixture()
def case():
    rng = np.random.default_rng(35)
    ny, nx = 61, 47
    lat = np.linspace(13.3, 12.8, ny)[:, None].repeat(nx, 1)
    lon = np.linspace(80.0, 80.35, nx)[None, :].repeat(ny, 0)
    active = rng.random((ny, nx)) < 0.7
    boundary = ~active & (rng.random((ny, nx)) < 0.5)
    mask = active | boundary
    models = [_model(rng, "a", 40, 30), _model(rng, "b", 25, 30, nan_pts=range(0, 25, 3)), _model(rng, "c", 60, 30)]
    return models, lat, lon, mask, active


@pytest.mark.parametrize("choice", [0, 1, 2, "ensemble_mean"])
def test_grid_fields_bit_identical(case, choice):
    models, lat, lon, mask, active = case
    f_old, s_old, ok_old = _old(models, lat, lon, mask, active, 6, choice)
    f_new, s_new, ok_new = fm.grid_fields(models, lat, lon, mask, active, 6, choice)
    assert isinstance(f_new, fm.LatticeRain) and f_new.dtype == np.float32 and f_new.shape == f_old.shape
    assert len(f_new) == len(f_old) and f_new.ndim == 3
    dense = np.asarray(f_new)
    assert dense.dtype == np.float32 and dense.tobytes() == f_old.tobytes()
    for k in (0, 5, len(f_old) - 1, -1):
        assert f_new[k].tobytes() == f_old[k].tobytes()
    assert np.asarray(f_new[3:11]).tobytes() == f_old[3:11].tobytes()
    assert f_new[:9].sum(axis=0).tobytes() == f_old[:9].sum(axis=0).tobytes()  # scenario summary reduction
    for scale in (0.5, 1.37, 2.0):  # what-if rainfall scaling
        assert np.asarray(f_new * scale).tobytes() == (f_old * scale).tobytes()
    h = hashlib.sha256()
    for fr in f_new.iter_frames():
        h.update(memoryview(fr).cast("B"))
    assert h.hexdigest() == hashlib.sha256(f_old.tobytes()).hexdigest()
    assert f_new.nbytes < f_old.nbytes / 2
    assert s_new == s_old  # exact float equality, not approx
    assert ok_new == ok_old


def _lattice_for(grid, hours, seed=7):
    rng = np.random.default_rng(seed)
    mask = np.asarray(grid.active, bool) | np.asarray(grid.boundary, bool)
    cells = np.flatnonzero(mask.ravel())
    n_pts = 9
    table = (rng.gamma(0.8, 6.0, (hours, n_pts)) * (rng.random((hours, n_pts)) < 0.7)).astype(np.float32)
    inv = rng.integers(0, n_pts, len(cells)).astype(np.int32)
    return fm.LatticeRain(table, inv, cells, mask.shape)


def test_cpu_solver_lazy_rain_identical():
    g = _grid()
    lazy = _lattice_for(g, 3)
    dense = hires.run(g, np.asarray(lazy), 3600, 3 * 3600, 1800)
    lz = hires.run(g, lazy, 3600, 3 * 3600, 1800)
    np.testing.assert_array_equal(dense.frames_cm, lz.frames_cm)
    np.testing.assert_array_equal(dense.flow_wse, lz.flow_wse)
    np.testing.assert_array_equal(dense.peak_m, lz.peak_m)
    assert dense.diagnostics["mass_balance_relative_error"] == lz.diagnostics["mass_balance_relative_error"]


@pytest.mark.skipif(not CUDA, reason="CUDA unavailable")
def test_gpu_solver_lazy_rain_identical():
    g = _grid()
    lazy = _lattice_for(g, 3)
    dense = hires_torch.run(g, np.asarray(lazy), 3600, 3 * 3600, 1800)
    lz = hires_torch.run(g, lazy, 3600, 3 * 3600, 1800)
    np.testing.assert_array_equal(dense.frames_cm, lz.frames_cm)
    np.testing.assert_array_equal(dense.peak_m, lz.peak_m)


def test_missing_values_flagged(case):
    models, lat, lon, mask, active = case
    _, _, ok = fm.grid_fields(models, lat, lon, mask, active, 0, 1)  # model b has NaNs
    assert ok is False


def test_forcing_hash_unchanged():
    rain = np.random.default_rng(1).random((5, 9, 7)).astype(np.float32)
    extra = json.dumps({"stage": 0.0, "rel": {"POONDI": 1.5}}, sort_keys=True).encode()
    old = hashlib.sha256(np.ascontiguousarray(rain, np.float32).tobytes() + extra).hexdigest()
    h = hashlib.sha256(memoryview(np.ascontiguousarray(rain, np.float32)).cast("B"))
    h.update(extra)
    assert h.hexdigest() == old
    r1 = np.arange(5, dtype=np.float64)  # event/custom: 1-D float64 series
    old1 = hashlib.sha256(np.ascontiguousarray(r1, np.float32).tobytes() + extra).hexdigest()
    h1 = hashlib.sha256(memoryview(np.ascontiguousarray(r1, np.float32)).cast("B"))
    h1.update(extra)
    assert h1.hexdigest() == old1
