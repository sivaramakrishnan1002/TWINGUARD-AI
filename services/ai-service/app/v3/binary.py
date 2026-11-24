"""Compact binary depth/flow frames and cell-aligned grid tiles (B59, for 30 m citywide runs in the browser).

Wire format (``application/octet-stream``; gzip when the client accepts it):

    offset 0  4 bytes   magic b"TGV3"
    offset 4  uint8     format version (1)
    offset 5  uint8     kind: 1 = depth, 2 = flow
    offset 6  uint16    reserved (0)
    offset 8  uint32    header length H (little-endian)
    offset 12 H bytes   header JSON (UTF-8): grid of the returned lattice, window in run cells, encoding, times
    padding to a multiple of 8 bytes, then the payload, little-endian, row-major, north row first.

Payloads:
- depth: uint16 millimetres, 0 = dry, 65535 = outside the model domain (65534 = clipped at >= 65.534 m).
- flow: three int16 planes u, v, wse at 0.01 (m/s, m/s, m), -32768 = missing. Dry cells: u = v = 0, wse missing.
  u is eastward and v northward in EPSG:32644; within the city, grid convergence is under 1 degree.

Tiles are cell-aligned, not web-mercator. Tile (level, ty, tx) covers rows [ty*256*s, (ty+1)*256*s) and columns
[tx*256*s, ...) of the run grid, sampled every s = 2**level cells. They map one-to-one onto a WebGL mesh built on the
run's UTM lattice, with no reprojection or resampling loss. All-dry or all-outside tiles answer 204 No Content.
"""
from __future__ import annotations

import gzip
import json
import math
import struct
from pathlib import Path

import numpy as np

from .frames import NODATA_CM

MAGIC = b"TGV3"
VERSION = 1
KIND_DEPTH, KIND_FLOW, KIND_MASK = 1, 2, 3
MASK_NODATA = 255
TILE = 256
MAX_LEVEL = 4
MAX_CELLS = 4_200_000  # a full 30 m citywide frame (about 2.4 M cells) fits; anything larger needs stride or bbox
DEPTH_NODATA = 65535
FLOW_NODATA = -32768


# ---------------------------------------------------------------------------------------------- UTM 44N (WGS84)
_A, _F, _K0, _LON0, _FE = 6378137.0, 1 / 298.257223563, 0.9996, math.radians(81.0), 500000.0
_E2 = _F * (2 - _F)
_EP2 = _E2 / (1 - _E2)


