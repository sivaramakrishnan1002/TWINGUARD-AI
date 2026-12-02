"""C4 v3 product simulation and decision API (OD-2026-11-07 / CR-019), mounted at /v3.

Folds the CR-018 /live draft into /v3: no scheduler, no background polling; Open-Meteo is fetched only for
user-triggered requests with caching and a 600 s minimum interval. Every result carries source_mode.
"""
from __future__ import annotations

import json
import math
import re
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Literal

import numpy as np
from fastapi import APIRouter, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import analysis, config, device, live, resources, roads_city, static, weather
from . import binary as binfmt
from .runs import MANAGER, QueueFull, TooSoon, public

router = APIRouter(prefix="/v3", tags=["v3"])
BBOX = r"^-?[0-9.]+,-?[0-9.]+,-?[0-9.]+,-?[0-9.]+$"
MAX_ROAD_FEATURES = 20000
RESERVOIR_NAMES = ("CHEMBARAMBAKKAM", "POONDI", "PUZHAL", "CHOLAVARAM")


# ------------------------------------------------------------------------------------------------ errors
class V3Error(Exception):
    CODES = {400: "bad_request", 404: "not_found", 409: "conflict", 413: "too_large", 415: "unsupported_media_type",
             422: "invalid", 429: "rate_limited", 503: "unavailable"}

    def __init__(self, status: int, detail: str, retry_after_s: int | None = None):
        super().__init__(detail)
        self.status, self.detail, self.retry_after_s = status, detail, retry_after_s


def error_response(status: int, detail: str, retry_after_s: int | None = None) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if retry_after_s is not None:
        headers["Retry-After"] = str(int(retry_after_s))
    return JSONResponse(status_code=status, headers=headers,
                        content={"detail": detail, "code": V3Error.CODES[status], "retry_after_s": retry_after_s})


def handle_v3_error(_request: Request, exc: V3Error) -> JSONResponse:
    return error_response(exc.status, exc.detail, exc.retry_after_s)


def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = exc.errors()
    if any(e.get("type") == "json_invalid" for e in errors):
        return error_response(400, "Request body is not valid JSON.")
    first = errors[0] if errors else {}
    loc = ".".join(str(p) for p in first.get("loc", []) if p not in ("body", "query", "path"))
    return error_response(422, f"{loc or 'request'}: {first.get('msg', 'invalid value')}"[:300])


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


class ApiError(BaseModel):
    """C4 v3 ApiError body."""
    model_config = ConfigDict(extra="forbid")
    detail: str
    code: Literal["bad_request", "not_found", "conflict", "invalid", "rate_limited", "unavailable"]
    retry_after_s: int | None = Field(default=None, ge=0)


ERROR_TEXT = {
    400: "Malformed request or invalid selector.",
    404: "Run, ward, building, shelter or resource not found.",
    409: "Conflict: another run is in progress or the resource version changed.",
    413: "Request or photo too large.",
    415: "Unsupported photo type (JPEG or PNG only).",
    422: "Request failed validation (field ranges, units or enums).",
    429: "Rate limited: the Open-Meteo minimum fetch interval or the run-start interval has not elapsed. Retry-After header is set.",
    503: "Engine, static assets, cache or upstream source unavailable; no partial body.",
}


def errors(*codes: int) -> dict:
    return {code: {"model": ApiError, "description": ERROR_TEXT[code]} for code in codes}


# ------------------------------------------------------------------------------------------------ request models
class LonLat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lon: float = Field(ge=79.9, le=80.5)
    lat: float = Field(ge=12.7, le=13.4)


class CustomRainfall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_time_utc: datetime
    interval_minutes: Literal[15, 30, 60]
    values_mm: list[float] = Field(min_length=1, max_length=288)

    @model_validator(mode="after")
    def check(self):
        if any((not math.isfinite(v)) or v < 0 or v > 200 for v in self.values_mm):
            raise ValueError("values_mm must be 0..200 mm per interval")
        if self.start_time_utc.tzinfo is None:
            raise ValueError("start_time_utc must include a UTC offset")
        return self


