"""Citizen flood reports (B93): submit, moderate (CLI), publish approved ones, compare with the model.

A report holds a location, a water-level class and optionally a photo. No name, phone or e-mail is accepted (extra
fields are rejected). Photos are type-checked (magic bytes and a full Pillow decode), size- and pixel-limited, and
re-encoded as JPEG without metadata, so EXIF and GPS tags never leave the device's original file. Reports are
CITIZEN_REPORT: unverified, never shown as an observation or an official record.

Storage (git-ignored, append-only): ``<runs>/_reports/reports.jsonl`` holds "created" and "moderated" events;
``photos/<report_id>.jpg`` the cleaned photo. Nothing is deleted; rejected reports stay on record and are never public.
Moderation is CLI-only in v1.2 (no auth surface on the API):

    python -m app.v3.reports pending
    python -m app.v3.reports approve <report_id>
    python -m app.v3.reports reject <report_id> --reason "..."
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import secrets
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from . import config

DISCLAIMER = "Citizen report - unverified; not an observation and not an official record"
SOURCE_MODE = "CITIZEN_REPORT"
CLASSES = {"no_water": [0.0, 0.0], "ankle": [0.0, 0.15], "knee": [0.15, 0.5], "waist": [0.5, 1.0], "chest_or_above": [1.0, None]}
MAX_PHOTO_BYTES = 5 * 2**20
MAX_PHOTO_PIXELS = 40_000_000  # decompression-bomb guard (Pillow raises above 2x this)
MAX_SIDE = 2048
MAX_AGE_H = 72
PER_CLIENT_HOUR = 5
PER_DAY = 200
LOCATION_DECIMALS = 3  # ~100 m: public locations are coarsened
_LOCK = threading.Lock()
_SALT = secrets.token_bytes(16)  # per process: client addresses are never stored, only rate-limited in memory
_RECENT: dict[str, deque] = {}
_DAY: deque = deque()


class ReportError(ValueError):
    def __init__(self, status: int, message: str, retry_after_s: float | None = None):
        super().__init__(message)
        self.status, self.retry_after_s = status, retry_after_s


def _dir() -> Path:
    path = config.runs_dir() / "_reports"
    (path / "photos").mkdir(parents=True, exist_ok=True)
    return path


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(text) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return value.astimezone(timezone.utc) if value.tzinfo else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------ rate limit
def check_rate(client: str, now: float | None = None) -> None:
    now = time.time() if now is None else now
    key = hashlib.sha256(_SALT + client.encode("utf-8")).hexdigest()
    with _LOCK:
        q = _RECENT.setdefault(key, deque())
        while q and now - q[0] > 3600:
            q.popleft()
        while _DAY and now - _DAY[0] > 86400:
            _DAY.popleft()
        if len(q) >= PER_CLIENT_HOUR:
            raise ReportError(429, "Too many reports from this device; try again later.", 3600 - (now - q[0]))
        if len(_DAY) >= PER_DAY:
            raise ReportError(429, "The daily report limit is reached; try again later.", 86400 - (now - _DAY[0]))
        q.append(now)
        _DAY.append(now)


# ------------------------------------------------------------------------------------------------ photo
def clean_photo(data_b64: str) -> bytes:
    """Decode, type-check and re-encode a photo as metadata-free JPEG (EXIF/GPS dropped). Raises ReportError."""
    from PIL import Image, ImageOps
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except (ValueError, TypeError):
        raise ReportError(422, "photo_base64 is not valid base64.") from None
    if len(raw) > MAX_PHOTO_BYTES:
        raise ReportError(413, f"Photo larger than {MAX_PHOTO_BYTES // 2**20} MB.")
    if not (raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n"):
        raise ReportError(415, "Only JPEG or PNG photos are accepted.")
    Image.MAX_IMAGE_PIXELS = MAX_PHOTO_PIXELS
    try:
        with Image.open(io.BytesIO(raw)) as img:
            if img.format not in ("JPEG", "PNG"):
                raise ReportError(415, "Only JPEG or PNG photos are accepted.")
            if img.width * img.height > MAX_PHOTO_PIXELS:
                raise ReportError(413, "Photo has too many pixels.")
            img.load()  # full decode: a truncated or polyglot file fails here
            img = ImageOps.exif_transpose(img)  # keep the visible orientation, then drop all metadata
            img = img.convert("RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=85, exif=b"", icc_profile=None)
            return out.getvalue()
    except ReportError:
        raise
    except Image.DecompressionBombError:
        raise ReportError(413, "Photo has too many pixels.") from None
    except Exception:  # noqa: BLE001 - any decoder failure is an invalid image
        raise ReportError(415, "Photo could not be decoded as an image.") from None


# ------------------------------------------------------------------------------------------------ store
def _events() -> list[dict]:
    try:
        lines = (_dir() / "reports.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _append(event: dict) -> None:
    with _LOCK:
        with open(_dir() / "reports.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(event, separators=(",", ":")) + "\n")


def all_reports() -> dict[str, dict]:
    """Current state of every report (created + latest moderation)."""
    reports: dict[str, dict] = {}
    for ev in _events():
        if ev.get("event") == "created":
            reports[ev["report_id"]] = {**ev, "state": "pending"}
        elif ev.get("event") == "moderated" and ev.get("report_id") in reports:
            reports[ev["report_id"]].update(state=ev["state"], moderated_at=ev["at"], reason=ev.get("reason"),
                                            model_comparison=ev.get("model_comparison"))
    return reports


def create(body: dict, client: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    observed = _parse(body.get("observed_at")) if body.get("observed_at") else now
    if observed is None:
        raise ReportError(422, "observed_at must be an RFC 3339 date-time with a timezone.")
    if observed > now + timedelta(minutes=5):
        raise ReportError(422, "observed_at is in the future.")
    if now - observed > timedelta(hours=MAX_AGE_H):
        raise ReportError(422, f"observed_at is more than {MAX_AGE_H} h ago.")
    photo = clean_photo(body["photo_base64"]) if body.get("photo_base64") else None
    check_rate(client)
    report_id = f"rpt-{now.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(4)}"
    if photo:
        (_dir() / "photos" / f"{report_id}.jpg").write_bytes(photo)
    _append({"event": "created", "report_id": report_id, "at": iso(now), "lon": float(body["lon"]), "lat": float(body["lat"]),
             "water_level_class": body["water_level_class"], "observed_at": iso(observed), "note": body.get("note"),
             "has_photo": bool(photo)})
    return {"report_id": report_id, "state": "pending", "disclaimer": DISCLAIMER}


def moderate(report_id: str, state: str, reason: str | None = None, now: datetime | None = None) -> dict:
    if state not in ("approved", "rejected"):
        raise ReportError(422, "state must be approved or rejected")
    rep = all_reports().get(report_id)
    if rep is None:
        raise ReportError(404, "Report not found.")
    comparison = compare(rep) if state == "approved" else None
    _append({"event": "moderated", "report_id": report_id, "at": iso(now or datetime.now(timezone.utc)), "state": state,
             "reason": reason, "model_comparison": comparison})
    return all_reports()[report_id]


# ------------------------------------------------------------------------------------------------ model comparison
def _cell(grid, lon: float, lat: float) -> int:
    from .binary import lonlat_to_utm44
    spec = grid.grid_spec()
    x, y = lonlat_to_utm44(lon, lat)
    size = float(spec["cell_size_m"])
    col = int((float(x) - float(spec["origin_x_m"])) // size)
    row = int((float(spec["origin_y_m"]) - float(y)) // size)
    if not (0 <= row < int(spec["rows"]) and 0 <= col < int(spec["cols"])):
        return -1
    cell = row * int(spec["cols"]) + col
    return cell if bool(np.asarray(grid.active).ravel()[cell]) else -1


def compare(rep: dict) -> dict:
    """Model depth at the report's point and time, from the live headline whose window contains observed_at."""
    from .router import V3Error, _depth, _grid_doc
    from .runs import MANAGER
    observed = _parse(rep["observed_at"])
    best = None
    for doc in MANAGER.list():
        if doc.get("mode") != "live" or doc.get("state") != "completed" or doc.get("_slimmed") or (doc.get("live") or {}).get("member_of"):
            continue
        times = [_parse(f["valid_time_utc"]) for f in doc.get("frames") or []]
        if not times or not (times[0] <= observed <= times[-1]):
            continue
        if best is None or doc["created_at"] > best[0]["created_at"]:  # the newest forecast covering the moment
            best = (doc, times)
    if best is None:
        return {"run_id": None, "frame_index": None, "valid_time_utc": None, "model_depth_m": None, "agreement": "no_run"}
    doc, times = best
    k = int(np.argmin([abs((t - observed).total_seconds()) for t in times]))
    base = {"run_id": doc["run_id"], "frame_index": k, "valid_time_utc": iso(times[k])}
    try:
        grid = _grid_doc(doc)
        cell = _cell(grid, rep["lon"], rep["lat"])
        if cell < 0:
            return {**base, "model_depth_m": None, "agreement": "no_model_cell"}
        depth = float(np.asarray(_depth(doc, k)).ravel()[cell])
    except (V3Error, OSError, KeyError, ValueError):
        return {**base, "model_depth_m": None, "agreement": "no_run"}
    if not np.isfinite(depth):
        return {**base, "model_depth_m": None, "agreement": "no_model_cell"}
    lo, hi = CLASSES[rep["water_level_class"]]
    depth = round(max(depth, 0.0), 2)
    if rep["water_level_class"] == "no_water":
        agreement = "consistent" if depth < 0.05 else "model_higher"
    elif depth < lo:
        agreement = "model_lower"
    elif hi is not None and depth > hi:
        agreement = "model_higher"
    else:
        agreement = "consistent"
    return {**base, "model_depth_m": depth, "agreement": agreement}


