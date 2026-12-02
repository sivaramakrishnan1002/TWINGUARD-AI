"""A38: the GPU solve in a child process gives byte-identical results and keeps torch out of the calling process."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, Path(__file__).resolve().parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from services.flood_engine import forcing as fm, gpu_runtime, hires_torch, scenario  # noqa: E402
from test_a25 import _grid, static_root  # noqa: E402,F401

CUDA, CUDA_INFO = hires_torch.available()
needs_cuda = pytest.mark.skipif(not CUDA, reason=f"CUDA unavailable: {CUDA_INFO}")


def _digest(run_dir: Path, name: str) -> str:
    h = hashlib.sha256()
    with np.load(run_dir / name, allow_pickle=False) as z:
        for k in sorted(z.files):
            h.update(k.encode())
            h.update(np.ascontiguousarray(z[k]).tobytes())
    return h.hexdigest()


def test_switch_default_off(monkeypatch):
    monkeypatch.delenv(gpu_runtime.ENV, raising=False)
    assert gpu_runtime.enabled() is False
    monkeypatch.setenv(gpu_runtime.ENV, "1")
    assert gpu_runtime.enabled() is True


def test_cell_size_cut(monkeypatch):
    monkeypatch.setenv(gpu_runtime.ENV, "1")
    monkeypatch.delenv(gpu_runtime.MAX_CELL_ENV, raising=False)
    assert gpu_runtime.use_child(30) and gpu_runtime.use_child(60) and not gpu_runtime.use_child(90) and not gpu_runtime.use_child(120)
    monkeypatch.setenv(gpu_runtime.MAX_CELL_ENV, "120")
    assert gpu_runtime.use_child(120)
    monkeypatch.setenv(gpu_runtime.ENV, "0")
    assert not gpu_runtime.use_child(30)


def test_rejects_nested_boundary(tmp_path):
    with pytest.raises(ValueError):
        gpu_runtime.run(_grid(), np.array([1.0]), 3600, 3600, 1800, spill_dir=tmp_path, boundary_stage_fn=lambda t: 0.0)


@needs_cuda
@pytest.mark.parametrize("lazy", [False, True])
def test_child_solve_byte_identical(tmp_path, lazy):
    g = _grid()
    if lazy:  # A35 lattice rain crosses the process boundary unchanged
        mask = np.asarray(g.active, bool) | np.asarray(g.boundary, bool)
        cells = np.flatnonzero(mask.ravel())
        rng = np.random.default_rng(38)
        rain = fm.LatticeRain(rng.gamma(0.8, 6.0, (3, 5)).astype(np.float32), rng.integers(0, 5, len(cells)).astype(np.int32), cells, mask.shape)
    else:
        rain = np.array([30.0, 50.0, 5.0])
    inflows = [(5, 5, 3.0)]
    a = hires_torch.run(g, rain, 3600, 3 * 3600, 1800, inflows=inflows, device="cuda:0", spill_dir=tmp_path / "a")
    seen = []
    b = gpu_runtime.run(g, rain, 3600, 3 * 3600, 1800, inflows=inflows, device="cuda:0", spill_dir=tmp_path / "b", progress=seen.append)
    for name in gpu_runtime.ARRAYS:
        x, y = getattr(a, name), getattr(b, name)
        assert (x is None) == (y is None)
        if x is not None:
            assert x.dtype == y.dtype and x.shape == y.shape and np.asarray(x).tobytes() == np.asarray(y).tobytes(), name
    assert a.frame_minutes == b.frame_minutes
    assert a.diagnostics["mass_balance_relative_error"] == b.diagnostics["mass_balance_relative_error"]
    assert b.diagnostics["gpu_subprocess"]["pid"] and seen and seen[-1] == pytest.approx(1.0)


@needs_cuda
def test_scenario_outputs_identical_and_no_torch_in_parent(static_root, tmp_path):
    """Run the same scenario in a fresh interpreter with and without the switch: identical output arrays, and with
    the switch torch is never imported in the calling process."""
    code = (
        "import json,sys\n"
        "from pathlib import Path\n"
        "from services.flood_engine import scenario\n"
        "doc=scenario.run_scenario(Path(sys.argv[1]),Path(sys.argv[2]),mode='event',event_key='2015-12-01',duration_hours=6,device='cuda',use_cache=False)\n"
        "print('@@'+json.dumps({'run_id':doc['run_id'],'torch':'torch' in sys.modules,'device':doc['provenance']['device']}))\n")
    out = {}
    for mode in ("0", "1"):
        env = {**gpu_runtime._env(), gpu_runtime.ENV: mode, gpu_runtime.MAX_CELL_ENV: "120"}  # the toy grid is 120 m
        p = subprocess.run([sys.executable, "-c", code, str(static_root), str(tmp_path / f"runs{mode}")], cwd=str(ROOT), env=env,
                           capture_output=True, text=True, timeout=600)
        line = next((x for x in p.stdout.splitlines() if x.startswith("@@")), None)
        assert line, p.stderr[-2000:]
        out[mode] = json.loads(line[2:])
    assert out["0"]["torch"] is True and out["1"]["torch"] is False
    assert out["1"]["device"]["used"].startswith("cuda") and not out["1"]["device"]["fallback_reason"]
    for name in ("frames.npz", "flow.npz", "peak.npz"):
        assert _digest(tmp_path / "runs0" / out["0"]["run_id"], name) == _digest(tmp_path / "runs1" / out["1"]["run_id"], name), name
    assert not list((tmp_path / "runs1").glob(".spill-*"))  # child files released and removed