class WhatIfModifiers(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_run_id: str
    rainfall_scale_pct: float = Field(default=100, ge=0, le=300)
    reservoir_release_m3s: dict[str, float] = Field(default_factory=dict)
    tide_offset_m: float = Field(default=0.0, ge=-1.0, le=2.0)

    @model_validator(mode="after")
    def check(self):
        for name, value in self.reservoir_release_m3s.items():
            if name not in RESERVOIR_NAMES:
                raise ValueError(f"reservoir_release_m3s keys must be one of {', '.join(RESERVOIR_NAMES)}")
            if not (0 <= value <= 3000):
                raise ValueError("reservoir_release_m3s values must be 0..3000 m3/s")
        return self


class SimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["event", "custom", "forecast", "what_if"]
    event_key: str | None = None
    custom_rainfall: CustomRainfall | None = None
    what_if: WhatIfModifiers | None = None
    duration_hours: int = Field(default=24, ge=6, le=72)
    resolution: Literal["citywide", "focus"] = "citywide"
    focus_area: Literal["VELACHERY", "ADYAR", "T_NAGAR", "PORUR"] | None = None
    frame_interval_minutes: Literal[15, 30] = 30
    cell_m: Literal[30, 60, 90, 120] | None = None  # citywide grid of this run (B59); default: service setting
    grid_version: Literal["v1", "v2"] | None = None  # 30 m citywide grid version (B61); default TWINGUARD_V3_GRID_30M

    @model_validator(mode="after")
    def check(self):
        if self.cell_m is not None and self.resolution != "citywide":
            raise ValueError("cell_m applies to resolution=citywide only (focus areas are 30 m)")
        if self.mode == "event" and not self.event_key:
            raise ValueError("event_key is required when mode=event")
        if self.mode == "custom" and self.custom_rainfall is None:
            raise ValueError("custom_rainfall is required when mode=custom")
        if self.mode == "what_if" and self.what_if is None:
            raise ValueError("what_if is required when mode=what_if")
        if self.resolution == "focus" and self.focus_area is None:
            raise ValueError("focus_area is required when resolution=focus")
        return self


class RouteSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    frame_index: int | None = Field(default=None, ge=0)
    origin: LonLat
    destination: LonLat
    policy: Literal["avoid_blocked", "avoid_blocked_and_unknown", "shortest_dry"] = "avoid_blocked"
    profile: Literal["car", "emergency_vehicle", "walk"] = "car"
    blocked_depth_threshold_m: float = Field(default=0.3, ge=0.1, le=1.0)


class ResourceBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    location: LonLat


class Resource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    type: Literal["boat", "rescue_team", "vehicle", "ambulance", "pump"]
    count: int = Field(ge=0, le=500)
    base: ResourceBase
    source_mode: Literal["SCENARIO_INPUT"] | None = None


class ResourceSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int | None = Field(default=None, ge=0)
    updated_at: datetime | None = None
    resources: list[Resource] = Field(max_length=200)

    @model_validator(mode="after")
    def unique(self):
        ids = [r.resource_id for r in self.resources]
        if len(ids) != len(set(ids)):
            raise ValueError("resource_id values must be unique")
        return self


# ------------------------------------------------------------------------------------------------ helpers
def _grid(request: dict | None = None, engine: str | None = None) -> static.Grid:
    request = request or {"resolution": "citywide"}
    resolution = request.get("resolution", "citywide")
    try:
        return static.grid(resolution, request.get("focus_area"), request.get("cell_m"), engine, request.get("grid_version"))
    except static.StaticUnavailable:
        if resolution == "focus":
            raise V3Error(503, "Focus-area 30 m grids are not installed yet (A25 pending).") from None
        raise V3Error(503, "Model grid is not installed.") from None


def _grid_doc(doc: dict) -> static.Grid:
    """The grid a stored run was computed on: its own cell size (older runs: the stored grid.cell_size_m), never the
    current service setting, so a 120 m run stays 120 m when the service default is 30 m (B59)."""
    request = dict(doc.get("request") or {"resolution": "citywide"})
    request.setdefault("resolution", "citywide")
    engine = doc.get("_engine", "a06")
    if engine == "a25" and request["resolution"] == "citywide" and not request.get("cell_m"):
        size = (doc.get("grid") or {}).get("cell_size_m")
        if size:
            request["cell_m"] = int(size)
    if engine == "a25" and request["resolution"] == "citywide" and int(request.get("cell_m") or 0) == 30:
        request.setdefault("grid_version", (doc.get("grid") or {}).get("grid_version") or "v1")  # older 30 m runs: v1
    return _grid(request, engine)


def _product() -> static.Product:
    try:
        return static.product()
    except static.StaticUnavailable:
        raise V3Error(503, "Product static bundle (roads, buildings, shelters) is not installed.") from None


def _run(run_id: str, completed: bool = True) -> dict:
    if not re.match(config.RUN_ID_PATTERN, run_id or ""):
        raise V3Error(404, "Run not found.")
    doc = MANAGER.get(run_id)
    if doc is None:
        raise V3Error(404, "Run not found.")
    if completed and doc["state"] != "completed":
        if doc["state"] == "failed":
            raise V3Error(503, f"Run failed: {doc.get('error') or 'no results'}")
        raise V3Error(503, f"Run is {doc['state']}; results are not ready.", retry_after_s=5)
    return doc


def _frames(doc: dict) -> dict:
    if doc.get("_slimmed"):
        raise V3Error(503, "Frames of this older live run were removed by retention (newest 4 live runs keep them); "
                           "its summary stays available.")
    try:
        return MANAGER.frames(doc["run_id"])
    except (OSError, KeyError, ValueError):
        raise V3Error(503, "Run results are unreadable.") from None


def _frame_index(doc: dict, frame_index: int | None) -> int | None:
    if frame_index is not None and frame_index >= len(doc["frames"]):
        raise V3Error(422, f"frame_index must be 0..{len(doc['frames']) - 1}")
    return frame_index


def _times(doc: dict) -> list[str]:
    return [f["valid_time_utc"] for f in doc["frames"]]


def _bbox(text: str | None):
    if text is None:
        return None
    w, s, e, n = (float(v) for v in text.split(","))
    if not (w < e and s < n):
        raise V3Error(422, "bbox must be west,south,east,north with west<east and south<north")
    return w, s, e, n


def _cursor(text: str | None) -> int:
    if text is None:
        return 0
    if not text.isdigit():
        raise V3Error(400, "Invalid cursor.")
    return int(text)


def _nbytes(value, depth: int = 0) -> int:
    """Approximate memory held by a cached value: numpy arrays exactly, containers recursively, objects through their
    own array attributes (not shared references such as the Product)."""
    if isinstance(value, np.ndarray):
        return int(value.nbytes)
    if callable(getattr(value, "nbytes", None)):  # objects that know their size (analysis.Router, B81)
        return int(value.nbytes())
    if depth > 3:
        return 64
    if isinstance(value, dict):
        return 64 * len(value) + sum(_nbytes(v, depth + 1) for v in value.values())
    if isinstance(value, (list, tuple)):
        return 56 + 8 * len(value) + sum(_nbytes(v, depth + 1) for v in value[:2000]) * max(1, len(value) // 2000 or 1)
    if hasattr(value, "__dict__"):
        return sum(int(v.nbytes) for v in vars(value).values() if isinstance(v, np.ndarray))
    return 64


class _Lru:
    """LRU by entry count and (B71) by approximate bytes: the newest entry always stays."""

    def __init__(self, size: int, max_bytes: int | None = None):
        self.size, self.max_bytes, self.data, self.sizes, self.lock = size, max_bytes, OrderedDict(), {}, threading.Lock()

    def get(self, key, factory):
        with self.lock:
            if key in self.data:
                self.data.move_to_end(key)
                value = self.data[key]
                if self.max_bytes:  # B81: entries can grow after insertion (lazy router matrices): re-measure on use
                    self.sizes[key] = _nbytes(value)
                    self._evict()
                return value
        value = factory()
        with self.lock:
            self.data[key] = value
            self.data.move_to_end(key)
            self.sizes[key] = _nbytes(value) if self.max_bytes else 0
            self._evict()
        return value

    def _evict(self) -> None:
        while len(self.data) > 1 and (len(self.data) > self.size or
                                      (self.max_bytes and sum(self.sizes.values()) > self.max_bytes)):
            old, _ = self.data.popitem(last=False)
            self.sizes.pop(old, None)

    def stats(self) -> dict:
        with self.lock:
            return {"entries": len(self.data), "bytes": int(sum(self.sizes.values())), "max_entries": self.size,
                    "max_bytes": self.max_bytes}


ROUTERS = _Lru(6, max_bytes=256 * 2**20)   # B100: a used 30 m router owns ~59 MB (graph shared); cold build ~0.8 s
DERIVED = _Lru(32, max_bytes=96 * 2**20)   # shelters, incidents, plans, building depths
ROUTE_RESULTS = _Lru(512)                  # B100: route options and dry paths (small: geometry of one route each)


def _depth(doc: dict, frame_index: int | None) -> np.ndarray:
    return analysis.frame_depth(_frames(doc), frame_index)


def _router(doc: dict, frame_index: int | None, profile: str, threshold: float = config.DEFAULT_BLOCK_THRESHOLD_M):
    product, grid = _product(), _grid_doc(doc)
    return ROUTERS.get(("flood", doc["run_id"], frame_index, threshold, profile),
                       lambda: analysis.Router(product, _depth(doc, frame_index), threshold, profile, grid.seg_cell(product)))


def _shelters(doc: dict, frame_index: int | None, capacity_factor: float = 1.0):
    grid, product = _grid_doc(doc), _product()
    return DERIVED.get(("shelters", doc["run_id"], frame_index, capacity_factor),
                       lambda: analysis.shelter_report(grid, product, _depth(doc, frame_index), capacity_factor,
                                                       _router(doc, frame_index, "walk")))


def _incidents(doc: dict, frame_index: int | None) -> list[dict]:
    grid, product = _grid_doc(doc), _product()

    def build():
        shelters, _ = _shelters(doc, frame_index)
        return analysis.incidents(grid, product, _frames(doc), _times(doc), frame_index, doc["request"].get("what_if"), shelters)
    return DERIVED.get(("incidents", doc["run_id"], frame_index), build)


# ------------------------------------------------------------------------------------------------ status / overview / weather / events
def _device_status() -> dict:
    """EngineStatus.device (OD-2026-11-08): requested setting, resolved device, GPU name, one GPU job at most."""
    try:
        dev = device.status()
    except Exception:  # noqa: BLE001 - device reporting never breaks status
        return {"requested": device.requested(), "resolved": "cpu", "name": None, "cuda_available": False, "gpu_jobs_max": 1}
    return {k: dev[k] for k in ("requested", "resolved", "name", "cuda_available", "gpu_jobs_max")}


@router.get("/status", operation_id="v3GetEngineStatus")
def get_status(response: Response) -> dict:
    _no_store(response)
    queue = MANAGER.status()
    allowed = weather.next_allowed("point")
    return {
        "engine_version": config.ENGINE_VERSION_A25 if config.a25_enabled() else config.ENGINE_VERSION,
        "device": _device_status(),
        "worker": MANAGER.worker_status(),
        "static_available": static.grid_available("citywide") and static.product_available(),
        **queue,
        "weather_min_refresh_interval_s": config.weather_min_interval_s(),
        "weather_next_fetch_allowed_at": weather._iso(allowed) if allowed and allowed > weather._now() else None,
    }


@router.get("/overview", operation_id="v3GetOverview", responses=errors(503))
def get_overview(response: Response) -> dict:
    _no_store(response)
    _grid()
    _product()
    latest = MANAGER.latest_completed()
    counts = {s: 0 for s in analysis.SEVERITY_ORDER}
    if latest:
        for incident in _incidents(latest, None):
            counts[incident["severity"]] += 1
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "badge": BADGES.get(public(latest)["run_kind"], config.BADGE) if latest else config.BADGE,
        "live": live.SCHEDULER.latest() if live.enabled() else None,
        "latest_run": public(latest) if latest else None,
        "weather": weather.cached_point(),
        "reservoirs": None,
        "incident_counts": counts,
        "top_wards": _ward_rows(latest, None)[:10] if latest and static.wards_available() else [],
    }


@router.get("/weather", operation_id="v3GetWeather", responses=errors(429, 503))
def get_weather(response: Response, refresh: bool = Query(default=False)) -> dict:
    _no_store(response)
    try:
        return weather.get_point(refresh)
    except weather.RateLimited as error:
        raise V3Error(429, "Open-Meteo minimum fetch interval (600 s) has not elapsed.", error.retry_after_s) from None
    except weather.Unavailable:
        raise V3Error(503, "Open-Meteo is unavailable or returned invalid data.") from None


@router.get("/events", operation_id="v3ListEvents")
def list_events(response: Response) -> dict:
    _no_store(response)
    return {"events": [{k: e[k] for k in ("event_key", "label", "start_utc", "end_utc", "rainfall_source", "source_mode")}
                       for e in static.events()]}


# ------------------------------------------------------------------------------------------------ simulations
@router.post("/simulations", status_code=202, operation_id="v3CreateSimulation", responses=errors(400, 404, 409, 422, 429, 503))
def create_simulation(body: SimulationRequest, response: Response) -> dict:
    _no_store(response)
    request = body.model_dump(mode="json", exclude_none=True)
    engine = "a25" if config.a25_enabled() else "a06"
    if engine == "a06" and body.cell_m is not None:
        raise V3Error(422, "cell_m needs the A25 engine; this service runs the 600 m A06 pilot.")
    if engine == "a25" and request.get("resolution", "citywide") == "citywide":
        request["cell_m"] = int(body.cell_m or config.a25_citywide_cell_m())
    if request.get("cell_m") == 30 and request.get("resolution", "citywide") == "citywide":
        request["grid_version"] = body.grid_version or config.grid_30m_version()
    elif body.grid_version is not None:
        raise V3Error(422, "grid_version applies to the citywide 30 m grid only.")
    identity: dict = {}
    job_extra: dict = {}
    if body.mode == "event":
        event = next((e for e in static.events() if e["event_key"] == body.event_key), None)
        if event is None:
            raise V3Error(400, "Unknown event_key; see GET /v3/events.")
        identity = {"event": event["event_key"], "label": event["label"]}
    elif body.mode == "custom":
        total = sum(body.custom_rainfall.values_mm)
        identity = {"label": f"Custom rainfall {total:g} mm"}
        request["custom_rainfall"]["start_time_utc"] = body.custom_rainfall.start_time_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif body.mode == "what_if":
        base = _run(body.what_if.base_run_id, completed=False) if re.match(config.RUN_ID_PATTERN, body.what_if.base_run_id) else None
        if base is None:
            raise V3Error(404, "Base run not found.")
        if base["state"] != "completed":
            raise V3Error(409, "Base run is not completed yet.")
        if base.get("_engine", "a06") != engine:
            raise V3Error(409, "Base run was computed by a different engine version; run a new base first.")
        for key in ("duration_hours", "resolution", "frame_interval_minutes", "focus_area", "cell_m", "grid_version"):
            if key in base["request"]:
                request[key] = base["request"][key]
            else:
                request.pop(key, None)
        request["what_if"] = {"rainfall_scale_pct": 100.0, "tide_offset_m": 0.0, "reservoir_release_m3s": {}, **request["what_if"]}
        identity = {"label": f"What-if on {base.get('label', base['run_id'])}"}
        job_extra = {"base_run_dir": str(MANAGER.run_dir(base["run_id"])), "base_engine_run_id": base.get("_engine_run_id")}
        try:  # a live (or forecast) base must reuse its saved Open-Meteo snapshot, never trigger a new upstream fetch
            base_job = json.loads((MANAGER.run_dir(base["run_id"]) / "job.json").read_text(encoding="utf-8"))
            if base_job.get("live_snapshot"):
                job_extra["base_snapshot"] = base_job["live_snapshot"]
        except (OSError, ValueError):
            pass
    _grid(request)
    if body.mode == "forecast":
        try:
            plan = weather.plan_forecast_fetch()
        except weather.RateLimited as error:
            raise V3Error(429, "Open-Meteo minimum fetch interval (600 s) has not elapsed.", error.retry_after_s) from None
        if not plan["fetch"]:
            cached = _cached_forecast(request, plan["forcing_sha256"])
            if cached:
                return {"run_id": cached["run_id"], "state": "cached", "status_url": f"/v3/simulations/{cached['run_id']}",
                        "estimated_seconds": 0}
        identity = {"label": "Open-Meteo forecast", "forcing": plan["forcing_sha256"] or f"fetch-{datetime.now(timezone.utc).timestamp()}"}
        job_extra = {"fetch_forecast": plan["fetch"]}
    identity["engine"] = engine
    if engine == "a25":  # engine upgrades (e.g. 2.1.0 adds A27 flow) must not be served from older cached runs
        from services.flood_engine import scenario as _scenario
        identity["engine_version"] = getattr(_scenario, "ENGINE_VERSION", "unknown")
    # GPU results would match CPU only within tolerance, so the compute device is part of the cache identity.
    identity["device"] = device.resolve(device.engine_supports_gpu())["used"] if engine == "a25" else "cpu"
    job_extra["engine"] = engine
    try:
        doc, state = MANAGER.submit(request, identity, job_extra)
    except QueueFull:
        raise V3Error(409, "A run is in progress and the queue is full (max 4 queued).") from None
    except TooSoon as error:
        raise V3Error(429, "Run-start interval has not elapsed.", error.retry_after_s) from None
    return {"run_id": doc["run_id"], "state": state, "status_url": f"/v3/simulations/{doc['run_id']}",
            "estimated_seconds": 0 if state == "cached" else MANAGER.estimate_s(request)}


def _cached_forecast(request: dict, forcing_sha: str | None) -> dict | None:
    """A completed forecast run with the same request and the same Open-Meteo forcing (identical forcing -> cached)."""
    for doc in MANAGER.list():
        if doc["state"] == "completed" and doc["mode"] == "forecast" and doc["request"] == request:
            if any(i.get("source_mode") == "MODEL_FORECAST" and i.get("sha256") == forcing_sha for i in doc["provenance"]["inputs"]):
                return doc
    return None


@router.get("/simulations", operation_id="v3ListSimulations", responses=errors(400, 422))
def list_simulations(response: Response, cursor: str | None = Query(default=None),
                     limit: int = Query(default=12, ge=1, le=50),
                     view: Literal["all", "catalogue"] = Query(default="all")) -> dict:
    _no_store(response)
    if view == "catalogue":  # B75: canonical events, today's live forecast, recent user runs
        from . import catalogue
        docs = {d["run_id"]: d for d in MANAGER.list()}
        latest_live = live.SCHEDULER.load().get("last_good_run_id") if live.enabled() else None
        try:
            event_list = static.events()
        except Exception:  # noqa: BLE001 - labels fall back to the event key
            event_list = []
        rows = [{**public(doc), "catalogue_role": role, "featured_label": label}
                for doc, role, label in catalogue.entries(docs, event_list, latest_live)]
        canonical = {k: v for k, v in catalogue.load()["canonical"].items() if v in docs}
        baseline = next((r["run_id"] for r in rows if r["catalogue_role"] == "live_latest"), None)
        return {"runs": rows, "next_cursor": None, "canonical": canonical, "default_baseline_run_id": baseline,
                "superseded": catalogue.superseded_labels()}  # B99
    start = _cursor(cursor)
    runs = MANAGER.list()
    page = runs[start:start + limit]
    return {"runs": [public(d) for d in page], "next_cursor": str(start + limit) if start + limit < len(runs) else None}


@router.get("/simulations/{run_id}", operation_id="v3GetSimulation", responses=errors(404, 503))
def get_simulation(run_id: str, response: Response) -> dict:
    _no_store(response)
    doc = _run(run_id, completed=False)
    out = public(doc)
    if doc["state"] == "completed":  # B74: measured run statistics, computed on read
        stats = _run_stats(doc)
        if stats is not None:
            out["provenance"] = {**(out.get("provenance") or {}), "stats": stats}
    return out


def _run_stats(doc: dict) -> dict | None:
    def build():
        try:
            grid = _grid_doc(doc)
        except V3Error:
            return None
        try:
            frames = None if doc.get("_slimmed") else MANAGER.frames(doc["run_id"])
        except (OSError, KeyError, ValueError):
            frames = None
        stats = analysis.run_stats(grid, frames)
        timing = {}
        try:
            result = json.loads((MANAGER.run_dir(doc["run_id"]) / "result.json").read_text(encoding="utf-8"))
            timing = (result.get("diagnostics") or {}).get("engine_timing") or {}
        except (OSError, ValueError):
            pass
        parts = [timing.get(k) for k in ("solve_s", "post_processing_s") if isinstance(timing.get(k), (int, float))]
        stats["compute_s"] = round(float(sum(parts)), 2) if parts else None
        start, end = _parse_utc(doc.get("created_at")), _parse_utc(doc.get("completed_at"))
        stats["wall_s"] = round((end - start).total_seconds(), 1) if start and end else None
        return stats
    return DERIVED.get(("stats", doc["run_id"]), build)


def _parse_utc(text):
    if not text:
        return None
    try:
        value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@router.get("/simulations/{run_id}/depth", operation_id="v3GetDepthFrame", responses=errors(404, 422, 503))
def get_depth(run_id: str, response: Response, frame_index: int | None = Query(default=None, ge=0),
              layer: Literal["depth_mean", "depth_p05", "depth_p95", "velocity_mps"] = Query(default="depth_mean"),
              resolution: Literal["citywide", "focus"] = Query(default="citywide"),
              focus_area: Literal["VELACHERY", "ADYAR", "T_NAGAR", "PORUR"] | None = Query(default=None)) -> dict:
    _no_store(response)
    doc = _run(run_id)
    if resolution != doc["request"]["resolution"] or (resolution == "focus" and focus_area != doc["request"].get("focus_area")):
        raise V3Error(422, f"Run was computed at resolution={doc['request']['resolution']}.")
    frame_index = _frame_index(doc, frame_index)
    frames = _frames(doc)
    if layer not in frames:
        raise V3Error(422, f"layer {layer} is not available for this run (A25 p05/p95 need 3 members).")
    if frames[layer].shape[0] == 1 and len(doc["frames"]) > 1 and frame_index is not None:
        raise V3Error(422, f"layer {layer} is peak-only for this run; omit frame_index.")
    array = analysis.frame_depth(frames, frame_index, layer) if frames[layer].shape[0] > 1 else frames[layer][0]
    values = [[None if not math.isfinite(v) else round(max(float(v), 0.0), 2) for v in row] for row in array]
    finite = array[np.isfinite(array)]
    return {"run_id": run_id, "frame_index": frame_index,
            "valid_time_utc": doc["frames"][frame_index]["valid_time_utc"] if frame_index is not None else None,
            "unit": "m", "layer": layer, "rows": len(values), "cols": len(values[0]) if values else 0, "grid": doc["grid"],
            "values": values, "max_value": analysis.r2(max(float(finite.max()), 0.0)) if finite.size else None}


@router.get("/simulations/{run_id}/flow", operation_id="v3GetFlowFrame", responses=errors(404, 422, 503))
def get_flow(run_id: str, request: Request, frame_index: int = Query(ge=0),
             stride: int = Query(default=1, ge=1, le=8)):
    """B49: per-frame depth-averaged u/v and water-surface elevation from the A27 flow sidecar (FlowFrame).

    Served gzip-compressed when the client accepts it (a citywide frame is ~1 MB of JSON before compression).
    """
    doc = _run(run_id)  # focus-area runs have their own run_id, so no resolution selector is needed
    frame_index = _frame_index(doc, frame_index)
    engine_run = doc.get("_engine_run_id")
    if doc.get("_engine", "a06") != "a25" or not engine_run:
        raise V3Error(503, "This run has no flow output (A06 pilot engine); run a new A25 simulation.")
    from services.flood_engine import products
    try:
        body = _flow_frame_json(doc, engine_run, frame_index, stride)
    except products.FlowUnavailable:
        raise V3Error(503, "This run has no flow output (computed before engine 2.1.0 / A27); run a new simulation.") from None
    except products.NotFound:
        raise V3Error(404, "Engine output for this run was not found.") from None
    except ValueError as error:
        raise V3Error(422, str(error)[:200]) from None
    body["run_id"] = run_id
    body["wet_threshold_m"] = round(float(body["wet_threshold_m"]), 6)  # float32 sidecar value (0.0099999998 -> 0.01)
    return _json_maybe_gzip(request, body)


def _flow_frame_json(doc: dict, engine_run: str, frame_index: int, stride: int) -> dict:
    """FlowFrame for one frame, built from this run's per-frame flow planes (B63 TGZS) with the engine's own decode
    and grid helpers, so the body equals products.flow_frame byte for byte. products.flow_frame decompresses and
    keeps the whole sidecar (lru_cache of 2 runs, ~2 GB each at 30 m 72 h); this reads one frame."""
    from services.flood_engine import products
    if not 1 <= stride <= 8:
        raise ValueError("stride must be 1..8")
    edoc = products._run(config.runs_dir() / "_a25", engine_run)  # NotFound (404) first, as products.flow_frame
    source = config.runs_dir() / "_a25" / str(engine_run) / "flow.npz"
    if not source.exists():
        raise products.FlowUnavailable(f"{engine_run} has no flow output")
    with np.load(source, allow_pickle=False) as z:  # scalars only (members are read lazily)
        scale, nodata, wet = float(z["scale"]), int(z["nodata"]), float(z["wet_threshold_m"])
    planes = _flow_planes(doc)
    rows, cols = len(planes.planes["u"][0]), len(planes.planes["u"][0][0])
    uvw = planes.window(frame_index, 0, rows, 0, cols, 1)
    u, v, w = (np.where(a == binfmt.FLOW_NODATA, nodata, a) for a in uvw)  # planes use FLOW_NODATA; the sidecar its own
    ua, ul = products._decode(u, scale, nodata, stride)
    va, vl = products._decode(v, scale, nodata, stride)
    _, wl = products._decode(w.astype(np.int32), scale, nodata, stride)
    sp = np.hypot(ua, va)
    fin = sp[np.isfinite(sp)]
    n_rows, n_cols = len(ul), (len(ul[0]) if ul else 0)
    datum = (edoc.get("flow") or {}).get("wse_vertical_datum")
    if datum is None:
        from services.flood_engine import hires
        datum = hires.WSE_VERTICAL_DATUM
    return {"run_id": engine_run, "frame_index": frame_index, "valid_time_utc": edoc["frames"][frame_index]["valid_time_utc"],
            "source_mode": "SIMULATED", "grid": products._stride_grid(edoc["grid"], stride, n_rows, n_cols), "stride": stride,
            "rows": n_rows, "cols": n_cols, "units": {"u": "m/s", "v": "m/s", "wse": "m"}, "wse_vertical_datum": datum,
            "wet_threshold_m": wet, "u": ul, "v": vl, "wse": wl,
            "speed_max_mps": round(float(fin.max()), 2) if fin.size else None}


def _json_maybe_gzip(request: Request, body: dict) -> Response:
    import gzip
    import json as _json

    raw = _json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
    headers = {"Cache-Control": "no-store", "Vary": "Accept-Encoding"}
    if "gzip" in request.headers.get("accept-encoding", "").lower() and len(raw) > 1024:
        headers["Content-Encoding"] = "gzip"
        raw = gzip.compress(raw, compresslevel=5)
    return Response(content=raw, media_type="application/json", headers=headers)


# ------------------------------------------------------------------------------------------------ binary + tiles (B59)
FLOWS = _Lru(2)
BIN_DEPTH_LAYERS = ("depth_mean", "depth_p05", "depth_p95")


def _bin_response(request: Request, kind: int, header: dict, payload: bytes) -> Response:
    raw = binfmt.pack(kind, header, payload)
    body, extra = binfmt.maybe_gzip(request.headers.get("accept-encoding", ""), raw)
    headers = {"Cache-Control": "no-store", "Vary": "Accept-Encoding", **extra}
    return Response(content=body, media_type="application/octet-stream", headers=headers)


def _depth_cm(doc: dict, frame_index: int | None, layer: str) -> np.ndarray:
    frames = _frames(doc)
    if layer not in frames:
        raise V3Error(422, f"layer {layer} is not available for this run (A25 p05/p95 need 3 members).")
    stack = frames[layer]
    if len(stack) == 1 and len(doc["frames"]) > 1:
        if frame_index is not None:
            raise V3Error(422, f"layer {layer} is peak-only for this run; omit frame_index.")
        return stack.cm(0) if hasattr(stack, "cm") else binfmt.frames_to_cm(stack[0])
    return stack.cm(frame_index)


def _flow_planes(doc: dict) -> binfmt.FlowPlanes:
    engine_run = doc.get("_engine_run_id")
    source = config.runs_dir() / "_a25" / str(engine_run) / "flow.npz"
    if doc.get("_slimmed"):
        raise V3Error(503, "Flow of this older live run was removed by retention (newest 4 live runs keep it).")
    if doc.get("_engine", "a06") != "a25" or not engine_run or not source.exists():
        raise V3Error(503, "This run has no flow output (A06 pilot or computed before engine 2.1.0 / A27).")
    try:
        return FLOWS.get(("flow", doc["run_id"]), lambda: binfmt.FlowPlanes(MANAGER.run_dir(doc["run_id"]), source))
    except (OSError, KeyError, ValueError):
        raise V3Error(503, "Flow output for this run is unreadable.") from None


def _depth_header(doc: dict, frame_index, layer, win, stride, out_shape) -> dict:
    row0, _row1, col0, _col1 = win
    return {"format": "TGV3", "kind": "depth", "run_id": doc["run_id"], "frame_index": frame_index, "layer": layer,
            "valid_time_utc": doc["frames"][frame_index]["valid_time_utc"] if frame_index is not None else None,
            "source_mode": "SIMULATED", "grid": binfmt.lattice(doc["grid"], row0, col0, stride, *out_shape),
            "window": {"row0": row0, "col0": col0, "stride": stride, "rows": out_shape[0], "cols": out_shape[1]},
            "encoding": {"dtype": "uint16", "unit": "mm", "scale": 0.001, "dry": 0, "nodata": binfmt.DEPTH_NODATA,
                         "byte_order": "little", "order": "row-major, north row first"}}


def _flow_header(doc: dict, frame_index, win, stride, out_shape, planes) -> dict:
    row0, _row1, col0, _col1 = win
    return {"format": "TGV3", "kind": "flow", "run_id": doc["run_id"], "frame_index": frame_index,
            "valid_time_utc": doc["frames"][frame_index]["valid_time_utc"], "source_mode": "SIMULATED",
            "grid": binfmt.lattice(doc["grid"], row0, col0, stride, *out_shape),
            "window": {"row0": row0, "col0": col0, "stride": stride, "rows": out_shape[0], "cols": out_shape[1]},
            "encoding": {"dtype": "int16", "planes": ["u", "v", "wse"], "units": ["m/s", "m/s", "m"],
                         "scale": planes.meta.get("scale", 0.01), "nodata": binfmt.FLOW_NODATA, "byte_order": "little",
                         "axes": "u eastward (+x), v northward (+y), EPSG:32644", "wse_vertical_datum": "EGM2008",
                         "wet_threshold_m": round(planes.meta.get("wet_threshold_m", 0.01), 6)}}


@router.get("/simulations/{run_id}/depth.bin", operation_id="v3GetDepthFrameBinary", responses=errors(404, 422, 503))
def get_depth_binary(run_id: str, request: Request, frame_index: int | None = Query(default=None, ge=0),
                     layer: Literal["depth_mean", "depth_p05", "depth_p95"] = Query(default="depth_mean"),
                     bbox: str | None = Query(default=None, pattern=BBOX), stride: int = Query(default=1, ge=1, le=16)):
    """Depth frame (or peak) as uint16 mm, optionally a WGS84 bbox window and/or every stride-th cell."""
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    win = binfmt.window_from_bbox(doc["grid"], _bbox(bbox))
    row0, row1, col0, col1 = win
    out_shape = (len(range(row0, row1, stride)), len(range(col0, col1, stride)))
    if out_shape[0] * out_shape[1] > binfmt.MAX_CELLS:
        raise V3Error(422, f"{out_shape[0] * out_shape[1]} cells exceed {binfmt.MAX_CELLS}; use bbox, stride or tiles.")
    cm = _depth_cm(doc, frame_index, layer)[row0:row1:stride, col0:col1:stride]
    payload = binfmt.depth_mm(cm).astype("<u2").tobytes()
    return _bin_response(request, binfmt.KIND_DEPTH, _depth_header(doc, frame_index, layer, win, stride, out_shape), payload)


@router.get("/simulations/{run_id}/flow.bin", operation_id="v3GetFlowFrameBinary", responses=errors(404, 422, 503))
def get_flow_binary(run_id: str, request: Request, frame_index: int = Query(ge=0),
                    bbox: str | None = Query(default=None, pattern=BBOX), stride: int = Query(default=1, ge=1, le=16)):
    """Flow frame as three int16 planes (u, v, wse at 0.01), optionally windowed/strided."""
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    planes = _flow_planes(doc)
    win = binfmt.window_from_bbox(doc["grid"], _bbox(bbox))
    row0, row1, col0, col1 = win
    out_shape = (len(range(row0, row1, stride)), len(range(col0, col1, stride)))
    if out_shape[0] * out_shape[1] > binfmt.MAX_CELLS:
        raise V3Error(422, f"{out_shape[0] * out_shape[1]} cells exceed {binfmt.MAX_CELLS}; use bbox, stride or tiles.")
    data = planes.window(frame_index, row0, row1, col0, col1, stride).astype("<i2").tobytes()
    return _bin_response(request, binfmt.KIND_FLOW, _flow_header(doc, frame_index, win, stride, out_shape, planes), data)


def _tile(doc: dict, level: int, ty: int, tx: int):
    if not 0 <= level <= binfmt.MAX_LEVEL:
        raise V3Error(422, f"level must be 0..{binfmt.MAX_LEVEL}")
    win = binfmt.tile_window(doc["grid"], level, ty, tx)
    if win is None:
        raise V3Error(404, "Tile is outside the run grid.")
    return win


@router.get("/simulations/{run_id}/depth-tiles/{level}/{ty}/{tx}", operation_id="v3GetDepthTile",
            responses={204: {"description": "All cells dry or outside the domain (no body)."}, **errors(404, 422, 503)})
def get_depth_tile(run_id: str, level: int, ty: int, tx: int, request: Request,
                   frame_index: int | None = Query(default=None, ge=0),
                   layer: Literal["depth_mean", "depth_p05", "depth_p95"] = Query(default="depth_mean")):
    """Cell-aligned 256x256 depth tile at stride 2**level (TGV3 uint16 mm); 204 when nothing is wet."""
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    row0, row1, col0, col1, stride = _tile(doc, level, ty, tx)
    cm = _depth_cm(doc, frame_index, layer)[row0:row1:stride, col0:col1:stride]
    if not np.any((cm > 0) & (cm != binfmt.NODATA_CM)):
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    header = _depth_header(doc, frame_index, layer, (row0, row1, col0, col1), stride, cm.shape)
    header["tile"] = {"level": level, "ty": ty, "tx": tx, "size": binfmt.TILE}
    return _bin_response(request, binfmt.KIND_DEPTH, header, binfmt.depth_mm(cm).astype("<u2").tobytes())


@router.get("/simulations/{run_id}/flow-tiles/{level}/{ty}/{tx}", operation_id="v3GetFlowTile",
            responses={204: {"description": "No wet cells in the tile (no body)."}, **errors(404, 422, 503)})
def get_flow_tile(run_id: str, level: int, ty: int, tx: int, request: Request, frame_index: int = Query(ge=0)):
    """Cell-aligned 256x256 flow tile (TGV3 int16 u, v, wse); 204 when no cell is wet."""
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    row0, row1, col0, col1, stride = _tile(doc, level, ty, tx)
    planes = _flow_planes(doc)
    data = planes.window(frame_index, row0, row1, col0, col1, stride)
    if not np.any(data[2] != binfmt.FLOW_NODATA):  # wse is missing wherever the cell is dry or outside
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    header = _flow_header(doc, frame_index, (row0, row1, col0, col1), stride, data.shape[1:], planes)
    header["tile"] = {"level": level, "ty": ty, "tx": tx, "size": binfmt.TILE}
    return _bin_response(request, binfmt.KIND_FLOW, header, data.astype("<i2").tobytes())


@router.get("/simulations/{run_id}/tiles", operation_id="v3GetTileIndex", responses=errors(404, 422, 503))
def get_tile_index(run_id: str, response: Response, frame_index: int | None = Query(default=None, ge=0),
                   layer: Literal["depth_mean", "depth_p05", "depth_p95"] = Query(default="depth_mean")) -> dict:
    """Tile pyramid of a run and, per level, the tiles that hold wet cells in this frame (or the peak)."""
    _no_store(response)
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    cm = _depth_cm(doc, frame_index, layer)
    wet = (cm > 0) & (cm != binfmt.NODATA_CM)
    levels = []
    for level in range(binfmt.MAX_LEVEL + 1):
        n_ty, n_tx = binfmt.tile_counts(doc["grid"], level)
        span = binfmt.TILE * 2 ** level
        padded = np.zeros((n_ty * span, n_tx * span), bool)
        padded[: wet.shape[0], : wet.shape[1]] = wet
        any_wet = padded.reshape(n_ty, span, n_tx, span).any(axis=(1, 3))
        levels.append({"level": level, "stride": 2 ** level, "cell_size_m": float(doc["grid"]["cell_size_m"]) * 2 ** level,
                       "tiles_y": n_ty, "tiles_x": n_tx,
                       "wet_tiles": [[int(y), int(x)] for y, x in zip(*np.nonzero(any_wet))]})
    return {"run_id": run_id, "frame_index": frame_index, "layer": layer, "grid": doc["grid"], "tile_size": binfmt.TILE,
            "format": "TGV3", "depth_url": f"/v3/simulations/{run_id}/depth-tiles/{{level}}/{{ty}}/{{tx}}",
            "flow_url": f"/v3/simulations/{run_id}/flow-tiles/{{level}}/{{ty}}/{{tx}}", "levels": levels,
            "source_mode": "SIMULATED"}


@router.get("/simulations/{run_id}/buildings", operation_id="v3GetBuildingDepths", responses=errors(400, 404, 422, 503))
def get_buildings(run_id: str, response: Response, frame_index: int | None = Query(default=None, ge=0),
                  bbox: str | None = Query(default=None, pattern=BBOX), cursor: str | None = Query(default=None),
                  limit: int = Query(default=1000, ge=1, le=5000), min_depth_m: float | None = Query(default=None, ge=0)) -> dict:
    _no_store(response)
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    box, start = _bbox(bbox), _cursor(cursor)
    grid, product = _grid_doc(doc), _product()
    depth, when = DERIVED.get(("bdepth", run_id, frame_index), lambda: analysis.building_depths(grid, product, _frames(doc), frame_index))
    b = product.buildings
    mask = analysis.bbox_filter(b["lon"], b["lat"], box)
    if min_depth_m is not None:
        mask &= np.nan_to_num(depth, nan=-1.0) >= min_depth_m
    idx = np.flatnonzero(mask)
    page = idx[start:start + limit]
    times = _times(doc)
    ward_ids = grid.ward_at(grid.building_cell(product)[page]) if page.size else []
    rows = []
    for i, ward in zip(page, ward_ids):
        d = depth[i]
        known = bool(np.isfinite(d))
        rows.append({
            "building_id": f"b:{int(b['fid'][i])}",
            "centroid": {"lon": round(float(b["lon"][i]), 6), "lat": round(float(b["lat"][i]), 6)},
            "ward_id": ward, "height_m": round(float(b["height_m"][i]), 1),
            "height_source": analysis.HEIGHT_SOURCES[int(b["height_source"][i])],
            "max_depth_m": round(max(float(d), 0.0), 2) if known else None,
            "time_of_max_utc": times[int(when[i])] if known and when[i] >= 0 and d > 0 else None,
            "depth_class": analysis.depth_class(float(d) if known else None),
        })
    return {"run_id": run_id, "frame_index": frame_index, "count": len(rows), "total": int(idx.size), "buildings": rows,
            "next_cursor": str(start + limit) if start + limit < idx.size else None}


def _ward_rows(doc: dict, frame_index: int | None) -> list[dict]:
    """Per-ward summary from an installed A25 ward_id grid (cells -> ward)."""
    grid, product = _grid_doc(doc), _product()
    ward_grid = grid.arrays["ward_id"].astype(np.int64)
    names = static.ward_names(grid)
    peak, _ = analysis.peak_until(_frames(doc), frame_index)
    cell_km2 = (grid.cell_size_m / 1000.0) ** 2
    pop = np.nan_to_num(grid.arrays["population"], nan=0.0)
    seg_cell = grid.seg_cell(product)
    seg_state, *_ = analysis.segment_states(product, peak, config.DEFAULT_BLOCK_THRESHOLD_M, seg_cell)
    roads = product.roads
    seg_ward = np.where(seg_cell >= 0, ward_grid.ravel()[np.clip(seg_cell, 0, None)], 0)
    bcells = grid.building_cell(product)
    bward = np.where(bcells >= 0, ward_grid.ravel()[np.clip(bcells, 0, None)], 0)
    bdepth = np.where(bcells >= 0, peak.ravel()[np.clip(bcells, 0, None)], np.nan)
    # One vectorised pass per quantity (B59): a 30 m citywide grid has ~2.4 M cells, too many for a per-ward mask loop.
    n = int(max(names) if names else 0) + 1
    w = ward_grid.ravel()
    flat = peak.ravel()
    valid = grid.active.ravel() & np.isfinite(flat) & (w > 0) & (w < n)
    wv, dv = w[valid], flat[valid]
    wet = dv >= config.FLOOD_THRESHOLD_M
    known = np.bincount(wv, minlength=n)
    flooded_n = np.bincount(wv, weights=wet, minlength=n)
    flooded_sum = np.bincount(wv, weights=np.where(wet, dv, 0.0), minlength=n)
    max_d = np.full(n, -np.inf)
    np.maximum.at(max_d, wv, dv)
    pop_flat = pop.ravel()[valid]
    pop_exposed = np.bincount(wv, weights=np.where(wet, pop_flat, 0.0), minlength=n)
    sw_ok = (seg_ward > 0) & (seg_ward < n) & (seg_state == analysis.STATE_BLOCKED)
    blocked_m = np.bincount(seg_ward[sw_ok].astype(np.int64), weights=roads["seg_length_m"][sw_ok], minlength=n)
    bw_ok = (bward > 0) & (bward < n) & (np.nan_to_num(bdepth, nan=-1.0) >= config.FLOOD_THRESHOLD_M)
    buildings = np.bincount(bward[bw_ok].astype(np.int64), minlength=n)
    rows = []
    for ward_id, (name, zone) in sorted(names.items()):
        k = int(known[ward_id])
        frac = float(flooded_n[ward_id] / k) if k else None
        mx = float(max_d[ward_id]) if k else None
        rows.append({"ward_id": ward_id, "ward_name": name, "zone": zone,
                     "max_depth_m": analysis.r2(max(mx, 0.0)) if mx is not None else None,
                     "mean_flooded_depth_m": analysis.r2(flooded_sum[ward_id] / flooded_n[ward_id]) if flooded_n[ward_id]
                     else (0.0 if k else None),
                     "flooded_area_km2": analysis.r2(flooded_n[ward_id] * cell_km2) if k else None,
                     "flooded_fraction": analysis.r2(frac), "buildings_affected": int(buildings[ward_id]),
                     "population_exposed": int(round(float(pop_exposed[ward_id]))),
                     "roads_blocked_km": analysis.r2(blocked_m[ward_id] / 1000), "shelters_reachable": None,
                     "risk_level": analysis.risk_level(mx, frac)})
    rows.sort(key=lambda r: (-["low", "moderate", "high", "severe"].index(r["risk_level"]), -(r["max_depth_m"] or 0)))
    return rows


@router.get("/simulations/{run_id}/wards", operation_id="v3GetWardSummaries", responses=errors(404, 422, 503))
def get_wards(run_id: str, response: Response, frame_index: int | None = Query(default=None, ge=0)) -> dict:
    _no_store(response)
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    if not static.wards_available():
        raise V3Error(503, "GCC ward boundaries are not installed yet (A25 pending).")
    return {"run_id": run_id, "frame_index": frame_index, "source_mode": "SIMULATED", "wards": _ward_rows(doc, frame_index)}


@router.get("/simulations/{run_id}/roads", operation_id="v3GetRoadStates", responses=errors(404, 422, 503))
def get_roads(run_id: str, response: Response, frame_index: int | None = Query(default=None, ge=0),
              bbox: str | None = Query(default=None, pattern=BBOX),
              blocked_depth_threshold_m: float = Query(default=0.3, ge=0.1, le=1.0)) -> dict:
    _no_store(response)
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    box = _bbox(bbox)
    product, grid = _product(), _grid_doc(doc)
    roads = product.roads
    state, speed, depth, reason = analysis.segment_states(product, _depth(doc, frame_index), blocked_depth_threshold_m,
                                                          grid.seg_cell(product))
    idx = np.flatnonzero(analysis.bbox_filter(roads["seg_mid_lon"], roads["seg_mid_lat"], box))
    priority = np.array([2, 0, 1])[state[idx]]  # blocked first, then unknown, then passable
    idx = idx[np.argsort(priority, kind="stable")][:MAX_ROAD_FEATURES]
    names = roads["highway_names"]
    features = []
    for i in idx:
        d = depth[i]
        features.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": analysis.segment_coords(product, int(i))},
                         "properties": {"edge_id": f"e:{int(i)}", "state": analysis.STATE_NAMES[int(state[i])],
                                        "unknown_reason": reason[i] if state[i] == analysis.STATE_UNKNOWN else None,
                                        "depth_m": round(max(float(d), 0.0), 2) if math.isfinite(d) else None,
                                        "speed_factor": round(float(speed[i]), 2) if math.isfinite(speed[i]) else None,
                                        "road_class": str(names[roads["seg_highway"][i]])}})
    return {"type": "FeatureCollection", "run_id": run_id, "frame_index": frame_index, "features": features}


