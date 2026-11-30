"""A49: keep the IMERG daily archive (A48) current. Safe to run on a schedule.

One run:
  1. takes an exclusive lock (archive/.refresh.lock; a lock older than LOCK_STALE_H is treated as stale);
  2. appends: window(now - APPEND_DAYS .. just after the newest image) - only half-hours the day files lack are
     fetched, so late-arriving gap images are picked up too;
  3. upgrades: for every archived day that still holds provisional half-hours, asks EE whether Final ("permanent")
     images exist for that day; if so the day is re-fetched with refresh_provisional;
  4. appends one JSON line to archive/refresh.log.jsonl (counts, newest image age, duration, error).

    python -m pipelines.a40_imerg.refresh [--append-days 4] [--project twinguard-ee]

Scheduling (documented, not created here; needs the coordinator's or owner's word): see README "A49".
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from . import extract as ex

LOCK_STALE_H = 2.0
APPEND_DAYS = 4


class Locked(RuntimeError):
    pass


def _lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and (time.time() - path.stat().st_mtime) > LOCK_STALE_H * 3600:
        path.unlink()  # stale lock of a crashed run (our own marker file, not data)
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as error:
        raise Locked(f"another refresh holds {path}") from error
    os.write(fd, json.dumps({"pid": os.getpid(), "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}).encode())
    os.close(fd)


def provisional_days() -> list[str]:
    out = []
    for p in sorted(ex.ARCHIVE.glob("????-??-??.npz")):
        with np.load(p, allow_pickle=False) as z:
            if (z["status"] == "provisional").any():
                out.append(p.stem)
    return out


def ee_has_final(day: str) -> bool:
    import ee
    d0 = ee.Date(day)
    hist = ee.ImageCollection(ex.COLLECTION).filterDate(d0, d0.advance(1, "day")).aggregate_histogram("status").getInfo()
    return bool(hist.get("permanent"))


def refresh(project: str = "twinguard-ee", append_days: int = APPEND_DAYS, now: datetime | None = None, *, fetcher=None,
            newest_ms=None, has_final=None, log_path: Path | None = None) -> dict:
    """One refresh pass. ``fetcher``, ``newest_ms`` and ``has_final`` replace the EE calls in tests."""
    t_start = time.perf_counter()
    now = now or datetime.now(timezone.utc)
    lock = ex.ARCHIVE / ".refresh.lock"
    log_path = log_path or ex.ARCHIVE / "refresh.log.jsonl"
    rec = {"run_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "appended": 0, "upgraded_days": [], "upgraded_half_hours": 0, "error": None}
    _lock(lock)
    try:
        if fetcher is None:
            import ee
            ee.Initialize(project=project)
            newest = ex.newest_info()[0]
            has_final = ee_has_final
        else:
            newest = newest_ms
        t1 = datetime.fromtimestamp(newest / 1000, timezone.utc) + timedelta(minutes=30)
        rec["newest_image_start_utc"] = ex._iso(newest)
        rec["newest_image_age_h"] = round((now - datetime.fromtimestamp(newest / 1000, timezone.utc)).total_seconds() / 3600 - 0.5, 1)
        day0 = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=append_days)
        idx = ex.window(day0, t1, project, fetcher=fetcher, log=lambda m: None)
        rec["appended"] = sum(v["fetched_now"] for v in idx.values())
        for day in provisional_days():
            if has_final(day):
                d = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
                up = ex.window(d, min(d + timedelta(days=1), t1), project, refresh_provisional=True, fetcher=fetcher, log=lambda m: None)
                rec["upgraded_days"].append(day)
                rec["upgraded_half_hours"] += sum(v["fetched_now"] for v in up.values())
    except Exception as error:  # noqa: BLE001 - recorded in the log line, then re-raised
        rec["error"] = f"{type(error).__name__}: {str(error)[:300]}"
        raise
    finally:
        rec["seconds"] = round(time.perf_counter() - t_start, 1)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        if lock.exists():
            lock.unlink()
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="twinguard-ee")
    ap.add_argument("--append-days", type=int, default=APPEND_DAYS)
    a = ap.parse_args()
    try:
        rec = refresh(a.project, a.append_days)
    except Locked as error:
        print(f"skipped: {error}")
        raise SystemExit(0)
    print(json.dumps(rec))


if __name__ == "__main__":
    main()
