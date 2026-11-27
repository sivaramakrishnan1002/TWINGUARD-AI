"""Run frame storage (B59): memory-safe depth stacks for 30 m citywide runs.

A 30 m citywide run is about 97 frames x 2.4 M cells, roughly 930 MB as float32. New runs therefore store
depth_mean as an uncompressed uint16 centimetre stack (``depth_cm.npy``, 65535 = outside the domain), memory-mapped
on read, plus a precomputed peak (``peak_cm.npy``) and the frame of the peak (``peak_frame.npy``). Peak-only layers
(depth_p05, depth_p95, velocity_mps) are small and stay in ``frames.npz``. Runs written before B59 (a float32
``frames.npz``) keep loading through FloatStack.

B63: depth frames are stored as per-frame zlib blocks in one file (``depth_cm.tgzs``; the flow planes likewise as
``flow_<u|v|wse>.tgzs``), read one frame at a time with a small LRU. A 30 m 72 h live run drops from about 2.9 GB to
about 60 MB losslessly, so every response stays byte-identical. Runs written with ``depth_cm.npy`` still load
(memory-mapped); ``compact(run_dir)`` converts them.

Both stack types answer the same calls: ``len()``, ``shape``, ``stack[i]`` (float32 m, NaN outside the domain),
``peak(k)`` (running max over frames 0..k) and ``cm(i)`` (raw uint16 cm for binary encoders).
"""
from __future__ import annotations

import json
import struct
import threading
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

NODATA_CM = 65535
MAX_CM = 65534
ZMAGIC = b"TGZS"
DEPTH_NPY, DEPTH_Z = "depth_cm.npy", "depth_cm.tgzs"
PARTIAL_CACHE = 3  # B71: running-max frames cached per run (each 2 x 2-byte cells; ~10 MB at 30 m)
ZLEVEL = 3  # measured on a 30 m v2 run: ~8x smaller than raw at ~11 ms decode per depth frame


class ZStack:
    """[F, R, C] stack stored as one zlib block per frame in a single file (B63, "TGZS" v1).

    Layout: b"TGZS", uint32 LE header length H, H bytes of UTF-8 JSON {dtype, shape, offsets, lengths, level}, then
    the blocks (offsets relative to the end of the header). ``stack[i]`` returns frame i as a read-only array; the
    last few decoded frames are cached, so the tiles of one frame decode it once.
    """

    def __init__(self, path: Path, cache_frames: int = 4):
        self.path = Path(path)
        with open(self.path, "rb") as f:
            head = f.read(8)
            if len(head) < 8 or head[:4] != ZMAGIC:
                raise ValueError(f"{self.path.name} is not a TGZS stack")
            (size,) = struct.unpack("<I", head[4:])
            self.meta = json.loads(f.read(size).decode("utf-8"))
        self.base = 8 + size
        self.dtype = np.dtype(self.meta["dtype"])
        self.shape = tuple(int(v) for v in self.meta["shape"])
        self._cache: OrderedDict[int, np.ndarray] = OrderedDict()
        self._max = cache_frames
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return self.shape[0]

    def __getitem__(self, index) -> np.ndarray:
        if not isinstance(index, (int, np.integer)):
            raise TypeError("ZStack supports integer frame indices only")
        i = int(index) + (self.shape[0] if int(index) < 0 else 0)
        if not 0 <= i < self.shape[0]:
            raise IndexError(index)
        with self._lock:
            if i in self._cache:
                self._cache.move_to_end(i)
                return self._cache[i]
        with open(self.path, "rb") as f:
            f.seek(self.base + int(self.meta["offsets"][i]))
            block = f.read(int(self.meta["lengths"][i]))
        frame = np.frombuffer(zlib.decompress(block), self.dtype).reshape(self.shape[1:])
        with self._lock:
            self._cache[i] = frame
            while len(self._cache) > self._max:
                self._cache.popitem(last=False)
        return frame