@router.get("/simulations/{run_id}/shelters", operation_id="v3GetShelterReport", responses=errors(404, 422, 503))
def get_shelters(run_id: str, response: Response, frame_index: int | None = Query(default=None, ge=0),
                 capacity_factor: float = Query(default=1.0)) -> dict:
    _no_store(response)
    if capacity_factor not in (0.5, 1.0, 2.0):
        raise V3Error(422, "capacity_factor must be one of 0.5, 1.0, 2.0")
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    shelters, totals = _shelters(doc, frame_index, float(capacity_factor))
    return {"run_id": run_id, "frame_index": frame_index, "source_mode": "SIMULATED", "capacity_factor": float(capacity_factor),
            "shelters": shelters, "totals": totals}


@router.get("/simulations/{run_id}/incidents", operation_id="v3GetIncidents", responses=errors(404, 422, 503))
def get_incidents(run_id: str, response: Response, frame_index: int | None = Query(default=None, ge=0),
                  min_severity: Literal["info", "watch", "warning", "critical"] = Query(default="watch")) -> dict:
    _no_store(response)
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    floor = analysis.SEVERITY_ORDER.index(min_severity)
    items = [i for i in _incidents(doc, frame_index) if analysis.SEVERITY_ORDER.index(i["severity"]) >= floor]
    return {"run_id": run_id, "source_mode": "SIMULATED", "incidents": items}


