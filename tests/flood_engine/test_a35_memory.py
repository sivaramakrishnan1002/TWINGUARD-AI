"""A35: low-memory forecast forcing must be bit-identical to the original full-field float64 path."""
from __future__ import annotations

import hashlib
import json
import warnings

import numpy as np
import pytest

from services.flood_engine import forcing as fm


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
@pytest.mark.parametrize("chunk", [7, 500, 10**6])
def test_grid_fields_bit_identical(case, choice, chunk, monkeypatch):
    models, lat, lon, mask, active = case
    monkeypatch.setattr(fm, "GRID_CHUNK_CELLS", chunk)
    f_old, s_old, ok_old = _old(models, lat, lon, mask, active, 6, choice)
    f_new, s_new, ok_new = fm.grid_fields(models, lat, lon, mask, active, 6, choice)
    assert f_new.dtype == np.float32 and f_new.shape == f_old.shape
    assert f_new.tobytes() == f_old.tobytes()
    assert s_new == s_old  # exact float equality, not approx
    assert ok_new == ok_old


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
