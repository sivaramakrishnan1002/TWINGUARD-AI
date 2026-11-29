"""B81 evidence on the local run store: roads.bin for every run kind, agreement with JSON /roads, routing latency.

    .venv/Scripts/python.exe tests/e2e/b81_roads_check.py [out.json] [--base http://127.0.0.1:8000]

Without --base it runs the API in-process (TestClient, inline worker, live scheduler off; nothing is submitted).
With --base it calls a running service (use after the coordinator restarts :8000).
"""
from __future__ import annotations

import gzip
import json
import os
import statistics
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "services" / "ai-service"), str(ROOT)]
import run_local  # noqa: E402

for key, value in {**run_local.DEFAULTS, **run_local.THREAD_DEFAULTS}.items():
    os.environ.setdefault(key, str(value))
os.environ["TWINGUARD_V3_LIVE"] = "0"
os.environ["TWINGUARD_V3_INLINE_WORKER"] = "1"  # never start the GPU worker from this script

VELACHERY = "80.196,12.958,80.245,13.005"


class Remote:
    def __init__(self, base: str):
        import urllib.request
        self.base, self.req = base.rstrip("/"), urllib.request

    def _do(self, method, path, params=None, body=None, headers=None):
        import urllib.parse
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        h = {"Content-Type": "application/json", **(headers or {})}
        try:
            r = self.req.urlopen(self.req.Request(url, data=data, headers=h, method=method), timeout=300)
            return r.status, dict(r.headers), r.read()
        except self.req.HTTPError as e:  # noqa: PERF203
            return e.code, dict(e.headers), e.read()

    def get(self, path, params=None, headers=None):
        return self._do("GET", path, params, None, headers)

    def post(self, path, body):
        return self._do("POST", path, None, body)