def write_zstack(path: Path, frames, dtype, level: int = ZLEVEL, workers: int = 4) -> int:
    """Write ``frames`` (len() plus integer indexing giving [R, C] arrays) as a TGZS file, atomically. Frames are
    compressed in a thread pool (zlib releases the GIL). Returns the file size in bytes."""
    path = Path(path)
    dtype = np.dtype(dtype).newbyteorder("<")
    n = len(frames)
    shape = (n, *np.shape(frames[0]))

    def pack(i: int) -> bytes:
        return zlib.compress(np.ascontiguousarray(frames[i]).astype(dtype, copy=False).tobytes(), level)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        blocks = list(pool.map(pack, range(n)))
    offsets, pos = [], 0
    for block in blocks:
        offsets.append(pos)
        pos += len(block)
    header = json.dumps({"format": "TGZS", "version": 1, "dtype": dtype.str, "shape": list(shape), "level": level,
                         "offsets": offsets, "lengths": [len(b) for b in blocks]}).encode("utf-8")
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(ZMAGIC + struct.pack("<I", len(header)) + header)
        for block in blocks:
            f.write(block)
    tmp.replace(path)
    return path.stat().st_size


def write_zstack_stream(path: Path, frames, n: int, frame_shape: tuple, dtype, level: int = ZLEVEL) -> int:
    """Like write_zstack, but ``frames`` is an iterator yielding the n frames in order (B71 follow-up): only one
    decoded frame is held at a time. Blocks are byte-identical to write_zstack's (same per-frame zlib call)."""
    path = Path(path)
    dtype = np.dtype(dtype).newbyteorder("<")
    blocks: list[bytes] = []

    def pack(frame) -> bytes:
        return zlib.compress(np.ascontiguousarray(frame).astype(dtype, copy=False).tobytes(), level)

    batch: list = []
    with ThreadPoolExecutor(max_workers=4) as pool:  # compress 8 frames at a time in parallel (zlib releases the GIL)
        for frame in frames:
            batch.append(frame)
            if len(batch) == 8:
                blocks.extend(pool.map(pack, batch))
                batch = []
        if batch:
            blocks.extend(pool.map(pack, batch))
    if len(blocks) != n:
        raise ValueError(f"expected {n} frames, got {len(blocks)}")
    offsets, pos = [], 0
    for block in blocks:
        offsets.append(pos)
        pos += len(block)
    header = json.dumps({"format": "TGZS", "version": 1, "dtype": dtype.str, "shape": [n, *frame_shape], "level": level,
                         "offsets": offsets, "lengths": [len(b) for b in blocks]}).encode("utf-8")
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(ZMAGIC + struct.pack("<I", len(header)) + header)
        for block in blocks:
            f.write(block)
    tmp.replace(path)
    return path.stat().st_size


def npz_member_frames(npz_path: Path, name: str):
    """(n, frame_shape, dtype, iterator) over the frames of a [F, ...] array stored in an .npz (deflated or stored),
    decompressed as a stream: one frame in memory at a time instead of the whole array."""
    import zipfile
    zf = zipfile.ZipFile(npz_path)
    fp = zf.open(name + ".npy")
    version = np.lib.format.read_magic(fp)
    shape, fortran, dtype = (np.lib.format.read_array_header_1_0(fp) if version == (1, 0)
                             else np.lib.format.read_array_header_2_0(fp))
    if fortran or len(shape) < 2:
        fp.close()
        zf.close()
        raise ValueError(f"{name}: expected a C-ordered [F, ...] array")
    frame_shape = tuple(int(v) for v in shape[1:])
    nbytes = int(np.prod(frame_shape)) * dtype.itemsize

    def frames():
        try:
            for _ in range(int(shape[0])):
                buf = bytearray(nbytes)
                view = memoryview(buf)
                got = 0
                while got < nbytes:
                    k = fp.readinto(view[got:])
                    if not k:
                        raise ValueError(f"{name}: truncated array")
                    got += k
                yield np.frombuffer(buf, dtype=dtype).reshape(frame_shape)
        finally:
            fp.close()
            zf.close()
    return int(shape[0]), frame_shape, dtype, frames()