@router.get("/simulations/{run_id}/emergency-plan", operation_id="v3GetEmergencyPlan", responses=errors(404, 422, 503))
def get_emergency_plan(run_id: str, response: Response, frame_index: int | None = Query(default=None, ge=0)) -> dict:
    _no_store(response)
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    resource_set = resources.get()
    items = [i for i in _incidents(doc, frame_index) if i["severity"] in ("warning", "critical")]
    assignments, unassigned = DERIVED.get(
        ("plan", run_id, frame_index, resource_set["version"]),
        lambda: analysis.emergency_plan(_router(doc, frame_index, "emergency_vehicle"), items, resource_set["resources"]))
    return {"run_id": run_id, "frame_index": frame_index, "source_mode": "SIMULATED",
            "resource_set_version": resource_set["version"], "assignments": assignments, "unassigned_incidents": unassigned}


@router.get("/simulations/{run_id}/comparison", operation_id="v3GetComparison", responses=errors(400, 404, 503))
def get_comparison(run_id: str, response: Response, baseline_run_id: str | None = Query(default=None)) -> dict:
    _no_store(response)
    doc = _run(run_id)
    modifiers = doc["request"].get("what_if")
    base_id = baseline_run_id or (modifiers or {}).get("base_run_id")
    if not base_id:
        raise V3Error(400, "baseline_run_id is required for a run that is not a what-if run.")
    base = _run(base_id)
    if base["grid"] != doc["grid"]:
        raise V3Error(400, "Runs use different grids and cannot be compared.")
    delta = {}
    for key in ("max_depth_m", "flooded_area_km2", "buildings_affected", "population_exposed", "roads_blocked_km", "wards_affected"):
        a, b = doc["summary"].get(key), base["summary"].get(key)
        delta[key] = None if a is None or b is None else (a - b if isinstance(a, int) and isinstance(b, int) else analysis.r2(a - b))
    delta["peak_time_utc"] = doc["summary"].get("peak_time_utc")
    ward_changes = []
    if static.wards_available():
        before = {w["ward_id"]: w for w in _ward_rows(base, None)}
        for w in _ward_rows(doc, None):
            b = before.get(w["ward_id"])
            if b:
                change = None if w["max_depth_m"] is None or b["max_depth_m"] is None else analysis.r2(w["max_depth_m"] - b["max_depth_m"])
                ward_changes.append({"ward_id": w["ward_id"], "max_depth_change_m": change,
                                     "risk_level_before": b["risk_level"], "risk_level_after": w["risk_level"]})
    out = {"run_id": run_id, "baseline_run_id": base_id, "delta": delta, "ward_changes": ward_changes}
    if modifiers:
        out["modifiers"] = modifiers
    return out