class Local:
    def __init__(self):
        from fastapi.testclient import TestClient
        from app import main
        self.c = TestClient(main.app)

    def get(self, path, params=None, headers=None):
        r = self.c.get(path, params=params, headers=headers or {"Accept-Encoding": "identity"})
        return r.status_code, dict(r.headers), r.content

    def post(self, path, body):
        r = self.c.post(path, json=body)
        return r.status_code, dict(r.headers), r.content


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    base = next((sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == "--base"), None)
    out = Path(args[0]) if args else ROOT / "docs/trackb/B81_ROADS_EVIDENCE.json"
    api = Remote(base) if base else Local()
    from app.v3 import roads_city
    ev = {"task": "B81", "mode": base or "in-process", "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    status, _, body = api.get("/v3/static/road-network")
    info = json.loads(body)
    ev["road_network"] = {"status": status, **info}
    n = info["edge_count"]

    # tiles: one populated tile per zoom from the index, one empty in-range tile, one out of range
    index = json.loads((roads_city.root() / "tiles" / "index.json").read_text())
    tiles = []
    for z in sorted(index["zooms"], key=int):
        x, y, nbytes, feats = index["zooms"][z]["tiles"][0][:4]
        s, h, b = api.get(f"/v3/static/road-tiles/{z}/{x}/{y}.pbf")
        tiles.append({"z": int(z), "x": x, "y": y, "status": s, "bytes": len(b), "index_bytes": nbytes,
                      "content_type": h.get("content-type") or h.get("Content-Type")})
    s204 = api.get("/v3/static/road-tiles/10/0/0.pbf")[0]
    s404 = api.get("/v3/static/road-tiles/9/0/0.pbf")[0]
    ev["tiles"] = {"sample": tiles, "empty_in_range_status": s204, "out_of_range_status": s404}

    # runs: catalogue (canonical, live headline + members, recent user runs) plus one cleared live run
    s, _, b = api.get("/v3/simulations", {"view": "catalogue"})
    cat = json.loads(b)["runs"]
    s, _, b = api.get("/v3/simulations", {"limit": 50})
    listed = json.loads(b)["runs"]
    cleared = next((r for r in listed if not r["frames_available"] and r["state"] == "completed"), None)
    whatif = next((r for r in listed if r.get("mode") == "what_if" and r["frames_available"]), None)
    have = {r["run_id"] for r in cat}
    live = [r for r in listed if r.get("mode") == "live" and r["frames_available"]]
    head30 = next((r for r in live if (r.get("grid") or {}).get("cell_size_m") == 30), None)
    member60 = next((r for r in live if (r.get("grid") or {}).get("cell_size_m") == 60), None)
    extra = [dict(r, catalogue_role=role) for r, role in ((head30, "live_30m_headline"), (member60, "live_60m"), (whatif, "what_if"))
             if r and r["run_id"] not in have]
    runs = cat + extra
    rows = []
    net = np.load(roads_city.root() / "network.npz", allow_pickle=False)
    src_to_edge = {int(s_): i for i, s_ in enumerate(net["source_index"])}
    for r in runs:
        rid = r["run_id"]
        t0 = time.perf_counter()
        s, h, raw = api.get(f"/v3/simulations/{rid}/roads.bin", headers={"Accept-Encoding": "identity"})
        t_raw = time.perf_counter() - t0
        row = {"run_id": rid, "role": r.get("catalogue_role"), "mode": r.get("mode"), "grid": (r.get("grid") or {}).get("grid_name"),
               "status": s, "seconds": round(t_raw, 2)}
        if s == 200:
            header, state, depth = roads_city.unpack(raw)
            row.update(bytes=len(raw), gzip_bytes=len(gzip.compress(raw, 5)), counts=header["counts"],
                       edge_order_ok=header["edge_count"] == n and header["network_version"] == info["network_version"])
            # agreement with JSON /roads (peak) on the Velachery bbox
            s2, _, b2 = api.get(f"/v3/simulations/{rid}/roads", {"bbox": VELACHERY})
            feats = json.loads(b2)["features"] if s2 == 200 else []
            names = roads_city.STATES
            agree = diff = skipped = 0
            for f in feats:
                e = src_to_edge.get(int(f["properties"]["edge_id"][2:]))
                if e is None:
                    skipped += 1  # not a drivable CMA edge (e.g. footway)
                    continue
                got = names[state[e]]
                want = f["properties"]["state"]
                if got == want or (got == "NOT_IN_RUN_DOMAIN" and want == "UNKNOWN"):
                    agree += 1
                else:
                    diff += 1
            row["vs_json_roads_velachery"] = {"features": len(feats), "agree": agree, "differ": diff, "not_in_network": skipped}
        rows.append(row)
    if cleared:
        s, _, _ = api.get(f"/v3/simulations/{cleared['run_id']}/roads.bin")
        ev["cleared_run"] = {"run_id": cleared["run_id"], "status": s}
    ev["runs"] = rows

    # routing: 20 random OD pairs between CMA edge midpoints, on the live 30 m v2 headline and each canonical run
    rng = np.random.default_rng(81)
    pick = rng.choice(n, size=40, replace=False)
    pairs = [((float(net["mid_lon"][a]), float(net["mid_lat"][a])), (float(net["mid_lon"][b]), float(net["mid_lat"][b])))
             for a, b in zip(pick[:20], pick[20:])]
    routing = []
    targets = [r for r in runs if r.get("catalogue_role") in ("canonical_event", "live_latest", "live_30m_headline")]
    for r, frame in [(r, f) for r in targets for f in (None, 0)]:
        times, statuses, km = [], {}, []
        first = None
        for k, (o, d) in enumerate(pairs):
            body = {"run_id": r["run_id"], "origin": {"lon": o[0], "lat": o[1]}, "destination": {"lon": d[0], "lat": d[1]},
                    "profile": "car", "policy": "avoid_blocked", **({} if frame is None else {"frame_index": frame})}
            t0 = time.perf_counter()
            s, _, b = api.post("/v3/routes", body)
            dt = time.perf_counter() - t0
            res = json.loads(b)
            statuses[res.get("status", str(s))] = statuses.get(res.get("status", str(s)), 0) + 1
            if k == 0:
                first = round(dt, 2)  # includes building the run's router (cached afterwards)
            else:
                times.append(dt)
            if res.get("routes") and res["routes"][0].get("distance_m"):
                km.append(res["routes"][0]["distance_m"] / 1000)
        times.sort()
        routing.append({"run_id": r["run_id"], "role": r.get("catalogue_role"), "frame_index": frame, "pairs": len(pairs), "first_request_s": first,
                        "p50_s": round(statistics.median(times), 3), "p95_s": round(times[int(0.95 * (len(times) - 1))], 3),
                        "statuses": statuses, "route_km_median": round(statistics.median(km), 1) if km else None})
    ev["routing"] = routing
    out.write_text(json.dumps(ev, indent=1), encoding="utf-8")
    print(json.dumps({"road_network": status, "tiles": ev["tiles"]["empty_in_range_status"], "runs": rows,
                      "cleared": ev.get("cleared_run"), "routing": routing}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
