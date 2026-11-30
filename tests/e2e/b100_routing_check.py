"""B100: routing latency and identity on the local store (in-process).

    .venv/Scripts/python.exe tests/e2e/b100_routing_check.py [out.json]

1. Identity: for the live 30 m headline and the 2015 replay, every profile and policy, the policy matrix (data,
   indices, indptr, keys, arcs) equals the pre-B100 construction (lexsort per policy), and routes for 20 fixed CMA
   OD pairs are identical.
2. Latency: POST /v3/routes for new (run, frame, profile) combinations and repeats, the Routing tab's pattern.
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "services" / "ai-service"), str(ROOT), str(Path(__file__).resolve().parent)]
import run_local  # noqa: E402

for key, value in {**run_local.DEFAULTS, **run_local.THREAD_DEFAULTS}.items():
    os.environ.setdefault(key, str(value))
os.environ["TWINGUARD_V3_LIVE"] = "0"
os.environ["TWINGUARD_V3_INLINE_WORKER"] = "1"


def reference_matrix(r, policy):
    """The pre-B100 construction (5896f21), kept here only to prove identity."""
    from scipy.sparse import csr_matrix
    w = r.weights(policy)
    ok = np.isfinite(w)
    f, t, ww, arcs = r.frm[ok], r.to[ok], w[ok], np.flatnonzero(ok)
    order = np.lexsort((ww, t, f))
    f, t, ww, arcs = f[order], t[order], ww[order], arcs[order]
    first = np.ones(len(f), bool)
    first[1:] = (f[1:] != f[:-1]) | (t[1:] != t[:-1])
    f, t, ww, arcs = f[first], t[first], np.maximum(ww[first], 1e-6), arcs[first]
    return csr_matrix((ww, (f, t)), shape=(r.n, r.n)), f.astype(np.int64) * r.n + t, arcs


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs/trackb/B100_ROUTING_EVIDENCE.json"
    from fastapi.testclient import TestClient
    from scipy.sparse.csgraph import dijkstra
    from app import main as app_main
    from app.v3 import analysis, router
    from b81_router_memory import mem
    c = TestClient(app_main.app)
    runs = c.get("/v3/simulations", params={"limit": 50}).json()["runs"]
    live = next(r["run_id"] for r in runs if r.get("mode") == "live" and r["frames_available"] and r["grid"]["cell_size_m"] == 30)
    canon = "evt-20261116T122337Z-8844d4fa"
    net = np.load(ROOT / "data/features/v3/roads_citywide_v1/network.npz")
    rng = np.random.default_rng(100)
    pick = rng.choice(len(net["mid_lon"]), size=40, replace=False)
    pairs = [((float(net["mid_lon"][a]), float(net["mid_lat"][a])), (float(net["mid_lon"][b]), float(net["mid_lat"][b])))
             for a, b in zip(pick[:20], pick[20:])]
    ev = {"task": "B100", "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "identity": [], "latency": []}
    product = router._product()
    for rid in (live, canon):
        doc = router.MANAGER.get(rid)
        grid = router._grid_doc(doc)
        for frame in (0, 48):
            depth = router._depth(doc, frame)
            for profile in ("car", "emergency_vehicle", "walk"):
                r = analysis.Router(product, depth, 0.3, profile, grid.seg_cell(product))
                for policy in ("avoid_blocked", "avoid_blocked_and_unknown", "shortest_dry", "dry_baseline"):
                    m_new, k_new, a_new = r._matrix(policy)
                    m_old, k_old, a_old = reference_matrix(r, policy)
                    same = (np.array_equal(m_new.indptr, m_old.indptr) and np.array_equal(m_new.indices, m_old.indices)
                            and np.array_equal(m_new.data, m_old.data) and np.array_equal(k_new, k_old) and np.array_equal(a_new, a_old))
                    routes_same = True
                    for o, d in pairs[:5] if policy == "dry_baseline" else pairs:
                        s, _ = r.snap(*o)
                        t, _ = r.snap(*d)
                        d1 = dijkstra(m_new, indices=s, return_predecessors=True)
                        d2 = dijkstra(m_old, indices=s, return_predecessors=True)
                        routes_same &= bool(np.array_equal(d1[1], d2[1]) and np.array_equal(d1[0], d2[0]))
                    ev["identity"].append({"run_id": rid, "frame": frame, "profile": profile, "policy": policy,
                                           "matrix_identical": bool(same), "routes_identical": routes_same})
                del r
    router.ROUTERS.data.clear()
    router.ROUTERS.sizes.clear()
    ev["memory_start"] = mem()
    for rid in (live, canon):
        for profile in ("emergency_vehicle", "car", "walk"):
            for frame in (0, 24, 48, 0):
                body = {"run_id": rid, "frame_index": frame, "origin": {"lon": 80.2565, "lat": 13.0012},
                        "destination": {"lon": 80.2101, "lat": 13.085}, "policy": "avoid_blocked", "profile": profile}
                t0 = time.perf_counter()
                resp = c.post("/v3/routes", json=body)
                ev["latency"].append({"run_id": rid, "profile": profile, "frame": frame, "status": resp.status_code,
                                      "route_status": resp.json().get("status"), "seconds": round(time.perf_counter() - t0, 3)})
    new = [x["seconds"] for i, x in enumerate(ev["latency"]) if i % 4 != 3]
    rep = [x["seconds"] for i, x in enumerate(ev["latency"]) if i % 4 == 3]
    new.sort()
    ev["summary"] = {"identity_all": all(x["matrix_identical"] and x["routes_identical"] for x in ev["identity"]),
                     "new_p50_s": round(statistics.median(new), 2), "new_p95_s": round(new[int(0.95 * (len(new) - 1))], 2),
                     "new_max_s": max(new), "repeat_max_s": max(rep), "memory_end": mem(), "routers": router.ROUTERS.stats()}
    out.write_text(json.dumps(ev, indent=1), encoding="utf-8")
    print(json.dumps(ev["summary"], indent=1))
    return 0 if ev["summary"]["identity_all"] else 1


if __name__ == "__main__":
    sys.exit(main())