# ------------------------------------------------------------------------------------------------ routes
def warm_routing() -> dict:
    """B100: build each profile's shared graph, its (from, to) groups and the dry-baseline router at startup, so the
    first route request after a restart does not pay for them. Failures are logged, never raised."""
    import logging
    import time
    done = {}
    try:
        product = _product()
        for profile in ("emergency_vehicle", "car", "walk"):
            t0 = time.perf_counter()
            analysis._groups(analysis._graph_base(product, profile))
            dry = ROUTERS.get(("dry", profile), lambda p=profile: analysis.Router(product, None, config.DEFAULT_BLOCK_THRESHOLD_M, p))
            dry._matrix("dry_baseline")
            done[profile] = round(time.perf_counter() - t0, 2)
        logging.getLogger("twinguard.v3").info("routing warmed: %s", done)
    except Exception:  # noqa: BLE001
        logging.getLogger("twinguard.v3").exception("routing warm-up failed")
    return done


@router.post("/routes", operation_id="v3SearchRoute", responses=errors(400, 404, 422, 503))
def search_route(body: RouteSearchRequest, response: Response) -> dict:
    _no_store(response)
    doc = _run(body.run_id)
    frame_index = _frame_index(doc, body.frame_index)
    product = _product()
    flood = _router(doc, frame_index, body.profile, body.blocked_depth_threshold_m)
    dry = ROUTERS.get(("dry", body.profile), lambda: analysis.Router(product, None, body.blocked_depth_threshold_m, body.profile))
    src, d_src = flood.snap(body.origin.lon, body.origin.lat)
    dst, d_dst = flood.snap(body.destination.lon, body.destination.lat)
    base = {"run_id": body.run_id, "frame_index": frame_index, "source_mode": "SIMULATED"}
    if d_src > analysis.SNAP_LIMIT_M or not flood.node_has_open_arc(src):
        return {**base, "status": "origin_unreachable", "routes": [], "dry_baseline": None}
    if d_dst > analysis.SNAP_LIMIT_M or not flood.node_has_open_arc(dst):
        return {**base, "status": "destination_unreachable", "routes": [], "dry_baseline": None}
    policies = [body.policy] + [p for p in ("avoid_blocked", "avoid_blocked_and_unknown", "shortest_dry") if p != body.policy]
    rkey = (body.run_id, frame_index, body.blocked_depth_threshold_m, body.profile)
    # B100: route options per (router, origin node, destination node, policy); the dry baseline does not depend on the run
    routes = [ROUTE_RESULTS.get(("flood", *rkey, p, src, dst), lambda p=p: flood.option(p, flood.shortest(p, src, dst)))
              for p in policies]
    dry_path = ROUTE_RESULTS.get(("dry", body.profile, src, dst), lambda: dry.shortest("dry_baseline", src, dst))
    dry_option = None
    if dry_path is not None:
        dry_option = ROUTE_RESULTS.get(("dry_option", *rkey, src, dst),  # the baseline path rated on this run's road states
                                       lambda: flood.option("dry_baseline", dry_path, status_override="ASSESSED_PASSABLE"))
    status = "found" if routes[0]["route_status"] != "NO_ROUTE" else "no_route"
    return {**base, "status": status, "routes": routes, "dry_baseline": dry_option}