# ------------------------------------------------------------------------------------------------ public view
def public(rep: dict) -> dict:
    comparison = rep.get("model_comparison")
    if comparison and comparison.get("run_id"):
        from .runs import MANAGER
        doc = MANAGER.get(comparison["run_id"])
        if doc is None or doc.get("_slimmed"):  # the run's frames were cleared since approval
            comparison = {**comparison, "model_depth_m": None, "agreement": "no_run"}
    return {"report_id": rep["report_id"],
            "location": {"lon": round(rep["lon"], LOCATION_DECIMALS), "lat": round(rep["lat"], LOCATION_DECIMALS)},
            "water_level_class": rep["water_level_class"], "depth_range_m": CLASSES[rep["water_level_class"]],
            "observed_at": rep["observed_at"], "created_at": rep["at"], "has_photo": rep["has_photo"],
            "photo_url": f"/v3/reports/{rep['report_id']}/photo.jpg" if rep["has_photo"] else None,
            "source_mode": SOURCE_MODE, "verified": False, "model_comparison": comparison}


def list_public(bbox=None, since: str | None = None, limit: int = 50, cursor: int = 0) -> tuple[list[dict], int | None]:
    since_dt = _parse(since) if since else None
    rows = [r for r in all_reports().values() if r["state"] == "approved"]
    if bbox:
        w, s, e, n = bbox
        rows = [r for r in rows if w <= r["lon"] <= e and s <= r["lat"] <= n]
    if since_dt:
        rows = [r for r in rows if (_parse(r["observed_at"]) or since_dt) >= since_dt]
    rows.sort(key=lambda r: (r["observed_at"], r["report_id"]), reverse=True)
    page = rows[cursor:cursor + limit]
    return [public(r) for r in page], (cursor + limit if cursor + limit < len(rows) else None)


def photo(report_id: str) -> bytes | None:
    rep = all_reports().get(report_id)
    if not rep or rep["state"] != "approved" or not rep["has_photo"]:
        return None
    path = _dir() / "photos" / f"{report_id}.jpg"
    return path.read_bytes() if path.exists() else None


# ------------------------------------------------------------------------------------------------ CLI
def main(argv: list[str]) -> int:
    if argv[:1] == ["pending"]:
        for r in all_reports().values():
            if r["state"] == "pending":
                print(json.dumps({k: r[k] for k in ("report_id", "at", "lon", "lat", "water_level_class", "observed_at", "note", "has_photo")}))
        return 0
    if len(argv) >= 2 and argv[0] in ("approve", "reject"):
        reason = argv[argv.index("--reason") + 1] if "--reason" in argv else None
        try:
            rep = moderate(argv[1], "approved" if argv[0] == "approve" else "rejected", reason)
        except ReportError as error:
            print(f"refused: {error}")
            return 2
        print(json.dumps({"report_id": rep["report_id"], "state": rep["state"], "model_comparison": rep.get("model_comparison")}))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