def lonlat_to_utm44(lon, lat):
    """WGS84 lon/lat (deg) -> EPSG:32644 x/y (m); Snyder (1987) series, sub-metre over the CMA."""
    lon, lat = np.radians(np.asarray(lon, float)), np.radians(np.asarray(lat, float))
    n = _A / np.sqrt(1 - _E2 * np.sin(lat) ** 2)
    t, c = np.tan(lat) ** 2, _EP2 * np.cos(lat) ** 2
    a = np.cos(lat) * (lon - _LON0)
    e4, e6 = _E2 ** 2, _E2 ** 3
    m = _A * ((1 - _E2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * lat - (3 * _E2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024) * np.sin(2 * lat)
              + (15 * e4 / 256 + 45 * e6 / 1024) * np.sin(4 * lat) - (35 * e6 / 3072) * np.sin(6 * lat))
    x = _FE + _K0 * n * (a + (1 - t + c) * a ** 3 / 6 + (5 - 18 * t + t ** 2 + 72 * c - 58 * _EP2) * a ** 5 / 120)
    y = _K0 * (m + n * np.tan(lat) * (a ** 2 / 2 + (5 - t + 9 * c + 4 * c ** 2) * a ** 4 / 24
                                       + (61 - 58 * t + t ** 2 + 600 * c - 330 * _EP2) * a ** 6 / 720))
    return x, y


# ---------------------------------------------------------------------------------------------- windows
def window_from_bbox(grid: dict, bbox: tuple[float, float, float, float] | None) -> tuple[int, int, int, int]:
    """(row0, row1, col0, col1) of run cells intersecting a WGS84 bbox (whole grid when None)."""
    rows, cols = int(grid["rows"]), int(grid["cols"])
    if bbox is None:
        return 0, rows, 0, cols
    w, s, e, n = bbox
    xs, ys = lonlat_to_utm44([w, e, w, e], [s, s, n, n])
    cell, ox, oy = float(grid["cell_size_m"]), float(grid["origin_x_m"]), float(grid["origin_y_m"])
    col0, col1 = math.floor((min(xs) - ox) / cell), math.ceil((max(xs) - ox) / cell)
    row0, row1 = math.floor((oy - max(ys)) / cell), math.ceil((oy - min(ys)) / cell)
    row0, row1 = max(0, row0), min(rows, row1)
    col0, col1 = max(0, col0), min(cols, col1)
    return row0, max(row0, row1), col0, max(col0, col1)


def lattice(grid: dict, row0: int, col0: int, stride: int, out_rows: int, out_cols: int) -> dict:
    """GridSpec of the returned lattice: sampled cells' centres are the centres of the coarser cells."""
    cell = float(grid["cell_size_m"])
    shift = cell / 2 - stride * cell / 2
    return {"crs": "EPSG:32644", "origin_x_m": float(grid["origin_x_m"]) + col0 * cell + shift,
            "origin_y_m": float(grid["origin_y_m"]) - row0 * cell - shift,
            "cell_size_m": cell * stride, "rows": int(out_rows), "cols": int(out_cols)}


def tile_window(grid: dict, level: int, ty: int, tx: int) -> tuple[int, int, int, int, int] | None:
    stride = 2 ** level
    span = TILE * stride
    row0, col0 = ty * span, tx * span
    if row0 >= int(grid["rows"]) or col0 >= int(grid["cols"]) or ty < 0 or tx < 0:
        return None
    return row0, min(int(grid["rows"]), row0 + span), col0, min(int(grid["cols"]), col0 + span), stride


def tile_counts(grid: dict, level: int) -> tuple[int, int]:
    span = TILE * 2 ** level
    return math.ceil(int(grid["rows"]) / span), math.ceil(int(grid["cols"]) / span)


# ---------------------------------------------------------------------------------------------- encoders
def depth_mm(cm: np.ndarray) -> np.ndarray:
    """uint16 cm (65535 outside) -> uint16 mm (0 dry, 65535 outside, clipped at 65534)."""
    cm = np.asarray(cm, np.uint16)
    mm = np.minimum(cm.astype(np.uint32) * 10, 65534).astype(np.uint16)
    mm[cm == NODATA_CM] = DEPTH_NODATA
    return mm


def frames_to_cm(depth_m: np.ndarray) -> np.ndarray:
    from .frames import to_cm
    return to_cm(depth_m)


def pack(kind: int, header: dict, payload: bytes) -> bytes:
    head = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    pre = MAGIC + struct.pack("<BBHI", VERSION, kind, 0, len(head)) + head
    pad = (-len(pre)) % 8
    return pre + b"\0" * pad + payload


def unpack(blob: bytes) -> tuple[int, dict, memoryview]:
    """Inverse of pack (used by tests and the documentation example)."""
    if blob[:4] != MAGIC:
        raise ValueError("not a TGV3 payload")
    version, kind, _, hlen = struct.unpack_from("<BBHI", blob, 4)
    header = json.loads(blob[12:12 + hlen].decode("utf-8"))
    start = 12 + hlen + ((-(12 + hlen)) % 8)
    return kind, {**header, "_version": version}, memoryview(blob)[start:]


def maybe_gzip(accept_encoding: str, raw: bytes) -> tuple[bytes, dict]:
    if "gzip" in (accept_encoding or "").lower() and len(raw) > 1024:
        return gzip.compress(raw, compresslevel=5), {"Content-Encoding": "gzip"}
    return raw, {}


# ---------------------------------------------------------------------------------------------- flow planes
class FlowPlanes:
    """A27 flow sidecar converted once into int16 planes in the v3 run directory (B63: per-frame zlib TGZS files
    ``flow_<k>.tgzs``; runs converted before B63 keep their memory-mapped ``flow_<k>.npy``).

    Source format (Lane A, A27): flow.npz with int16 u, v, wse [F,R,C] at ``scale`` (0.01), ``nodata`` (-32768),
    wse relative to a per-cell ``wse_offset_cm``. The planes written here hold absolute wse (cm), clipped to int16.
    """

    def __init__(self, run_dir: Path, engine_flow: Path):
        run_dir = Path(run_dir)
        from . import frames as frames_mod
        legacy = {k: run_dir / f"flow_{k}.npy" for k in ("u", "v", "wse")}
        names = {k: run_dir / f"flow_{k}.tgzs" for k in ("u", "v", "wse")}
        if all(p.exists() for p in legacy.values()) and not all(p.exists() for p in names.values()):
            names = legacy  # converted before B63; frames.compact() turns these into TGZS
        elif not all(p.exists() for p in names.values()):
            # B71 follow-up: stream each plane frame by frame (decompressed from the npz as it is read) instead of
            # loading [F, R, C] arrays: a 30 m 72 h run needed ~5 GB transiently, now about one frame. Same per-frame
            # conversion, so the TGZS files are byte-identical.
            with np.load(engine_flow, allow_pickle=False) as z:
                nodata = int(z["nodata"])
                offset = z["wse_offset_cm"].astype(np.int32) if "wse_offset_cm" in z.files else None
                meta = {"scale": round(float(z["scale"]), 6), "wet_threshold_m": round(float(z["wet_threshold_m"]), 6)}  # float32 noise

            def plane(key):
                n, shape, _dtype, stream = frames_mod.npz_member_frames(engine_flow, key)
                if key in ("u", "v"):
                    def convert(frame):
                        arr = frame.astype(np.int16)
                        arr[arr == nodata] = FLOW_NODATA
                        return arr
                else:
                    def convert(frame):
                        w = frame.astype(np.int32)
                        if offset is None:
                            w[w == nodata] = FLOW_NODATA
                            return w.astype(np.int16)
                        missing = w == nodata
                        w = np.clip(w + offset, -32767, 32767)
                        w[missing] = FLOW_NODATA
                        return w.astype(np.int16)
                return n, shape, (convert(f) for f in stream)

            for key in ("u", "v", "wse"):
                n, shape, stream = plane(key)
                frames_mod.write_zstack_stream(names[key], stream, n, shape, np.int16)
            (run_dir / "flow_meta.json").write_text(json.dumps(meta), encoding="utf-8")
        self.meta = json.loads((run_dir / "flow_meta.json").read_text(encoding="utf-8"))
        self.planes = {k: (frames_mod.ZStack(p) if p.suffix == ".tgzs" else np.load(p, mmap_mode="r")) for k, p in names.items()}

    def __len__(self) -> int:
        return int(self.planes["u"].shape[0])

    def window(self, frame: int, row0: int, row1: int, col0: int, col1: int, stride: int) -> np.ndarray:
        """[3, rows, cols] int16 (u, v, wse)."""
        return np.stack([np.asarray(self.planes[k][int(frame)][row0:row1:stride, col0:col1:stride]) for k in ("u", "v", "wse")])