# ------------------------------------------------------------------------------------------------ resources
@router.get("/scenario-resources", operation_id="v3GetScenarioResources")
def get_resources(response: Response) -> dict:
    _no_store(response)
    return resources.get()


@router.put("/scenario-resources", operation_id="v3PutScenarioResources", responses=errors(400, 409, 422, 503))
def put_resources(body: ResourceSet, response: Response) -> dict:
    _no_store(response)
    try:
        return resources.put(body.version, [r.model_dump(mode="json", exclude_none=True) for r in body.resources])
    except resources.VersionConflict:
        raise V3Error(409, "Resource set version changed; GET the current version and retry.") from None
    except OSError:
        raise V3Error(503, "Resource store is not writable.") from None


# ------------------------------------------------------------------------------------------------ static layers
# ------------------------------------------------------------------------------------------------ live (B51, CR-021)
BADGES = {"LIVE_FORECAST": "LIVE FORECAST", "REPLAY": "REPLAY", "WHAT_IF": "WHAT-IF"}


def _live_error(status: int, detail: str, retry_after_s: int | None = None) -> V3Error:
    return V3Error(status, f"{detail} ({live.DISCLAIMER})", retry_after_s)


@router.get("/live/status", operation_id="v3GetLiveStatus")
def get_live_status(response: Response) -> dict:
    _no_store(response)
    return live.SCHEDULER.status()


@router.get("/live/latest", operation_id="v3GetLiveLatest", responses=errors(404, 503))
def get_live_latest(response: Response) -> dict:
    _no_store(response)
    if not live.enabled():
        raise _live_error(503, "Live mode is disabled")
    latest = live.SCHEDULER.latest()
    if latest is None:
        raise _live_error(404, "No live forecast run has completed yet")
    return latest


@router.post("/live/refresh", status_code=202, operation_id="v3RefreshLive", responses=errors(429, 503))
def post_live_refresh(response: Response) -> dict:
    _no_store(response)
    try:
        return live.SCHEDULER.refresh()
    except live.LiveRateLimited as error:
        raise _live_error(429, "Manual refresh is allowed once per 600 s", error.retry_after_s) from None
    except live.LiveUnavailable as error:
        raise _live_error(503, str(error)) from None


# ------------------------------------------------------------------------------------------------ A31 display mask (B61)
MASK_CLASSES = {"0": "plausible_flood", "1": "water_body", "2": "channel", "3": "quarry", "4": "dem_artefact", "255": "outside"}
MASK_RULES = {"0": "draw_depth", "1": "water_feature", "2": "water_feature", "3": "hide", "4": "show_if_depth_ge_1m_hatched",
              "depth_colour_cap_m": 3}
MASK_SOURCE = {"v1": {"task": "A31", "commit": "0e2e241"}, "v2": {"task": "A32", "commit": "57e6151"}}


def _display_mask(cell_m: int, grid_version: str = "v1") -> tuple[np.ndarray, dict, dict]:
    """(cell_class [rows, cols] uint8, grid spec, source) of the A31 mask; declared before /static/{layer} so it wins."""
    if cell_m != 30:
        raise V3Error(404, "No display mask for this grid (only the citywide 30 m grid has one).")
    path = config.display_mask_path(grid_version)
    try:
        grid = _grid({"resolution": "citywide", "cell_m": 30, "grid_version": grid_version}, "a25")
    except V3Error:
        raise V3Error(503, "The citywide 30 m grid is not installed, so the display mask cannot be placed.") from None
    if not path.exists():
        raise V3Error(503, f"Display mask for grid {grid_version} is not installed.")

    def load():
        import hashlib
        raw = path.read_bytes()
        with np.load(path, allow_pickle=False) as z:
            cls = np.ascontiguousarray(z["cell_class"], dtype=np.uint8)
        return cls, hashlib.sha256(raw).hexdigest()

    try:
        cls, sha = static._cached(("display_mask", str(path), static._stamp(path)), load)
    except (OSError, KeyError, ValueError):
        raise V3Error(503, "A31 display mask is unreadable.") from None
    spec = grid.grid_spec()
    if cls.shape != (int(spec["rows"]), int(spec["cols"])):
        raise V3Error(503, f"A31 display mask shape {cls.shape} does not match the 30 m grid.")
    posix = path.as_posix()
    file = posix[posix.find("data/features/"):] if "data/features/" in posix else path.name  # same local and in Docker
    spec = {**spec, "grid_name": config.GRID_30M[grid_version], "grid_version": grid_version}
    return cls, spec, {"file": file, "sha256": sha, **MASK_SOURCE[grid_version]}


def _mask_header(spec: dict, source: dict, win, stride: int, out_shape) -> dict:
    row0, _row1, col0, _col1 = win
    return {"format": "TGV3", "kind": "mask", "layer": "a31_display_mask", "source_mode": "STATIC_REFERENCE",
            "grid": binfmt.lattice(spec, row0, col0, stride, *out_shape),
            "window": {"row0": row0, "col0": col0, "stride": stride, "rows": out_shape[0], "cols": out_shape[1]},
            "source": source, "encoding": {"dtype": "uint8", "nodata": binfmt.MASK_NODATA, "order": "row-major, north row first"},
            "grid_version": spec["grid_version"], "grid_name": spec["grid_name"],
            "classes": MASK_CLASSES, "display_rules": MASK_RULES}


@router.get("/static/display-mask.bin", operation_id="v3GetDisplayMaskBinary", responses=errors(404, 422, 503))
def get_display_mask_binary(request: Request, cell_m: int = Query(default=30),
                            grid_version: Literal["v1", "v2"] = Query(default="v1"),
                            bbox: str | None = Query(default=None, pattern=BBOX), stride: int = Query(default=1, ge=1, le=16)):
    """A31 display mask (uint8 cell_class) on the citywide 30 m grid, optionally windowed or strided."""
    cls, spec, source = _display_mask(cell_m, grid_version)
    win = binfmt.window_from_bbox(spec, _bbox(bbox))
    row0, row1, col0, col1 = win
    out = cls[row0:row1:stride, col0:col1:stride]
    if out.size > binfmt.MAX_CELLS:
        raise V3Error(422, f"{out.size} cells exceed {binfmt.MAX_CELLS}; use bbox, stride or tiles.")
    return _bin_response(request, binfmt.KIND_MASK, _mask_header(spec, source, win, stride, out.shape), out.tobytes())


@router.get("/static/display-mask-tiles/{level}/{ty}/{tx}", operation_id="v3GetDisplayMaskTile",
            responses={204: {"description": "The whole tile is outside the grid domain (all 255)."}, **errors(404, 422, 503)})
def get_display_mask_tile(level: int, ty: int, tx: int, request: Request, cell_m: int = Query(default=30),
                          grid_version: Literal["v1", "v2"] = Query(default="v1")):
    """A31 display-mask tile, cell-aligned 256x256 at stride 2**level, one-to-one with depth tiles."""
    if not 0 <= level <= binfmt.MAX_LEVEL:
        raise V3Error(422, f"level must be 0..{binfmt.MAX_LEVEL}")
    cls, spec, source = _display_mask(cell_m, grid_version)
    win = binfmt.tile_window(spec, level, ty, tx)
    if win is None:
        raise V3Error(404, "Tile is outside the grid.")
    row0, row1, col0, col1, stride = win
    out = cls[row0:row1:stride, col0:col1:stride]
    if not np.any(out != binfmt.MASK_NODATA):
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    header = _mask_header(spec, source, (row0, row1, col0, col1), stride, out.shape)
    header["tile"] = {"level": level, "ty": ty, "tx": tx, "size": binfmt.TILE}
    return _bin_response(request, binfmt.KIND_MASK, header, out.tobytes())


# ------------------------------------------------------------------------------------------------ B74 additions
# ------------------------------------------------------------------------------------------------ alerts (B91)
ALERT_RULE = Literal["ward_risk_change", "corridor_blocked", "reservoir_storage", "forecast_disagreement"]


@router.get("/alerts", operation_id="v3ListAlerts", responses=errors(400, 422))
def list_alerts(response: Response, since: str | None = Query(default=None), rule: ALERT_RULE | None = Query(default=None),
                run_id: str | None = Query(default=None, pattern=config.RUN_ID_PATTERN),
                limit: int = Query(default=50, ge=1, le=200), cursor: str | None = Query(default=None)) -> dict:
    """Generated alerts from the outbox, newest first. Every alert is model output, not an official warning."""
    from . import alerts
    _no_store(response)
    if since is not None and alerts._parse(since) is None:
        raise V3Error(422, "since must be an RFC 3339 date-time.")
    rows, nxt = alerts.list_alerts(since, rule, run_id, limit, _cursor(cursor))
    return {"alerts": rows, "next_cursor": str(nxt) if nxt is not None else None, "disclaimer": alerts.DISCLAIMER}


