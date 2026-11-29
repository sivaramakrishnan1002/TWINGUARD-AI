"""Citywide road network (B81, R1): A37 ``cma_drive_v1`` network info, MVT tiles and per-edge states (TGR1).

The UI used to colour roads only around a focus bbox: JSON ``/roads`` builds GeoJSON capped at 20,000 features. Now:

- ``GET /v3/static/road-network``: RoadNetworkInfo (network version, edge count, classes, tile template).
- ``GET /v3/static/road-tiles/{z}/{x}/{y}.pbf``: A37's MVT tiles, served as stored (204 inside the zoom range when a
  tile has no roads). Feature id = ``edge_index``.
- ``GET /v3/simulations/{run_id}/roads.bin``: the state of every edge at one frame (or the peak), in network order.

States use the service's own A21/A08 rule, ``analysis.segment_states``: ordinary roads blocked at the threshold,
tunnels at half, bridges and flyovers UNKNOWN. JSON ``/roads`` and routing use the same rule, so map colours, the
road list and routes agree. Each edge maps to its source segment (``source_index``) and reads the depth at its
midpoint cell on the run's own grid (``edge_cells/<grid>.npz``; A37 checked that this equals the engine's
``road_cell``). Edges outside the run's active domain are NOT_IN_RUN_DOMAIN.

Data: ``TWINGUARD_V3_ROADS_CITY`` (default ``/app/data/features/v3/roads_citywide_v1``), built by
``python -m pipelines.a37_roads.build``. Memory: one network (about 6 MB of index arrays; no geometry) plus up to
4 edge-cell arrays (about 2 MB each); no per-request GeoJSON.
"""
from __future__ import annotations

import json
import re
import struct
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np

from . import analysis, config

MAGIC = b"TGR1"
VERSION = 1
STATE_NOT_IN_DOMAIN = 3
STATES = ["ASSESSED_PASSABLE", "ASSESSED_BLOCKED", "UNKNOWN", "NOT_IN_RUN_DOMAIN"]
DEPTH_NULL = 65535
MAX_EDGE_CELL_GRIDS = 4
_TILE = re.compile(r"^\d+$")


class Unavailable(RuntimeError):
    """The citywide network (or its mapping onto a run's grid) is not installed."""


def root() -> Path:
    return config.env_path("TWINGUARD_V3_ROADS_CITY", "/app/data/features/v3/roads_citywide_v1")


class _Network:
    def __init__(self, directory: Path):
        self.directory = directory
        manifest = directory / "manifest.json"
        path = directory / "network.npz"
        if not manifest.exists() or not path.exists():
            raise Unavailable(f"citywide road network is not installed ({directory.name})")
        self.manifest = json.loads(manifest.read_text(encoding="utf-8"))
        with np.load(path, allow_pickle=False) as z:
            self.source_index = np.asarray(z["source_index"], np.int64)
            self.version = str(z["network_version"])
        self.edge_count = int(len(self.source_index))
        if self.version != self.manifest.get("network_version") or self.edge_count != int(self.manifest.get("edge_count", -1)):
            raise Unavailable("road network manifest does not match network.npz")
        self.stamp = (path.stat().st_mtime_ns, manifest.stat().st_mtime_ns)
        self._cells: OrderedDict[str, np.ndarray] = OrderedDict()
        self._columns: dict[str, np.ndarray] = {}
        self._lock = threading.Lock()

    def column(self, name: str) -> np.ndarray:
        """A network.npz column (length_m, road_class_index, ward_id, osmid), loaded once on first use (B91)."""
        with self._lock:
            if name not in self._columns:
                with np.load(self.directory / "network.npz", allow_pickle=False) as z:
                    self._columns[name] = np.asarray(z[name])
            return self._columns[name]

    def edge_cell(self, grid_name: str, shape: tuple[int, int]) -> np.ndarray:
        with self._lock:
            if grid_name in self._cells:
                self._cells.move_to_end(grid_name)
                return self._cells[grid_name]
        path = self.directory / "edge_cells" / f"{grid_name}.npz"
        if not path.exists():
            raise Unavailable(f"the road network is not mapped onto grid {grid_name}")
        with np.load(path, allow_pickle=False) as z:
            cells = np.asarray(z["edge_cell"], np.int64)
            ok = (str(z["network_version"]) == self.version and int(z["rows"]) == shape[0] and int(z["cols"]) == shape[1]
                  and len(cells) == self.edge_count)
        if not ok:
            raise Unavailable(f"edge cells for {grid_name} do not match the network or the grid")
        with self._lock:
            self._cells[grid_name] = cells
            while len(self._cells) > MAX_EDGE_CELL_GRIDS:
                self._cells.popitem(last=False)
        return cells

    def info(self) -> dict:
        """RoadNetworkInfo: contract fields only."""
        m = self.manifest
        out = {"network_version": self.version, "edge_count": self.edge_count, "classes": list(m["classes"]),
               "tiles": {k: m["tiles"][k] for k in ("url_template", "minzoom", "maxzoom", "layer", "id_property")}}
        if m.get("bbox_wgs84"):
            out["bbox_wgs84"] = [float(v) for v in m["bbox_wgs84"]]
        if m.get("source"):
            out["source"] = str(m["source"])
        return out


