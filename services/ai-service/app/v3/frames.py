"""Run frame storage (B59): memory-safe depth stacks for 30 m citywide runs.

A 30 m citywide run is about 97 frames x 2.4 M cells, roughly 930 MB as float32. New runs therefore store
depth_mean as an uncompressed uint16 centimetre stack (``depth_cm.npy``, 65535 = outside the domain), memory-mapped
on read, plus a precomputed peak (``peak_cm.npy``) and the frame of the peak (``peak_frame.npy``). Peak-only layers
(depth_p05, depth_p95, velocity_mps) are small and stay in ``frames.npz``. Runs written before B59 (a float32
``frames.npz``) keep loading through FloatStack.

Both stack types answer the same calls: ``len()``, ``shape``, ``stack[i]`` (float32 m, NaN outside the domain),
``peak(k)`` (running max over frames 0..k) and ``cm(i)`` (raw uint16 cm for binary encoders).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

NODATA_CM = 65535
MAX_CM = 65534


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
        self.data = np.load(run_dir / "depth_cm.npy", mmap_mode="r")
        self._peak_cm = np.load(run_dir / "peak_cm.npy", mmap_mode="r")
        self._peak_frame = np.load(run_dir / "peak_frame.npy", mmap_mode="r")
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
            arg = np.zeros(self.data.shape[1:], np.int64)
            outside = np.asarray(self.data[0]) == NODATA_CM
            for i in range(k + 1):
                frame = np.asarray(self.data[i])
                frame = np.where(frame == NODATA_CM, 0, frame)
                higher = frame > best
                best = np.where(higher, frame, best)
                arg = np.where(higher, i, arg)
            best = np.where(outside, NODATA_CM, best).astype(np.uint16)
            if len(self._partial) > 8:
                self._partial.pop(next(iter(self._partial)))
            self._partial[k] = (best, arg)
        best, arg = self._partial[k]
        return from_cm(best), arg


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
    np.save(run_dir / "depth_cm.npy", cm)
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
    if (run_dir / "depth_cm.npy").exists():
        layers["depth_mean"] = DepthStack(run_dir)
    if (run_dir / "frames.npz").exists():
        with np.load(run_dir / "frames.npz", allow_pickle=False) as z:
            for key in z.files:
                if key not in layers:
                    layers[key] = FloatStack(z[key])
    return layers