@router.get("/alerts/status", operation_id="v3GetAlertStatus")
def get_alert_status(response: Response) -> dict:
    """Rules, thresholds, notifier states (the webhook URL is never shown), counts and the last evaluation."""
    from . import alerts
    _no_store(response)
    return alerts.status()


# ------------------------------------------------------------------------------------------------ citizen reports (B93)
class CitizenReportCreate(BaseModel):
    """No name, phone or e-mail: extra fields are rejected."""
    model_config = ConfigDict(extra="forbid")
    lon: float = Field(ge=79.9, le=80.5)
    lat: float = Field(ge=12.7, le=13.4)
    water_level_class: Literal["no_water", "ankle", "knee", "waist", "chest_or_above"]
    observed_at: str | None = None
    note: str | None = Field(default=None, max_length=280)
    photo_base64: str | None = None


MAX_REPORT_BODY = 7 * 2**20  # a 5 MB photo is ~6.7 MB as base64


def _report_error(error) -> V3Error:
    return V3Error(error.status, str(error), int(error.retry_after_s) + 1 if error.retry_after_s else None)


@router.post("/reports", status_code=202, operation_id="v3CreateReport", responses=errors(413, 415, 422, 429))
def create_report(body: CitizenReportCreate, request: Request, response: Response) -> dict:
    """Submit a citizen flood report (CITIZEN_REPORT, unverified). It is public only after moderation."""
    from . import reports
    _no_store(response)
    if int(request.headers.get("content-length") or 0) > MAX_REPORT_BODY:
        raise V3Error(413, "Request too large.")
    try:
        return reports.create(body.model_dump(), request.client.host if request.client else "unknown")
    except reports.ReportError as error:
        raise _report_error(error) from None


@router.get("/reports", operation_id="v3ListReports", responses=errors(400, 422))
def list_reports(response: Response, bbox: str | None = Query(default=None, pattern=BBOX), since: str | None = Query(default=None),
                 limit: int = Query(default=50, ge=1, le=200), cursor: str | None = Query(default=None)) -> dict:
    """Approved citizen reports only, newest first, with the model comparison. Locations are rounded to ~100 m."""
    from . import reports
    _no_store(response)
    if since is not None and reports._parse(since) is None:
        raise V3Error(422, "since must be an RFC 3339 date-time with a timezone.")
    rows, nxt = reports.list_public(_bbox(bbox), since, limit, _cursor(cursor))
    return {"reports": rows, "next_cursor": str(nxt) if nxt is not None else None, "disclaimer": reports.DISCLAIMER}


@router.get("/reports/{report_id}/photo.jpg", operation_id="v3GetReportPhoto", responses=errors(404))
def get_report_photo(report_id: str):
    """The cleaned photo (metadata removed) of an approved report."""
    from . import reports
    if not re.match(r"^rpt-[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}$", report_id):
        raise V3Error(404, "Report not found.")
    data = reports.photo(report_id)
    if data is None:
        raise V3Error(404, "Report not found or not approved.")
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------------------------------------ forecast skill (B85)
_SKILL_CACHE: dict = {}


@router.get("/forecast-skill", operation_id="v3GetForecastSkill", responses=errors(422, 503))
def get_forecast_skill(response: Response, reference: Literal["imerg", "era5"] = Query(default="imerg")) -> dict:
    """Past live cycles' 72 h model totals against IMERG (satellite) or cached ERA5 (reanalysis). Small sample; not a
    validated skill score. Never calls an upstream service (ERA5 windows are fetched by the CLI)."""
    from . import skill
    _no_store(response)
    key = (reference, datetime.now(timezone.utc).strftime("%Y%m%d%H"))  # recomputed at most hourly
    if key not in _SKILL_CACHE:
        try:
            _SKILL_CACHE.clear()
            _SKILL_CACHE[key] = skill.table(reference)
        except (OSError, KeyError, ValueError) as error:
            raise V3Error(503, f"Forecast skill is unavailable ({type(error).__name__}).") from None
    return _SKILL_CACHE[key]


# ------------------------------------------------------------------------------------------------ citywide roads (B81, R1)
def _road_network():
    try:
        return roads_city.network()
    except (roads_city.Unavailable, OSError, KeyError, ValueError):
        raise V3Error(503, "The citywide road network (A37) is not installed.") from None


@router.get("/static/road-network", operation_id="v3GetRoadNetwork", responses=errors(503))
def get_road_network(response: Response) -> dict:
    """RoadNetworkInfo of the A37 citywide drivable network; edge order = roads.bin order."""
    info = _road_network().info()
    response.headers["Cache-Control"] = "public, max-age=3600"
    return info


@router.get("/static/road-tiles/{z}/{x}/{y}.pbf", operation_id="v3GetRoadTile",
            responses={204: {"description": "No roads in this tile"}, **errors(404)})
def get_road_tile(z: int, x: int, y: int):
    """A37 MVT tile as stored (layer 'roads', feature id = edge_index). 204 when the tile has no roads."""
    net = _road_network()
    path, in_range = roads_city.tile_path(z, x, y)
    if not in_range:
        raise V3Error(404, "Tile outside the road network's zoom range or tile lattice.")
    cache = {"Cache-Control": "public, max-age=86400, immutable", "ETag": f'"{net.version}-{z}-{x}-{y}"'}
    if path is None:
        return Response(status_code=204, headers=cache)
    return Response(content=path.read_bytes(), media_type="application/vnd.mapbox-vector-tile", headers=cache)


@router.get("/simulations/{run_id}/roads.bin", operation_id="v3GetRoadStatesBinary", responses=errors(404, 422, 503))
def get_road_states_binary(run_id: str, request: Request, frame_index: int | None = Query(default=None, ge=0),
                           blocked_depth_threshold_m: float = Query(default=0.3, ge=0.1, le=1.0)):
    """State and depth of every citywide edge at one frame (peak when frame_index is omitted), TGR1."""
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    net = _road_network()
    depth = _depth(doc, frame_index)  # 503 when the frames were removed (frames_available=false)
    product, grid = _product(), _grid_doc(doc)
    try:
        state, cm, counts = roads_city.edge_states(product, grid, depth, blocked_depth_threshold_m)
    except roads_city.Unavailable as error:
        raise V3Error(503, str(error)) from None
    header = {"format": "TGR1", "network_version": net.version, "edge_count": net.edge_count, "run_id": run_id,
              "frame_index": frame_index,
              "valid_time_utc": doc["frames"][frame_index]["valid_time_utc"] if frame_index is not None else None,
              "blocked_depth_threshold_m": blocked_depth_threshold_m, "states": roads_city.STATES,
              "grid_name": grid.directory.name, "counts": counts, "depth_nodata": roads_city.DEPTH_NULL,
              "source_mode": "SIMULATED"}
    raw = roads_city.pack(header, state, cm)
    body, extra = binfmt.maybe_gzip(request.headers.get("accept-encoding", ""), raw)
    return Response(content=body, media_type="application/octet-stream",
                    headers={"Cache-Control": "no-store", "Vary": "Accept-Encoding", **extra})


@router.get("/simulations/{run_id}/wards/{ward_id}/series", operation_id="v3GetWardSeries", responses=errors(404, 503))
def get_ward_series(run_id: str, ward_id: int, response: Response) -> dict:
    """Per-frame max depth, mean flooded depth and flooded area of one ward (same rules as GET .../wards)."""
    _no_store(response)
    doc = _run(run_id)
    grid = _grid_doc(doc)
    if "ward_id" not in grid.arrays or not static.wards_available():
        raise V3Error(503, "Ward boundaries are not installed for this grid.")
    names = static.ward_names(grid)
    if ward_id not in names:
        raise V3Error(404, "Ward not found.")
    n = int(max(names)) + 1
    series = DERIVED.get(("ward_series", run_id), lambda: analysis.ward_series(grid, _frames(doc), n))

    def col(key, digits):
        return [None if not np.isfinite(v) else round(float(v), digits) for v in series[key][ward_id]]
    return {"run_id": run_id, "ward_id": ward_id, "ward_name": names[ward_id][0], "cell_size_m": grid.cell_size_m,
            "flood_threshold_m": config.FLOOD_THRESHOLD_M, "valid_time_utc": _times(doc),
            "max_depth_m": col("max_depth_m", 2), "mean_flooded_depth_m": col("mean_flooded_depth_m", 2),
            "flooded_area_km2": col("flooded_area_km2", 4), "source_mode": "SIMULATED"}


@router.get("/simulations/{run_id}/evacuation", operation_id="v3GetEvacuationPlan", responses=errors(404, 422, 503))
def get_evacuation(run_id: str, response: Response, frame_index: int | None = Query(default=None, ge=0),
                   ward_id: int | None = Query(default=None), threshold_m: float = Query(default=0.5, ge=0.15, le=2.0),
                   capacity_factor: float = Query(default=1.0)) -> dict:
    """Decision support: people to move per ward and greedy shelter targets with walking travel times (ASSUMPTION)."""
    _no_store(response)
    if capacity_factor not in (0.5, 1.0, 2.0):
        raise V3Error(422, "capacity_factor must be one of 0.5, 1.0, 2.0")
    doc = _run(run_id)
    frame_index = _frame_index(doc, frame_index)
    grid, product = _grid_doc(doc), _product()
    if "ward_id" not in grid.arrays or not static.wards_available():
        raise V3Error(503, "Ward boundaries are not installed for this grid.")
    names = static.ward_names(grid)
    if ward_id is not None and ward_id not in names:
        raise V3Error(404, "Ward not found.")
    wards, totals = DERIVED.get(
        ("evac", run_id, frame_index, float(threshold_m), float(capacity_factor), ward_id),
        lambda: analysis.evacuation_plan(grid, product, _depth(doc, frame_index), _router(doc, frame_index, "walk"),
                                         float(threshold_m), float(capacity_factor), names, ward_id))
    return {"run_id": run_id, "frame_index": frame_index, "threshold_m": float(threshold_m),
            "capacity_factor": capacity_factor if capacity_factor != 1.0 else 1, "wards": wards, "totals": totals,
            "source_mode": "SIMULATED",
            "basis": "ASSUMPTION: evacuation threshold, shelter capacities and walking speed are assumptions; "
                     "decision support, not an evacuation order."}


RESERVOIR_NAMES_DISPLAY = {"CHEMBARAMBAKKAM": "Chembarambakkam", "POONDI": "Poondi", "PUZHAL": "Puzhal (Red Hills)",
                           "CHOLAVARAM": "Cholavaram"}
FRL_NOTE = "not published by the snapshot source; public FRL figures conflict between gauge and MSL datums"
PROJECTED_NOTE = ("no storage trajectory is modelled (A28-RES-STORAGE-v1 applies a constant release from snapshot "
                  "storage %)")