_NET: dict[str, _Network] = {}
_NET_LOCK = threading.Lock()


def network() -> _Network:
    directory = root()
    key = str(directory)
    with _NET_LOCK:
        net = _NET.get(key)
        if net is not None:
            try:
                stale = net.stamp != ((directory / "network.npz").stat().st_mtime_ns, (directory / "manifest.json").stat().st_mtime_ns)
            except OSError:
                stale = True
            if not stale:
                return net
        net = _Network(directory)
        _NET.clear()
        _NET[key] = net
        return net


def clear_cache() -> None:
    with _NET_LOCK:
        _NET.clear()


def tile_path(z: int, x: int, y: int) -> tuple[Path | None, bool]:
    """(file or None, in_range). Outside the zoom range or the tile lattice -> in_range False (404)."""
    tiles = network().manifest["tiles"]
    if not (int(tiles["minzoom"]) <= z <= int(tiles["maxzoom"])) or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        return None, False
    path = root() / "tiles" / str(int(z)) / str(int(x)) / f"{int(y)}.pbf"
    return (path if path.exists() else None), True


def edge_states(product, grid, depth_m: np.ndarray, threshold_m: float) -> tuple[np.ndarray, np.ndarray, dict]:
    """(state uint8 [edges], depth_cm uint16 [edges], counts) for one depth field (float m, NaN outside)."""
    net = network()
    cells = net.edge_cell(grid.directory.name, tuple(depth_m.shape))
    src = net.source_index
    roads = product.roads
    if len(roads["seg_structure"]) <= int(src.max()):
        raise Unavailable("the road network does not match the installed road product")
    structure = roads["seg_structure"][src]
    flat = depth_m.ravel()
    inside = cells >= 0
    d = np.where(inside, flat[np.clip(cells, 0, None)], np.nan)
    # analysis.segment_states, restricted to the network's edges (same thresholds and structure rule as JSON /roads)
    thr = np.where(structure == 1, threshold_m / 2.0, threshold_m)
    finite = np.isfinite(d)
    state = np.full(len(cells), analysis.STATE_UNKNOWN, np.uint8)
    state[finite & (d < thr)] = analysis.STATE_PASSABLE
    state[finite & (d >= thr)] = analysis.STATE_BLOCKED
    state[np.isin(structure, [2, 3, 4])] = analysis.STATE_UNKNOWN
    state[~inside] = STATE_NOT_IN_DOMAIN
    with np.errstate(invalid="ignore"):
        cm = np.where(finite, np.clip(np.round(np.nan_to_num(d) * 100.0), 0, DEPTH_NULL - 1), DEPTH_NULL).astype("<u2")
    counts = {name: int(np.count_nonzero(state == k)) for k, name in enumerate(STATES)}
    return state, cm, counts


def pack(header: dict, state: np.ndarray, depth_cm: np.ndarray) -> bytes:
    """TGR1: b'TGR1', uint8 version, 3 reserved bytes, uint32 LE header length H, H bytes JSON, zero padding to a
    multiple of 8, uint8 state[n], uint16 LE depth_cm[n]."""
    raw = json.dumps(header, separators=(",", ":")).encode("utf-8")
    head = MAGIC + struct.pack("<B3xI", VERSION, len(raw)) + raw
    head += b"\0" * (-len(head) % 8)
    return head + np.ascontiguousarray(state, np.uint8).tobytes() + np.ascontiguousarray(depth_cm, "<u2").tobytes()


def unpack(blob: bytes) -> tuple[dict, np.ndarray, np.ndarray]:
    if blob[:4] != MAGIC:
        raise ValueError("not a TGR1 payload")
    version, size = struct.unpack("<B3xI", blob[4:12])
    if version != VERSION:
        raise ValueError(f"TGR1 version {version}")
    header = json.loads(bytes(blob[12:12 + size]).decode("utf-8"))
    start = 12 + size
    start += -start % 8
    n = int(header["edge_count"])
    state = np.frombuffer(blob, np.uint8, n, start)
    depth = np.frombuffer(blob, "<u2", n, start + n)
    return header, state, depth