def open_stack(run_dir: Path, z_name: str, npy_name: str):
    """The compressed stack when present, else the legacy memory-mapped .npy (runs written before B63)."""
    run_dir = Path(run_dir)
    if (run_dir / z_name).exists():
        return ZStack(run_dir / z_name)
    return np.load(run_dir / npy_name, mmap_mode="r")


def compact(run_dir: Path, verify: bool = True) -> dict:
    """Convert a run's legacy uncompressed caches (depth_cm.npy, flow_*.npy) to TGZS, check that every frame decodes
    to the same values, then delete the .npy. Returns {file: [bytes_before, bytes_after]}."""
    run_dir = Path(run_dir)
    done = {}
    for npy, z in [(DEPTH_NPY, DEPTH_Z)] + [(f"flow_{k}.npy", f"flow_{k}.tgzs") for k in ("u", "v", "wse")]:
        src = run_dir / npy
        if not src.exists():
            continue
        data = np.load(src, mmap_mode="r")
        after = write_zstack(run_dir / z, data, data.dtype)
        if verify:
            stack = ZStack(run_dir / z, cache_frames=1)
            if stack.shape != tuple(data.shape) or any(not np.array_equal(stack[i], data[i]) for i in range(len(stack))):
                (run_dir / z).unlink()
                raise ValueError(f"{npy}: compressed copy does not match; kept the original")
        before = src.stat().st_size
        del data
        try:
            src.unlink()
        except OSError:  # memory-mapped by a running service (Windows): the .tgzs is preferred; remove it later
            pass
        done[npy] = [before, after]
    return done


def to_cm(depth_m: np.ndarray) -> np.ndarray:
    """float m (NaN = outside) -> uint16 cm (65535 = outside)."""
    with np.errstate(invalid="ignore"):
        cm = np.where(np.isfinite(depth_m), np.clip(np.round(np.nan_to_num(depth_m, nan=0.0) * 100.0), 0, MAX_CM), NODATA_CM)
    return cm.astype(np.uint16)


def from_cm(cm: np.ndarray) -> np.ndarray:
    out = cm.astype(np.float32) / 100.0
    out[cm == NODATA_CM] = np.nan
    return out


class DepthStack:
    """uint16 cm frames on disk (memory-mapped)."""

    def __init__(self, run_dir: Path):
        run_dir = Path(run_dir)
        self.data = open_stack(run_dir, DEPTH_Z, DEPTH_NPY)  # TGZS (B63) or legacy memory-mapped .npy
        # B77: read (~5 MB each at 30 m), not memory-mapped, so a served run's folder can still be moved on Windows
        self._peak_cm = np.load(run_dir / "peak_cm.npy")
        self._peak_frame = np.load(run_dir / "peak_frame.npy")
        self._partial: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    @property
    def shape(self) -> tuple:
        return tuple(self.data.shape)

    def __len__(self) -> int:
        return int(self.data.shape[0])

    def __getitem__(self, index):
        if isinstance(index, (int, np.integer)):
            return from_cm(np.asarray(self.data[int(index)]))
        raise TypeError("DepthStack supports integer frame indices; use peak() for running maxima")

    def cm(self, index: int | None) -> np.ndarray:
        """Raw uint16 cm of one frame, or of the peak when index is None."""
        return np.asarray(self._peak_cm if index is None else self.data[int(index)])

    def peak(self, frame_index: int | None = None) -> tuple[np.ndarray, np.ndarray]:
        """(running max over frames 0..frame_index in m, frame of that max); whole run when None."""
        if frame_index is None or frame_index >= len(self) - 1:
            return from_cm(np.asarray(self._peak_cm)), np.asarray(self._peak_frame).astype(np.int64)
        k = int(frame_index)
        if k not in self._partial:
            best = np.zeros(self.data.shape[1:], np.uint16)
            arg = np.zeros(self.data.shape[1:], np.uint16)  # B71: frame indices fit uint16 (4x smaller than int64)
            outside = np.asarray(self.data[0]) == NODATA_CM
            for i in range(k + 1):
                frame = np.asarray(self.data[i])
                frame = np.where(frame == NODATA_CM, 0, frame)
                higher = frame > best
                best = np.where(higher, frame, best)
                arg = np.where(higher, i, arg).astype(np.uint16)
            best = np.where(outside, NODATA_CM, best).astype(np.uint16)
            if len(self._partial) >= PARTIAL_CACHE:
                self._partial.pop(next(iter(self._partial)))
            self._partial[k] = (best, arg)
        best, arg = self._partial[k]
        return from_cm(best), arg.astype(np.int64)


