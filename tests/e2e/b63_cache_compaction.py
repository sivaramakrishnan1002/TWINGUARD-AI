"""B63: byte-identical proof and size/latency record for the compressed 30 m serving caches.

    .venv/Scripts/python.exe tests/e2e/b63_cache_compaction.py before   # with the pre-B63 code (uncompressed .npy caches)
    .venv/Scripts/python.exe tests/e2e/b63_cache_compaction.py after    # with the B63 code (per-frame zlib caches)

Each phase copies one v2 30 m run (default: the Dec 2015 v2 replay evt-20261116T122337Z-8844d4fa) and its engine run
from the :8000 store into a fresh isolated store (data/features/v3/runs_b63/<phase>), with no flow cache yet, then
requests every /v3 output of the run in-process twice (cold = first request, warm = second), hashing each body. It
records the on-disk size of the run's serving files and writes docs/trackb/B63_CACHE_EVIDENCE.json; the "after" phase
compares every hash with the "before" phase. CPU only (no GPU job). Not collected by pytest.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC_STORE = ROOT / "data/features/v3/runs"
RUN_ID = "evt-20261116T122337Z-8844d4fa"
OUT = ROOT / "docs/trackb/B63_CACHE_EVIDENCE.json"


def sizes(run_dir: Path) -> dict:
    files = {p.name: p.stat().st_size for p in sorted(run_dir.iterdir()) if p.is_file()}
    return {"total_bytes": sum(files.values()), "files": files}


def main() -> int:
    phase = sys.argv[1] if len(sys.argv) > 1 else "after"
    assert phase in ("before", "after")
    run_id = sys.argv[2] if len(sys.argv) > 2 else RUN_ID
    global OUT
    if len(sys.argv) > 3:  # B75: write the proof for another run to its own evidence file
        OUT = ROOT / sys.argv[3]
    store = ROOT / "data/features/v3/runs_b63" / phase
    if store.exists():
        shutil.rmtree(store)
    store.mkdir(parents=True)
    doc = json.loads((SRC_STORE / run_id / "run.json").read_text(encoding="utf-8"))
    engine_run = doc["_engine_run_id"]
    shutil.copytree(SRC_STORE / run_id, store / run_id,
                    ignore=shutil.ignore_patterns("flow_*.npy", "flow_*.tgzs", "flow_meta.json"))
    (store / "_a25").mkdir()
    shutil.copytree(SRC_STORE / "_a25" / engine_run, store / "_a25" / engine_run)
    if phase == "after":  # the stored run predates B63: convert its depth cache the way existing runs are compacted
        sys.path[:0] = [str(ROOT / "services" / "ai-service"), str(ROOT)]
        from app.v3 import frames as frames_mod
        t = time.perf_counter()
        frames_mod.compact(store / run_id)
        compact_s = round(time.perf_counter() - t, 2)
    else:
        compact_s = None

    os.environ.update({"TWINGUARD_V3_RUNS": str(store), "TWINGUARD_V3_LIVE": "0", "TWINGUARD_V3_INLINE_WORKER": "1"})
    sys.path[:0] = [str(ROOT / "services" / "ai-service"), str(ROOT)]
    from run_local import DEFAULTS
    for key, value in DEFAULTS.items():
        os.environ.setdefault(key, str(value))
    from fastapi.testclient import TestClient

    from app import main as app_main

    client = TestClient(app_main.app)
    run = client.get(f"/v3/simulations/{run_id}").json()
    last, mid = len(run["frames"]) - 1, len(run["frames"]) // 2
    base = f"/v3/simulations/{run_id}"
    tiles = client.get(base + "/tiles", params={"frame_index": mid}).json()
    paths: list[tuple[str, dict]] = [
        (base, {}), (base + "/tiles", {}), (base + "/tiles", {"frame_index": mid}),
        (base + "/depth", {"frame_index": mid}), (base + "/depth", {}), (base + "/depth", {"frame_index": last, "layer": "velocity_mps"}),
        (base + "/depth.bin", {}), (base + "/depth.bin", {"frame_index": 0}), (base + "/depth.bin", {"frame_index": mid}),
        (base + "/depth.bin", {"frame_index": last, "stride": 4}),
        (base + "/depth.bin", {"frame_index": mid, "bbox": "80.2,13.0,80.27,13.07"}),
        (base + "/flow", {"frame_index": mid}), (base + "/flow.bin", {"frame_index": mid}),
        (base + "/flow.bin", {"frame_index": last, "stride": 2, "bbox": "80.2,13.0,80.27,13.07"}),
        (base + "/wards", {}), (base + "/wards", {"frame_index": mid}), (base + "/roads", {"frame_index": mid}),
        (base + "/buildings", {"frame_index": mid}), (base + "/shelters", {}), (base + "/incidents", {}),
        (base + "/emergency-plan", {}),
    ]
    for level in tiles["levels"]:
        for ty, tx in level["wet_tiles"][:3]:
            paths.append((f"{base}/depth-tiles/{level['level']}/{ty}/{tx}", {"frame_index": mid}))
            paths.append((f"{base}/depth-tiles/{level['level']}/{ty}/{tx}", {}))
            paths.append((f"{base}/flow-tiles/{level['level']}/{ty}/{tx}", {"frame_index": mid}))
    rows = []
    for path, params in paths:
        timings, digests, status = [], [], None
        for _ in range(2):
            t = time.perf_counter()
            r = client.get(path, params=params)
            timings.append(round(time.perf_counter() - t, 4))
            digests.append(hashlib.sha256(r.content).hexdigest())
            status = r.status_code
        assert digests[0] == digests[1], path
        rows.append({"path": path.replace(base, "{run}"), "params": params, "status": status, "sha256": digests[0],
                     "cold_s": timings[0], "warm_s": timings[1]})
    record = {"run_id": run_id, "engine_run_id": engine_run, "frames": len(run["frames"]), "grid": run["grid"],
              "compact_s": compact_s, "sizes": sizes(store / run_id), "requests": rows,
              "cold_total_s": round(sum(r["cold_s"] for r in rows), 2), "warm_total_s": round(sum(r["warm_s"] for r in rows), 2)}
    evidence = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"task": "B63"}
    evidence[phase] = record
    if "before" in evidence and "after" in evidence:
        b = {(r["path"], json.dumps(r["params"], sort_keys=True)): r for r in evidence["before"]["requests"]}
        a = {(r["path"], json.dumps(r["params"], sort_keys=True)): r for r in evidence["after"]["requests"]}
        mismatched = [k[0] + " " + k[1] for k in b if k not in a or a[k]["sha256"] != b[k]["sha256"] or a[k]["status"] != b[k]["status"]]
        evidence["comparison"] = {
            "requests_compared": len(b), "byte_identical": not mismatched, "mismatched": mismatched,
            "size_before_bytes": evidence["before"]["sizes"]["total_bytes"], "size_after_bytes": evidence["after"]["sizes"]["total_bytes"],
            "cold_total_before_s": evidence["before"]["cold_total_s"], "cold_total_after_s": evidence["after"]["cold_total_s"],
            "warm_total_before_s": evidence["before"]["warm_total_s"], "warm_total_after_s": evidence["after"]["warm_total_s"],
        }
    OUT.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps({"phase": phase, "requests": len(rows), "size_MB": round(record["sizes"]["total_bytes"] / 1e6, 1),
                      "cold_total_s": record["cold_total_s"], "warm_total_s": record["warm_total_s"],
                      "comparison": evidence.get("comparison")}, indent=1))
    shutil.rmtree(store, ignore_errors=True)
    return 0 if evidence.get("comparison", {}).get("byte_identical", True) else 3


if __name__ == "__main__":
    raise SystemExit(main())
