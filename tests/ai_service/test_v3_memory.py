"""B71: memory regression guards for the AI service (cache bounds, compact dtypes, BLAS thread buffers)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
SERVICE = ROOT / "services" / "ai-service"
sys.path.insert(0, str(SERVICE))
sys.path.insert(0, str(ROOT))

from app.v3 import frames, router, static  # noqa: E402


def test_launcher_and_image_limit_openblas_threads():
    import run_local
    assert run_local.THREAD_DEFAULTS == {"OPENBLAS_NUM_THREADS": "1"}
    assert "OPENBLAS_NUM_THREADS=1" in (SERVICE / "Dockerfile").read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform != "win32", reason="process commit measured with the Windows API")
def test_numpy_scipy_import_commit_stays_small():
    """With one OpenBLAS thread, importing numpy and scipy commits tens of MB, not ~1 GB (16-thread laptop)."""
    probe = (
        "import ctypes, json\n"
        "from ctypes import wintypes\n"
        "class P(ctypes.Structure):\n"
        "    _fields_ = [('cb', wintypes.DWORD), ('f', wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in 'abcdefghi']\n"
        "k = ctypes.WinDLL('kernel32'); s = ctypes.WinDLL('psapi'); k.GetCurrentProcess.restype = wintypes.HANDLE\n"
        "s.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(P), wintypes.DWORD]\n"
        "import numpy, scipy.sparse.csgraph\n"
        "m = P(); m.cb = ctypes.sizeof(P); s.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(m), m.cb)\n"
        "print(json.dumps({'private_mb': m.i >> 20}))\n")
    env = {**os.environ, "OPENBLAS_NUM_THREADS": "1"}
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=env, timeout=120)
    private = json.loads(out.stdout.strip().splitlines()[-1])["private_mb"]
    assert private < 200, f"numpy+scipy import committed {private} MB with one OpenBLAS thread"


def test_lru_is_bounded_by_bytes_and_keeps_the_newest():
    cache = router._Lru(10, max_bytes=50 * 2**20)
    for i in range(6):
        cache.get(("k", i), lambda: np.zeros(20 * 2**20, np.uint8))  # 20 MB each
    assert len(cache.data) == 2 and list(cache.data) == [("k", 4), ("k", 5)]
    assert sum(cache.sizes.values()) <= 50 * 2**20
    huge = cache.get(("huge",), lambda: np.zeros(80 * 2**20, np.uint8))  # larger than the budget: still served, kept alone
    assert huge.nbytes == 80 * 2**20 and list(cache.data) == [("huge",)]


def test_nbytes_counts_object_arrays_not_shared_references():
    class Holder:
        def __init__(self):
            self.a = np.zeros(1000, np.float64)
            self.shared = {"big": np.zeros(10**6, np.float64)}  # e.g. the Product: not owned, not counted
    assert router._nbytes(Holder()) == 8000
    assert router._nbytes(([{"x": 1}] * 10, np.zeros(10, np.int32))) >= 40


def test_partial_peaks_are_compact_bounded_and_unchanged(tmp_path):
    rng = np.random.default_rng(7)
    cm = rng.integers(0, 300, size=(12, 20, 30)).astype(np.uint16)
    cm[:, 0, :] = frames.NODATA_CM
    frames.write(tmp_path, cm)
    stack = frames.DepthStack(tmp_path)
    for k in range(8):
        peak, arg = stack.peak(k)
        sub = np.where(cm[: k + 1] == frames.NODATA_CM, 0, cm[: k + 1]).astype(np.int64)
        expect_arg = sub.argmax(axis=0)
        expect_peak = np.where(cm[0] == frames.NODATA_CM, np.nan, sub.max(axis=0) / 100.0)
        np.testing.assert_array_equal(arg[cm[0] != frames.NODATA_CM], expect_arg[cm[0] != frames.NODATA_CM])
        np.testing.assert_allclose(peak, expect_peak.astype(np.float32), equal_nan=True)
        assert arg.dtype == np.int64  # callers still get int64
    assert len(stack._partial) <= frames.PARTIAL_CACHE
    assert all(a.dtype == np.uint16 for _, a in stack._partial.values())


def test_grid_cache_keeps_at_most_max_grids(monkeypatch):
    static.clear_cache()
    made = []

    class FakeGrid:
        def __init__(self, d):
            made.append(d)
    monkeypatch.setattr(static, "Grid", FakeGrid)
    for i in range(5):
        static._cached(("grid", f"g{i}", 0.0), lambda i=i: FakeGrid(f"g{i}"))
    static._cached(("grid", "g2", 0.0), lambda: FakeGrid("again"))  # still cached: reused and marked recent
    grids = [k for k in static._CACHE if k[0] == "grid"]
    assert len(grids) == static.MAX_GRIDS and grids[-1] == ("grid", "g2", 0.0) and "again" not in made
    static.clear_cache()


def test_streamed_zstack_and_npz_reader_are_byte_identical(tmp_path):
    """B71 follow-up: flow caches are built by streaming frames out of the engine's deflated flow.npz; the files must
    equal the whole-array build byte for byte."""
    rng = np.random.default_rng(3)
    u = rng.integers(-32768, 32767, size=(11, 17, 13)).astype(np.int16)
    np.savez_compressed(tmp_path / "flow.npz", u=u, small=np.int16(5))
    n, shape, dtype, stream = frames.npz_member_frames(tmp_path / "flow.npz", "u")
    assert (n, shape, dtype) == (11, (17, 13), np.dtype(np.int16))
    frames.write_zstack_stream(tmp_path / "s.tgzs", stream, n, shape, np.int16)
    frames.write_zstack(tmp_path / "w.tgzs", u, np.int16)
    assert (tmp_path / "s.tgzs").read_bytes() == (tmp_path / "w.tgzs").read_bytes()
    with pytest.raises(ValueError):
        frames.npz_member_frames(tmp_path / "flow.npz", "small")  # not a [F, ...] array


def test_flow_planes_streamed_build_matches_whole_array_conversion(tmp_path):
    from app.v3 import binary
    rng = np.random.default_rng(4)
    nodata = -32768
    u = rng.integers(-500, 500, size=(6, 9, 8)).astype(np.int16)
    v = rng.integers(-500, 500, size=(6, 9, 8)).astype(np.int16)
    wse = rng.integers(-300, 300, size=(6, 9, 8)).astype(np.int16)
    offset = rng.integers(-32000, 32000, size=(9, 8)).astype(np.int16)  # forces clipping
    for arr in (u, v, wse):
        arr[:, 0, :] = nodata
    np.savez_compressed(tmp_path / "flow.npz", u=u, v=v, wse=wse, wse_offset_cm=offset, scale=np.float32(0.01),
                        nodata=np.int16(nodata), wet_threshold_m=np.float32(0.01))
    run = tmp_path / "run"
    run.mkdir()
    planes = binary.FlowPlanes(run, tmp_path / "flow.npz")
    expect_wse = np.clip(wse.astype(np.int32) + offset.astype(np.int32)[None], -32767, 32767)
    expect_wse[wse == nodata] = binary.FLOW_NODATA
    for key, expect in (("u", u), ("v", v), ("wse", expect_wse.astype(np.int16))):
        stack = planes.planes[key]
        assert all(np.array_equal(stack[i], expect[i]) for i in range(len(stack))), key
