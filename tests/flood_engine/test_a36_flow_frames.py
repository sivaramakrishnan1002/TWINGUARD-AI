"""A36: large flow sidecars are read one frame at a time (bounded memory), identical to the whole-array cache."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, Path(__file__).resolve().parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from services.flood_engine import hires, products, scenario  # noqa: E402
from test_a25 import static_root  # noqa: E402,F401  (fixture re-export)


def test_streamed_frame_equals_cached_arrays(tmp_path):
    rng = np.random.default_rng(36)
    shape = (7, 13, 11)
    u, v, w = (rng.integers(-3000, 3000, shape).astype(np.int16) for _ in range(3))
    u[:, 0, 0] = hires.FLOW_NODATA
    off = rng.integers(-500, 2000, shape[1:]).astype(np.int16)
    path = tmp_path / "flow.npz"
    scenario.savez_fast(path, u=u, v=v, wse=w, wse_offset_cm=off, scale=np.float32(hires.FLOW_SCALE),
                        nodata=np.int16(hires.FLOW_NODATA), wet_threshold_m=np.float32(hires.WET_THRESHOLD_M))
    st = path.stat()
    cu, cv, cw, coff, cs, cn, cwet = products._load_flow(str(path), st.st_mtime_ns, st.st_size)
    for k in range(shape[0]):
        su, sv, sw, soff, ss, sn, swet = products._read_flow_frame(path, k)
        for a, b in ((su, cu[k]), (sv, cv[k]), (sw, cw[k]), (soff, coff)):
            assert a.dtype == b.dtype and a.tobytes() == b.tobytes()
        assert (ss, sn, swet) == (cs, cn, cwet)
    products._load_flow.cache_clear()


def test_flow_readers_identical_when_streaming(static_root, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    doc = scenario.run_scenario(static_root, runs, mode="event", event_key="2015-12-01", duration_hours=6)
    rid = doc["run_id"]
    calls = [(f, k, s) for f in (products.flow_frame, products.velocity_frame, products.wse_frame) for k in (0, 3, 8) for s in (1, 2)]
    products._load_flow.cache_clear()
    cached = [json.dumps(f(runs, rid, k, stride=s), sort_keys=True) for f, k, s in calls]
    assert products._load_flow.cache_info().currsize == 1  # small sidecar: whole-array cache, as before
    products._load_flow.cache_clear()
    monkeypatch.setattr(products, "FLOW_CACHE_MAX_BYTES", 0)  # force the large-sidecar path
    streamed = [json.dumps(f(runs, rid, k, stride=s), sort_keys=True) for f, k, s in calls]
    assert products._load_flow.cache_info().currsize == 0  # nothing decompressed whole
    assert streamed == cached
