"""A35: one short (6 h) citywide 30 m v2 forecast run on CUDA with the engine code at argv[1] (runs under argv[2]).

Prints output-array digests, forcing sha256, summary, per-phase max private memory and process peaks as RESULT <json>.
Used for A35_E2E_SHORT.json (pre-A35 engine extracted with `git archive d5d8593^ services/flood_engine`)."""
import hashlib, json, sys, time
from pathlib import Path

code_root, runs_root = Path(sys.argv[1]), Path(sys.argv[2])
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(code_root))
sys.path.insert(1, str(ROOT))
import numpy as np
from services.flood_engine import forcing as fm, scenario
assert Path(scenario.__file__).resolve().is_relative_to(code_root.resolve()), scenario.__file__
from pipelines.a25_hires.a35_forcing_memory import mem_mb

SNAP = ROOT / "data/features/v3/runs/_weather/forecast_snapshot.npz"


def fetch(_b):
    with np.load(SNAP, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        m = fm.ModelForcing(meta["model"], meta.get("label", meta["model"]), float(meta.get("nominal_km", 9.0)), meta.get("url", fm.ENDPOINT),
                            meta.get("response_sha256", ""), [str(t) for t in z["times_utc"]], z["point_lat"], z["point_lon"],
                            z["native_lat"], z["native_lon"], z["values_mm"])
    return fm.ForcingSnapshot(fetched_at=meta["fetched_at"], lattice_deg=float(meta.get("lattice_deg", fm.LATTICE_DEG)), models=[m])


import threading
from services.flood_engine import hires_torch
phase = ["setup"]; peaks = {}; stop = threading.Event()
def sample():
    while not stop.is_set():
        m = mem_mb(); p = peaks.setdefault(phase[0], 0.0); peaks[phase[0]] = max(p, m["private_mb"]); time.sleep(0.05)
threading.Thread(target=sample, daemon=True).start()
def wrap(mod, name, label, after):
    orig = getattr(mod, name)
    def w(*a, **k):
        phase[0] = label
        try: return orig(*a, **k)
        finally: phase[0] = after
    setattr(mod, name, w)
wrap(scenario, "build_forcing", "forcing", "pre_solve")
wrap(hires_torch, "warmup", "device_init", "pre_solve")
wrap(hires_torch, "run", "solve", "post_a")
wrap(scenario, "savez_fast", "write", "post_b")
wrap(scenario, "ward_summaries", "wards", "post_c")
t = time.perf_counter()
doc = scenario.run_scenario(ROOT / "data/features/live/a25_static_v1", runs_root, mode="forecast", duration_hours=6, resolution="citywide",
                            citywide_cell_m=30, citywide_grid="citywide_30m_v2", device="cuda", fetch_forecast=fetch, use_cache=False)
wall = time.perf_counter() - t
rd = runs_root / doc["run_id"]
dig = {}
for name in ("frames.npz", "flow.npz", "peak.npz"):
    with np.load(rd / name, allow_pickle=False) as z:
        h = hashlib.sha256()
        for k in sorted(z.files):
            h.update(k.encode()); h.update(np.ascontiguousarray(z[k]).tobytes())
        dig[name] = h.hexdigest()
prov = doc.get("provenance") or {}
print("RESULT " + json.dumps({"wall_s": round(wall, 1), "device": prov.get("device"), "forcing_sha256": prov.get("forcing_sha256"),
                              "summary": doc.get("summary"), "digests": dig, "mem": mem_mb(), "run_id": doc["run_id"], "phases": peaks}, default=str))