class FloatStack:
    """In-memory float32 frames (runs written before B59, and peak-only layers)."""

    def __init__(self, array: np.ndarray):
        self.data = np.asarray(array, dtype=np.float32)

    @property
    def shape(self) -> tuple:
        return tuple(self.data.shape)

    def __len__(self) -> int:
        return int(self.data.shape[0])

    def __getitem__(self, index):
        return self.data[index]

    def cm(self, index: int | None) -> np.ndarray:
        return to_cm(self.peak(None)[0] if index is None else self.data[int(index)])

    def peak(self, frame_index: int | None = None) -> tuple[np.ndarray, np.ndarray]:
        stack = self.data if frame_index is None else self.data[: frame_index + 1]
        filled = np.where(np.isfinite(stack), stack, -1.0)
        return np.where(np.isfinite(stack[0]), filled.max(axis=0), np.nan), filled.argmax(axis=0)


def write(run_dir: Path, depth_mean, peak_only: dict[str, np.ndarray] | None = None) -> None:
    """Write a run's frames. ``depth_mean`` is float m [F,R,C] (NaN outside) or uint16 cm (65535 outside)."""
    run_dir = Path(run_dir)
    cm = depth_mean if (isinstance(depth_mean, np.ndarray) and depth_mean.dtype == np.uint16) else None
    if cm is None:
        cm = np.empty(np.shape(depth_mean), np.uint16)
        for i in range(cm.shape[0]):  # frame by frame: never a second full float copy
            cm[i] = to_cm(np.asarray(depth_mean[i], dtype=np.float32))
    write_zstack(run_dir / DEPTH_Z, cm, np.uint16)  # B63: per-frame zlib, lossless
    peak = np.zeros(cm.shape[1:], np.uint16)
    peak_frame = np.zeros(cm.shape[1:], np.uint16)
    for i in range(cm.shape[0]):  # running max frame by frame (no full-size temporary)
        frame = np.where(cm[i] == NODATA_CM, 0, cm[i])
        higher = frame > peak
        peak = np.where(higher, frame, peak)
        peak_frame = np.where(higher, i, peak_frame).astype(np.uint16)
    np.save(run_dir / "peak_cm.npy", np.where(cm[0] == NODATA_CM, NODATA_CM, peak).astype(np.uint16))
    np.save(run_dir / "peak_frame.npy", peak_frame)
    if peak_only:
        np.savez_compressed(run_dir / "frames.npz", **{k: np.asarray(v, np.float32) for k, v in peak_only.items()})


def load(run_dir: Path) -> dict:
    """Layer name -> stack. New runs: DepthStack for depth_mean; older runs: FloatStack for everything."""
    run_dir = Path(run_dir)
    layers: dict = {}
    if (run_dir / DEPTH_Z).exists() or (run_dir / DEPTH_NPY).exists():
        layers["depth_mean"] = DepthStack(run_dir)
    if (run_dir / "frames.npz").exists():
        with np.load(run_dir / "frames.npz", allow_pickle=False) as z:
            for key in z.files:
                if key not in layers:
                    layers[key] = FloatStack(z[key])
    return layers