MCFT_PER_MCM = 1.0 / 0.0283168


@router.get("/reservoirs", operation_id="v3GetReservoirs", responses=errors(503))
def get_reservoirs(response: Response) -> dict:
    """The four A28 reservoirs: CFM-DSS snapshot (PUBLISHED_SNAPSHOT) plus nominal capacity and the assumed release."""
    _no_store(response)
    try:
        from services.flood_engine import reservoir_coupling as rc
    except ImportError:
        raise V3Error(503, "Reservoir coupling (A28) is not installed.") from None
    st = live.SCHEDULER.load()
    snap = st.get("reservoir") or {}
    if not snap.get("records"):
        raise V3Error(503, "No CFM-DSS reservoir snapshot yet (read at most daily by the live cycle).")
    records = {}
    for rec in snap["records"]:
        key = rc._key(str(rec.get("reservoir_name") or ""))
        if key and (key not in records or str(rec.get("source_date")) > str(records[key].get("source_date"))):
            records[key] = rec
    releases = {}
    latest = live.SCHEDULER.latest() if live.enabled() else None
    if latest:
        coupling = live._engine_coupling(MANAGER.run_dir(latest["run_id"])) or {}
        releases = {r.get("reservoir"): r for r in coupling.get("reservoirs") or []}
    rows = []
    for key, spec in rc.RESERVOIRS.items():
        rec = records.get(key) or {}
        cap = float(spec["capacity_mcm"])
        storage = rec.get("average_storage_mcm")
        rel = releases.get(key) or {}
        rows.append({
            "reservoir_id": key, "name": RESERVOIR_NAMES_DISPLAY.get(key, key.title()), "source_date": rec.get("source_date"),
            "water_level_m": round(float(rec["water_level_m"]), 2) if rec.get("water_level_m") is not None else None,
            "storage_mcm": round(float(storage), 2) if storage is not None else None,
            "storage_pct": round(100.0 * float(storage) / cap, 1) if storage is not None and cap > 0 else None,
            "capacity_mcm": round(cap, 1), "capacity_mcft": round(cap * MCFT_PER_MCM),
            "capacity_basis": "assumption",
            "capacity_source": "A28 nominal capacity (WRD/CMWSSB published nominal values, per reservoir_coupling.py); "
                               "not an authoritative table",
            "frl_m": None, "frl_note": FRL_NOTE,
            "assumed_release_m3s": rel.get("release_m3s"), "release_basis": "ASSUMPTION",
            "rule_id": rc.RULE_ID if hasattr(rc, "RULE_ID") else "A28-RES-STORAGE-v1",
            "projected_72h": None, "projected_note": PROJECTED_NOTE})
    return {"reservoirs": rows, "source_mode": "PUBLISHED_SNAPSHOT", "fetched_at": snap.get("received_at"),
            "disclaimer": live.DISCLAIMER}


LICENCES = [  # the handbook's M7 table (docs/handbook/16_References_and_Attribution.md)
    {"source": "OpenStreetMap (Geofabrik extract)", "use": "Roads, buildings, facilities, shelters, rivers", "licence": "ODbL 1.0", "attribution": "© OpenStreetMap contributors"},
    {"source": "WorldPop", "use": "Population exposure", "licence": "CC BY 4.0", "attribution": "WorldPop"},
    {"source": "Copernicus GLO-30 DEM", "use": "Terrain (engine surface; pit-filled citywide_30m_v2)", "licence": "Copernicus DEM licence", "attribution": "© DLR e.V. 2010–2014 and © Airbus Defence and Space GmbH 2014–2018, provided under COPERNICUS by the European Union and ESA"},
    {"source": "GPM IMERG (NASA)", "use": "Event rainfall totals", "licence": "NASA open data", "attribution": "NASA GES DISC"},
    {"source": "ERA5 (Copernicus C3S)", "use": "Hourly rainfall shape", "licence": "Copernicus licence", "attribution": "Copernicus Climate Change Service"},
    {"source": "Open-Meteo", "use": "Forecast rainfall, weather panel", "licence": "CC BY 4.0 (data); free non-commercial use", "attribution": "Weather data by Open-Meteo.com"},
    {"source": "CFM-DSS public dashboard (Tamil Nadu)", "use": "Reservoir snapshot; A28 coupling input", "licence": "cited as source, no published terms", "attribution": "CFM-DSS (no endorsement)"},
    {"source": "Google Open Buildings v3 and 2.5D Temporal", "use": "Building footprints and modelled heights (3D twin)", "licence": "CC BY 4.0 / ODbL v1.0", "attribution": "Buildings: Google Open Buildings 2.5D (CC BY 4.0)"},
    {"source": "Google Earth Engine", "use": "One-time export of Open Buildings attributes", "licence": "Earth Engine terms (non-commercial Community tier)", "attribution": "Dataset attribution as above"},
    {"source": "Mapbox GL JS / Mapbox Standard", "use": "3D twin basemap and rendering", "licence": "Mapbox Terms of Service", "attribution": "© Mapbox © OpenStreetMap"},
    {"source": "Google Map Tiles / Photorealistic 3D Tiles", "use": "Satellite 3D view", "licence": "Google Maps Platform terms", "attribution": "Google logo and attribution (on map)"},
    {"source": "CesiumJS / Cesium ion", "use": "Satellite 3D engine and terrain", "licence": "Apache-2.0; Cesium ion terms", "attribution": "Cesium credit (on map)"},
]


@router.get("/system", operation_id="v3GetSystemInfo")
def get_system(response: Response) -> dict:
    """Facts about the running system: weather-call budget, per-source freshness, licences. No confidence score."""
    _no_store(response)
    status = live.SCHEDULER.status()
    srcs = status.get("sources") or {}
    sources = []
    for name, label in (("open_meteo", "Open-Meteo"), ("cfm_dss", "CFM-DSS")):
        s = srcs.get(name) or {}
        state = s.get("state") if s.get("state") in ("ok", "stale", "error", "disabled") else "unknown"
        sources.append({"source": label, "last_success_at": s.get("last_success_at"), "data_time": s.get("data_time"),
                        "state": state, "version": None})
    for label, getter in (("A25 engine bundle", lambda: _grid({"resolution": "citywide"}).version),
                          ("Product static bundle", lambda: _product().version)):
        try:
            version = getter()
            sources.append({"source": label, "last_success_at": None, "data_time": None, "state": "ok", "version": version})
        except V3Error:
            sources.append({"source": label, "last_success_at": None, "data_time": None, "state": "error", "version": None})
    latest = status.get("latest") or {}
    spread = latest.get("forecast_spread") or {}
    return {"weather_budget": {"source": "open_meteo", "calls_today": int((srcs.get("open_meteo") or {}).get("calls_today") or 0),
                               "daily_cap": live.DAILY_CALL_BUDGET},
            "sources": sources, "licences": LICENCES,
            "facts": {"live_grid_version": status.get("grid_version"), "live_cell_size_m": status.get("cell_size_m"),
                      "forecast_agreement": spread.get("agreement"),
                      "validation_status": "not validated against observed depths"},
            "storage": _storage()}


def _storage() -> dict:
    """SystemInfo.storage (B103): the run archive's size and the live retention settings, computed on read."""
    from . import archive
    try:
        size = archive.size()
    except OSError:
        size = {"runs": None, "bytes": None}
    return {"runs_archive": size, "live_retention": {"keep_last": live.KEEP_LAST, "keep_frames": live.KEEP_HEAVY}}


@router.get("/static/{layer}", operation_id="v3GetStaticLayer", responses=errors(400, 404, 422, 503))
def get_static_layer(layer: Literal["wards", "buildings", "shelters", "focus_areas", "rivers"], response: Response,
                     bbox: str | None = Query(default=None, pattern=BBOX), cursor: str | None = Query(default=None),
                     limit: int = Query(default=1000, ge=1, le=5000)) -> dict:
    _no_store(response)
    box, start = _bbox(bbox), _cursor(cursor)
    osm = "© OpenStreetMap contributors (ODbL)"
    if layer == "rivers":  # B74: built offline by services/ai-service/build_static_rivers.py
        path = config.product_static_dir() / "rivers.geojson"
        if not path.exists():
            raise V3Error(503, "rivers layer is not built yet (build_static_rivers.py).")
        collection = static._cached(("geojson", str(path), static._stamp(path)),
                                    lambda: json.loads(path.read_text(encoding="utf-8")))
        features = collection["features"]
        page = features[start:start + limit]
        return {"type": "FeatureCollection", "layer": "rivers", "source": collection.get("source"),
                "source_mode": "STATIC_REFERENCE", "attribution": collection.get("attribution"), "features": page,
                "next_cursor": str(start + limit) if start + limit < len(features) else None}
    if layer in ("wards", "focus_areas"):
        collection = static.geojson_layer(layer)
        if collection is None:
            raise V3Error(503, f"{layer} layer is not installed yet (A25 pending).")
        features = collection["features"]
        page = features[start:start + limit]
        return {"type": "FeatureCollection", "layer": layer, "source": collection.get("source", "A25"), "source_mode": "STATIC_REFERENCE",
                "attribution": collection.get("attribution", "Greater Chennai Corporation ward boundaries (A25)" if layer == "wards"
                                              else "TwinGuard focus areas (A25)"), "features": page,
                "next_cursor": str(start + limit) if start + limit < len(features) else None}
    product = _product()
    if layer == "shelters":
        items = [s for s in product.shelters if box is None or (box[0] <= s["lon"] <= box[2] and box[1] <= s["lat"] <= box[3])]
        page = items[start:start + limit]
        features = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [s["lon"], s["lat"]]},
                     "properties": {"shelter_id": s["shelter_id"], "name": s["name"], "category": s["category"],
                                    "capacity_people": s["capacity_people"], "capacity_source": s["capacity_source"]}} for s in page]
        return {"type": "FeatureCollection", "layer": layer, "source": "OSM shelters, schools and colleges (B-lane candidate set)",
                "source_mode": "STATIC_REFERENCE", "attribution": osm, "features": features,
                "next_cursor": str(start + limit) if start + limit < len(items) else None}
    b = product.buildings
    idx = np.flatnonzero(analysis.bbox_filter(b["lon"], b["lat"], box))
    page = idx[start:start + limit]
    features = []
    for i in page:
        a, z = b["ring_offsets"][i], b["ring_offsets"][i + 1]
        ring = [[round(float(x), 6), round(float(y), 6)] for x, y in zip(b["ring_lon"][a:z], b["ring_lat"][a:z])]
        features.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
                         "properties": {"building_id": f"b:{int(b['fid'][i])}", "height_m": round(float(b["height_m"][i]), 1),
                                        "height_source": analysis.HEIGHT_SOURCES[int(b["height_source"][i])], "ward_id": None}})
    return {"type": "FeatureCollection", "layer": layer, "source": "OSM building footprints (382,294)", "source_mode": "STATIC_REFERENCE",
            "attribution": osm, "features": features, "next_cursor": str(start + limit) if start + limit < idx.size else None}
