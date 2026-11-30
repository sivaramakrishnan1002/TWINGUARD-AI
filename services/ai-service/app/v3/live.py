"""Live forecast mode (OD-2026-11-10 / CR-021, B51): a 3 h cycle of Open-Meteo forecast -> engine -> latest live run.

Each cycle, under one live lock (never overlapping):
1. Fetch the A23 multi-model Open-Meteo lattice. Upstream calls are counted per UTC day and the cycle stops before
   5,000; A23's fetcher backs off once on HTTP 429.
2. Reuse the CFM-DSS reservoir snapshot if it is under 24 h old, otherwise read it once (B41 client).
3. Apply the reservoir coupling rule. Until A28 lands this is a labelled stub with zero inflow; the inflows are
   model assumptions and are never shown as observed releases.
4. Run the engine for 72 h citywide (persistent GPU worker when available, CPU fallback) as mode "live",
   run_kind LIVE_FORECAST, and publish it as the latest live run. Keep the last 16 live runs; prune only live runs; only the newest 4 keep frames/flow (B61).
On failure the last good run keeps being served and last_error is set. Every live response carries DISCLAIMER.
Results stay source_mode SIMULATED; inputs keep MODEL_FORECAST / PUBLISHED_SNAPSHOT.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import numpy as np

from . import config

log = logging.getLogger("twinguard.v3.live")
DISCLAIMER = "Model forecast — not an official warning"
CYCLE_HOURS = 3
KEEP_LAST = 16
KEEP_HEAVY = 4  # B61: only the newest 4 live runs keep frames/flow; older ones keep run document + summary
USER_PRIORITY_MAX_WAIT_S = 1800  # B61: a scheduled cycle waits up to 30 min for user-submitted runs to finish
MANUAL_MIN_INTERVAL_S = 600
DAILY_CALL_BUDGET = 5000
RESERVOIR_MAX_AGE_S = 24 * 3600
HORIZON_HOURS = 72
COUPLING_RULE_STUB = "A28-pending: zero reservoir inflow (stub, assumption)"  # engines without A28 (A06 pilot)
LIVE_REQUEST = {"mode": "live", "duration_hours": HORIZON_HOURS, "resolution": "citywide", "frame_interval_minutes": 30}


def enabled() -> bool:
    """TWINGUARD_V3_LIVE=0 disables live mode (endpoints answer 503, no scheduler)."""
    return os.environ.get("TWINGUARD_V3_LIVE", "1") != "0"


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def parse(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


SPREAD_RATIO = 3.0       # B66: models "disagree" when max/max(min, 1 mm) exceeds this ...
SPREAD_RANGE_MM = 50.0   # ... or when their 72 h totals differ by more than this
SPREAD_FLOOR_MM = 1.0


def forecast_spread(snapshot, valid_from: datetime, horizon_hours: int = HORIZON_HOURS) -> dict | None:
    """LiveForecastSpread (B66): 72 h totals of every fetched model, averaged over the active cells of citywide_120m with
    the engine's own map_to_grid, from the snapshot already fetched (no upstream call). None without the A25 bundle."""
    from services.flood_engine import forcing as fm

    static_npz = config.a25_root() / "citywide_120m" / "static.npz"
    if not static_npz.exists():
        return None
    with np.load(static_npz, allow_pickle=False) as z:
        lat, lon = z["cell_lat"].astype(float), z["cell_lon"].astype(float)
        active = z["active"].astype(bool)
        mask = active | z["boundary"].astype(bool)
    usable = snapshot.usable
    driving = usable[0] if usable else None
    rows, totals = [], []
    for m in snapshot.models:
        row = {"model": m.model, "label": m.label, "status": "ok" if m.status == "ok" else "excluded",
               "reason": m.reason if m.status != "ok" else None, "domain_mean_total_mm": None, "domain_max_hourly_mm": None,
               "used_by_run": driving is not None and m.model == driving.model, "hourly_mm": None, "next24_mm": None}
        if m.status == "ok":
            field = fm.map_to_grid(m, lat, lon, mask)[fm.PAST_HOURS:fm.PAST_HOURS + horizon_hours]
            hourly = np.nanmean(field[:, active], axis=1)  # domain-mean mm per hour
            total = float(np.nansum(hourly))
            row["domain_mean_total_mm"] = round(max(total, 0.0), 1)
            row["domain_max_hourly_mm"] = round(max(float(np.nanmax(hourly)) if hourly.size else 0.0, 0.0), 2)
            series = [round(max(float(v), 0.0), 3) if np.isfinite(v) else 0.0 for v in hourly]  # B74
            row["hourly_mm"] = series
            row["next24_mm"] = round(sum(series[:24]), 2)
            totals.append(row["domain_mean_total_mm"])
        rows.append(row)
    lo, hi = (min(totals), max(totals)) if totals else (None, None)
    ratio = round(hi / max(lo, SPREAD_FLOOR_MM), 2) if totals else None
    spread_range = round(hi - lo, 1) if totals else None
    disagree = bool(totals) and (ratio > SPREAD_RATIO or spread_range > SPREAD_RANGE_MM)
    return {"window_utc": [iso(valid_from), iso(valid_from + timedelta(hours=horizon_hours))], "horizon_hours": horizon_hours,
            "driving_model": driving.model if driving else None, "driving_label": driving.label if driving else None,
            "models": rows, "min_total_mm": lo, "max_total_mm": hi, "range_mm": spread_range, "ratio_max_over_min": ratio,
            "agreement": "disagree" if disagree else "agree", "source_mode": "MODEL_FORECAST",
            "fetched_at": snapshot.fetched_at, "disclaimer": DISCLAIMER}


MEMBER_CELL_M = 60          # CR-023 (B68): extra forecast-model members run at 60 m citywide
CYCLE_BUDGET_S = 30 * 60    # a cycle (headline + members) stays within 30 min; members are skipped, never the headline
MEMBER_SAFETY = 1.5         # member time estimate = headline wall time x cell-count ratio x this margin


def members_enabled() -> bool:
    """TWINGUARD_V3_LIVE_MEMBERS=0 turns the CR-023 members off (headline only)."""
    return os.environ.get("TWINGUARD_V3_LIVE_MEMBERS", "1") != "0"


def member_plan(spread: dict | None) -> list[dict]:
    """CR-023 roles from the B66 spread: driest = lowest 72 h total, median = middle of three usable models. A role that
    falls on the headline's own model is skipped (the headline already covers it)."""
    if not spread:
        return []
    usable = sorted((m for m in spread["models"] if m["status"] == "ok" and m["domain_mean_total_mm"] is not None),
                    key=lambda m: (m["domain_mean_total_mm"], m["model"] == spread.get("driving_model"), m["model"]))  # ties: headline last
    roles = []
    if usable:
        roles.append(("driest", usable[0]))
    if len(usable) >= 3:
        roles.append(("median", usable[len(usable) // 2]))
    plan = []
    for role, m in roles:
        same = m["model"] == spread.get("driving_model")
        plan.append({"role": role, "model": m["model"], "label": m.get("label"), "cell_size_m": MEMBER_CELL_M,
                     "grid_name": f"citywide_{MEMBER_CELL_M}m", "state": "skipped" if same else "queued", "run_id": None,
                     "skipped_reason": "same model as headline" if same else None,
                     "domain_mean_total_mm": m["domain_mean_total_mm"], "summary": None, "device": None})
    return plan


class LiveBusy(Exception):
    pass


class LiveRateLimited(Exception):
    def __init__(self, retry_after_s: int):
        super().__init__("manual refresh minimum interval not elapsed")
        self.retry_after_s = max(1, int(retry_after_s))


class LiveUnavailable(Exception):
    pass


def _default_forecast_fetch(bounds):
    from services.flood_engine import forcing as fm
    return fm.fetch_snapshot(bounds)  # A23 multi-model lattice; one polite retry on 429 inside


def _default_reservoir_fetch() -> dict:
    from services.trackb.connectors.tn_reservoir.client import CfmDashboardClient
    history = CfmDashboardClient(timeout_seconds=15.0).fetch_daily_history()
    doc = history.to_dict()
    dates = sorted(r["source_date"] for r in doc["records"])
    return {"received_at": doc["received_at"], "source_date": dates[-1] if dates else None, "records": doc["records"]}


def estimated_forecast_calls(bounds) -> int:
    from services.flood_engine import forcing as fm
    lat, _ = fm.lattice(bounds)
    return int(len(lat)) * len(fm.MODELS)


def _retire(run_ids: list, snapshots: list) -> None:
    """B103 (OD-2026-11-30b): live runs beyond retention, and their forecast snapshots, move to the archive (B77
    mechanism, restorable). Never deletes; a failure is logged and never affects the cycle."""
    if not run_ids and not snapshots:
        return
    try:
        from . import archive
        result = archive.move_live_runs(list(run_ids))
        archive.move_files(list(snapshots), "_live_snapshots")
        if result["moved"] or result["skipped"]:
            log.info("live retention archived %d runs (%d left in place)", len(result["moved"]), len(result["skipped"]))
    except Exception:  # noqa: BLE001
        log.exception("live retention archive failed (runs left in place)")


IMERG_REFRESH_H = 24


def imerg_refresh_enabled() -> bool:
    """B102: the in-product IMERG archive refresh (A49), on unless TWINGUARD_V3_IMERG_REFRESH=0."""
    return os.environ.get("TWINGUARD_V3_IMERG_REFRESH", "1") != "0"


def imerg_refresh_timeout_s() -> int:
    try:
        return max(60, int(os.environ.get("TWINGUARD_V3_IMERG_REFRESH_TIMEOUT_S", "900")))
    except ValueError:
        return 900


def _run_imerg_refresh(cmd: list, timeout_s: int):
    """Lane A's refresh in its own process, from the repository root (where its archive path and EE login live).
    stdout is parsed for the result line; stderr is discarded so provider messages never reach logs or responses."""
    import subprocess
    root = Path(__file__).resolve().parents[4]
    return subprocess.run(cmd, cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=timeout_s,
                          env={**os.environ, "PYTHONPATH": os.pathsep.join([str(root), os.environ.get("PYTHONPATH", "")])})


# ------------------------------------------------------------------------------------------------ external calls (B85)
LEDGER = "external_calls.jsonl"


def _ledger_path() -> Path:
    path = config.runs_dir() / "_live"
    path.mkdir(parents=True, exist_ok=True)
    return path / LEDGER


class _FileLock:
    """Cross-process lock: an exclusive marker file next to the ledger (stale after 60 s)."""

    def __init__(self, path: Path):
        self.path = path.with_suffix(".lock")

    def __enter__(self):
        for _ in range(200):
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 60:
                        self.path.unlink()
                        continue
                except OSError:
                    pass
                time.sleep(0.05)
        raise TimeoutError("external-calls ledger is locked")

    def __exit__(self, *exc):
        self.path.unlink(missing_ok=True)
        return False


def ledger_calls(source: str, day: str) -> int:
    """Upstream calls made outside the live scheduler (e.g. the B85 ERA5 CLI) for a source on a UTC day."""
    try:
        lines = _ledger_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    total = 0
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("source") == source and str(rec.get("at", ""))[:10] == day:
            total += int(rec.get("calls") or 0)
    return total


def reserve_external_calls(source: str, n: int, by: str, now: datetime | None = None) -> None:
    """Record n upstream calls by another process, refusing (ValueError) if the shared daily budget would be passed.
    Append-only, under a file lock, so the live state file is never written from outside the service."""
    now = now or datetime.now(timezone.utc)
    day = now.strftime("%Y-%m-%d")
    path = _ledger_path()
    with _FileLock(path):
        live_used = SCHEDULER._calls(SCHEDULER.load(), source, now) if source == "open_meteo" else 0  # includes the ledger
        if source == "open_meteo" and live_used + n > DAILY_CALL_BUDGET:
            raise ValueError(f"Open-Meteo daily budget: {live_used} used today + {n} > {DAILY_CALL_BUDGET}")
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": iso(now), "source": source, "calls": int(n), "by": by}) + "\n")


def _observed_so_far(doc: dict):
    """B84: IMERG observed since the forecast window started (usually unavailable for the newest cycle)."""
    try:
        from . import observed
        return observed.so_far(doc)
    except Exception:  # noqa: BLE001
        log.warning("observed rainfall unavailable")
        return None


class LiveScheduler:
    def __init__(self, clock: Callable[[], datetime] | None = None, fetch_forecast=None, fetch_reservoir=None,
                 forecast_calls: Callable[[list], int] | None = None, reservoir_calls: int = 2):
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.fetch_forecast = fetch_forecast or _default_forecast_fetch
        self.fetch_reservoir = fetch_reservoir or _default_reservoir_fetch
        self.forecast_calls = forecast_calls or estimated_forecast_calls
        self.reservoir_calls = reservoir_calls  # dashboard token page + history request
        self.lock = threading.Lock()   # the single live lock: no overlapping cycles
        self.state_lock = threading.Lock()
        self.running_run_id: str | None = None
        self.deferred_since: float | None = None  # B61: when a due cycle started waiting for user runs
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self._imerg_thread: threading.Thread | None = None
        self.imerg_runner = _run_imerg_refresh  # B102; replaced in tests

    # ------------------------------------------------------------------------------------------ state
    def _dir(self) -> Path:
        path = config.runs_dir() / "_live"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def load(self) -> dict:
        path = self._dir() / "state.json"
        for attempt in range(10):  # a concurrent save() may be replacing the file (Windows: sharing violation)
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                break  # no state yet
            except (OSError, ValueError):
                time.sleep(0.02 * (attempt + 1))
        return {"runs": [], "calls": {}, "sources": {"open_meteo": {}, "cfm_dss": {}}}

    def save(self, st: dict) -> None:
        tmp = self._dir() / "state.tmp"
        tmp.write_text(json.dumps(st), encoding="utf-8")
        for attempt in range(20):
            try:
                os.replace(tmp, self._dir() / "state.json")
                return
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        os.replace(tmp, self._dir() / "state.json")

    def _calls(self, st: dict, source: str, now: datetime) -> int:
        day = now.strftime("%Y-%m-%d")
        return int(st.get("calls", {}).get(day, {}).get(source, 0)) + ledger_calls(source, day)  # B85: + external ledger

    def _add_calls(self, st: dict, source: str, now: datetime, n: int) -> None:
        day = now.strftime("%Y-%m-%d")
        calls = {d: v for d, v in st.get("calls", {}).items() if d >= (now - timedelta(days=2)).strftime("%Y-%m-%d")}
        calls.setdefault(day, {}).setdefault(source, 0)
        calls[day][source] += int(n)
        st["calls"] = calls

    # ------------------------------------------------------------------------------------------ schedule
    def due(self, now: datetime | None = None) -> str | None:
        """Cycle kind that is due now (catch_up / scheduled), or None."""
        now = now or self.clock()
        last = parse(self.load().get("last_cycle_at"))
        if last is None or now - last >= timedelta(hours=2 * CYCLE_HOURS):
            return "catch_up"
        if now - last >= timedelta(hours=CYCLE_HOURS):
            return "scheduled"
        return None

    def next_scheduled_at(self, now: datetime | None = None) -> datetime | None:
        if not enabled():
            return None
        now = now or self.clock()
        last = parse(self.load().get("last_cycle_at"))
        return now if last is None else max(now, last + timedelta(hours=CYCLE_HOURS))

    def start(self) -> None:
        """Background loop for the AI-service process (not started in tests)."""
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="v3-live-scheduler")
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()

    def _maybe_archive(self) -> None:
        """B77 optional daily job (TWINGUARD_V3_ARCHIVE_DAILY=1, off by default): move user runs older than 7 days to
        the archive, at most once a day, between cycles. Never deletes."""
        from . import archive
        if not archive.daily_enabled() or self.lock.locked():
            return
        now = self.clock()
        with self.state_lock:
            st = self.load()
            last = parse(st.get("last_archive_at"))
            if last is not None and now - last < timedelta(hours=24):
                return
            st["last_archive_at"] = iso(now)
            self.save(st)
        try:
            moved = archive.daily(now)
            if moved:
                log.info("daily archive moved %d user runs older than %d days", len(moved), archive.USER_KEEP_DAYS)
        except Exception:  # noqa: BLE001 - housekeeping never stops the scheduler
            log.exception("daily archive failed")

    def _maybe_imerg(self, startup: bool = False) -> bool:
        """B102: run Lane A's IMERG archive refresh (A49) as a subprocess, at most once per 24 h, and at startup when
        no refresh succeeded in the last 24 h. Only while no live cycle and no simulation is running; in a background
        thread, so it never delays or fails a cycle. Returns True when a refresh was started."""
        from .runs import MANAGER
        if not imerg_refresh_enabled() or self.lock.locked() or MANAGER.running or MANAGER.queue:
            return False
        if self._imerg_thread is not None and self._imerg_thread.is_alive():
            return False
        now = self.clock()
        with self.state_lock:
            st = self.load()
            src = st.setdefault("sources", {}).setdefault("imerg", {})
            last_attempt, last_ok = parse(src.get("last_attempt_at")), parse(src.get("last_success_at"))
            if startup:
                if last_ok is not None and now - last_ok < timedelta(hours=IMERG_REFRESH_H):
                    return False
            elif last_attempt is not None and now - last_attempt < timedelta(hours=IMERG_REFRESH_H):
                return False
            src["last_attempt_at"] = iso(now)
            self.save(st)
        self._imerg_thread = threading.Thread(target=self._imerg_refresh, daemon=True, name="v3-imerg-refresh")
        self._imerg_thread.start()
        return True

    def _imerg_refresh(self) -> None:
        import subprocess
        import sys
        t0 = time.perf_counter()
        error, rec = None, {}
        try:
            proc = self.imerg_runner([sys.executable, "-m", "pipelines.a40_imerg.refresh"], imerg_refresh_timeout_s())
            lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
            if proc.returncode != 0:
                error = f"refresh exited with code {proc.returncode}"
            elif lines and lines[-1].startswith("skipped:"):
                error = None
                rec = {"skipped": "another refresh holds the A49 lock"}
            elif lines:
                rec = json.loads(lines[-1])
                if rec.get("error"):
                    error = str(rec["error"]).split(":")[0][:80]  # exception type only: never provider text
        except subprocess.TimeoutExpired:
            error = f"timed out after {imerg_refresh_timeout_s()} s"
        except Exception as exc:  # noqa: BLE001
            error = type(exc).__name__
        now = self.clock()
        with self.state_lock:
            st = self.load()
            src = st.setdefault("sources", {}).setdefault("imerg", {})
            src["last_error"] = error
            if error is None and not rec.get("skipped"):
                src["last_success_at"] = iso(now)
                src["last_appended"] = rec.get("appended")
                src["last_upgraded_days"] = len(rec.get("upgraded_days") or [])
            src["last_seconds"] = round(time.perf_counter() - t0, 1)
            self.save(st)
        if error:
            log.warning("IMERG refresh failed: %s", error)
        else:
            log.info("IMERG refresh %s (appended %s half-hours)", "skipped (locked)" if rec.get("skipped") else "done",
                     rec.get("appended"))

    def _imerg_health(self, st: dict, now: datetime) -> dict:
        """SourceHealth for the IMERG archive (B102), plus latency_h of the newest image the service can read."""
        src = (st.get("sources") or {}).get("imerg") or {}
        newest = None
        try:
            from . import observed
            for f in observed.files() + [observed._load(p) for p in sorted((observed.root() / "archive").glob("*.npz"))]:
                good = [t for t, v in zip(f["times"], f["cma"]) if t is not None and np.isfinite(v)]
                if good and (newest is None or max(good) > newest):
                    newest = max(good)
        except Exception:  # noqa: BLE001
            newest = None
        latency = round((now - (newest + timedelta(minutes=30))).total_seconds() / 3600, 1) if newest else None
        if not imerg_refresh_enabled():
            state = "disabled"
        elif src.get("last_error"):
            state = "error"
        elif src.get("last_success_at"):
            state = "ok" if now - parse(src["last_success_at"]) < timedelta(hours=2 * IMERG_REFRESH_H) else "stale"
        else:
            state = "unknown"
        return {"state": state, "refresh_policy": "daily archive refresh (A49) while idle; at startup when stale",
                "last_success_at": src.get("last_success_at"), "last_attempt_at": src.get("last_attempt_at"),
                "data_time": iso(newest) if newest else None, "last_error": src.get("last_error"), "calls_today": None,
                "latency_h": latency}

    def _defer_for_users(self, kind: str) -> bool:
        """B61: hold a scheduled/catch-up cycle while user runs are queued or running, for at most 30 min."""
        from .runs import MANAGER
        if kind == "manual":
            return False  # a user-triggered refresh is itself a user request
        if not MANAGER.user_busy():
            self.deferred_since = None
            return False
        now = time.time()
        if self.deferred_since is None:
            self.deferred_since = now
            log.info("live %s cycle deferred: user runs are queued or running", kind)
        if now - self.deferred_since < USER_PRIORITY_MAX_WAIT_S:
            return True
        log.info("live %s cycle starts after waiting %d s for user runs", kind, int(now - self.deferred_since))
        self.deferred_since = None
        return False

    def _loop(self) -> None:
        first = True
        while not self.stop_event.is_set():
            try:
                if enabled():
                    kind = self.due()
                    if kind and not self._defer_for_users(kind):
                        self.run_cycle(kind)
                    self._maybe_archive()
                    self._maybe_imerg(startup=first)
                    first = False
            except LiveBusy:
                pass
            except Exception:  # noqa: BLE001 - the loop must survive any cycle
                log.exception("live cycle crashed")
            nxt = self.next_scheduled_at()
            wait = 60.0 if nxt is None else min(60.0, max(1.0, (nxt - self.clock()).total_seconds()))
            self.stop_event.wait(wait)

    # ------------------------------------------------------------------------------------------ manual refresh
    def refresh(self, background: bool = True) -> dict:
        if not enabled():
            raise LiveUnavailable("Live mode is disabled (TWINGUARD_V3_LIVE=0).")
        now = self.clock()
        with self.state_lock:
            st = self.load()
            last = parse(st.get("last_manual_at"))
            if last and (now - last).total_seconds() < MANUAL_MIN_INTERVAL_S:
                raise LiveRateLimited(MANUAL_MIN_INTERVAL_S - (now - last).total_seconds())
            if self.lock.locked():
                return {"accepted": False, "state": "already_running", "run_id": self.running_run_id,
                        "next_allowed_at": iso(last + timedelta(seconds=MANUAL_MIN_INTERVAL_S)) if last else None,
                        "disclaimer": DISCLAIMER}
            budget = self._budget_left(st, now)
            if budget is not None:
                raise LiveUnavailable(budget)
            st["last_manual_at"] = iso(now)
            self.save(st)
        if background:
            threading.Thread(target=self._safe_cycle, args=("manual",), daemon=True, name="v3-live-manual").start()
        else:
            self._safe_cycle("manual")
        return {"accepted": True, "state": "started", "run_id": None,
                "next_allowed_at": iso(now + timedelta(seconds=MANUAL_MIN_INTERVAL_S)), "disclaimer": DISCLAIMER}

    def _safe_cycle(self, kind: str) -> None:
        try:
            self.run_cycle(kind)
        except LiveBusy:
            pass
        except Exception:  # noqa: BLE001
            log.exception("live cycle crashed")

    def _budget_left(self, st: dict, now: datetime) -> str | None:
        from . import static
        need = self.forecast_calls(static.grid("citywide").bounds_lonlat)
        used = self._calls(st, "open_meteo", now)
        if used + need >= DAILY_CALL_BUDGET:
            return f"Open-Meteo daily budget reached ({used} calls today; limit {DAILY_CALL_BUDGET}); serving the last good run."
        return None

    # ------------------------------------------------------------------------------------------ cycle
    def run_cycle(self, kind: str) -> str | None:
        """One live cycle; returns the published run_id or None. Raises LiveBusy if a cycle is running."""
        if not self.lock.acquire(blocking=False):
            raise LiveBusy()
        try:
            return self._cycle(kind)
        finally:
            self.running_run_id = None
            self.lock.release()

    def _fail(self, st: dict, now: datetime, stage: str, message: str, run_id: str | None = None) -> None:
        st["last_error"] = {"at": iso(now), "stage": stage, "message": message[:300], "run_id": run_id}
        self.save(st)
        log.warning("live cycle failed at %s: %s", stage, message)

    def _cycle(self, kind: str) -> str | None:
        from . import device, static, weather
        from .runs import MANAGER, QueueFull, TooSoon

        cycle_t0 = time.time()
        now = self.clock()
        with self.state_lock:
            st = self.load()
            st["last_cycle_at"] = iso(now)  # recorded at start: a failing cycle waits for the next slot
            st["last_cycle_kind"] = kind
            self.save(st)
        grid = static.grid("citywide")
        bounds = grid.bounds_lonlat
        sources = st.setdefault("sources", {"open_meteo": {}, "cfm_dss": {}})

        # 1 forecast grid (budgeted)
        budget = self._budget_left(st, now)
        if budget:
            sources["open_meteo"].update(last_attempt_at=iso(now), last_error="daily budget reached")
            self._fail(st, now, "fetch_forecast", budget)
            return None
        sources["open_meteo"]["last_attempt_at"] = iso(now)
        self._add_calls(st, "open_meteo", now, self.forecast_calls(bounds))
        try:
            snapshot = self.fetch_forecast(bounds)
            if not snapshot.usable:
                raise RuntimeError("no usable weather model")
        except Exception as error:  # noqa: BLE001 - credential-free message only
            sources["open_meteo"]["last_error"] = f"{type(error).__name__}"[:120]
            self._fail(st, now, "fetch_forecast", f"Open-Meteo fetch failed ({type(error).__name__})")
            return None
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        snap_path = self._dir() / f"forecast_{stamp}.npz"
        meta = weather.save_snapshot(snapshot, snap_path)
        model = snapshot.usable[0]
        valid_from = datetime.fromisoformat(model.times_utc[_past_hours()]).replace(tzinfo=timezone.utc) - timedelta(hours=1)
        sources["open_meteo"].update(last_success_at=iso(now), data_time=iso(valid_from), last_error=None)
        try:  # B66: every fetched model's 72 h total, before the snapshot is reduced to the driving model
            spread = forecast_spread(snapshot, valid_from)
        except Exception:  # noqa: BLE001 - context only; never blocks the cycle
            log.exception("forecast spread failed")
            spread = None

        # 2 reservoir snapshot (at most daily)
        reservoir = st.get("reservoir")
        age = (now - parse(reservoir["received_at"])).total_seconds() if reservoir and reservoir.get("received_at") else None
        if age is None or age >= RESERVOIR_MAX_AGE_S:
            sources["cfm_dss"]["last_attempt_at"] = iso(now)
            self._add_calls(st, "cfm_dss", now, self.reservoir_calls)
            try:
                fetched = self.fetch_reservoir()
                reservoir = {**fetched, "sha256": hashlib.sha256(json.dumps(fetched.get("records"), sort_keys=True).encode()).hexdigest()}
                st["reservoir"] = reservoir
                sources["cfm_dss"].update(last_success_at=iso(now), data_time=reservoir.get("source_date"), last_error=None)
            except Exception as error:  # noqa: BLE001 - the cycle continues with the older snapshot, if any
                sources["cfm_dss"]["last_error"] = f"{type(error).__name__}"[:120]
        self.save(st)

        # 3 coupling: the engine applies A28 (A28-RES-STORAGE-v1) to the snapshot; the A06 pilot has none (stub label).
        coupling_rule = COUPLING_RULE_STUB
        reservoir_body = {"records": reservoir["records"], "received_at": reservoir.get("received_at")} if reservoir else None

        # 4 engine run
        engine = "a25" if config.a25_enabled() else "a06"
        request = dict(LIVE_REQUEST)
        cell = _cycle_cell_m(engine)
        if cell:
            request["cell_m"] = cell
            if cell == 30:
                request["grid_version"] = config.live_grid_30m_version()  # B61: v2 adopted 2026-11-16
        identity = {"label": f"Live forecast {iso(now)}", "engine": engine, "live_cycle_at": iso(now),
                    "forcing": meta.get("forcing_sha256"),
                    "device": device.resolve(device.engine_supports_gpu())["used"] if engine == "a25" else "cpu"}
        if engine == "a25":
            from services.flood_engine import scenario as _scenario
            identity["engine_version"] = getattr(_scenario, "ENGINE_VERSION", "unknown")
        live_block = {"cycle": kind, "issued_at": snapshot.fetched_at, "forecast_valid_from": iso(valid_from),
                      "forecast_valid_to": iso(valid_from + timedelta(hours=HORIZON_HOURS)),
                      "reservoir_snapshot_received_at": (reservoir or {}).get("received_at"),
                      "reservoir_source_date": (reservoir or {}).get("source_date"),
                      "reservoir_coupling_rule": coupling_rule, "forecast_spread": spread, "disclaimer": DISCLAIMER}
        extra_inputs = [{"name": "reservoirs", "source": "cfm-dss:GetLast15daysWaterLevel", "source_mode": "PUBLISHED_SNAPSHOT",
                         "fetched_at": (reservoir or {}).get("received_at"), "sha256": (reservoir or {}).get("sha256")}] if reservoir else []
        run_id = None
        for attempt in range(3):
            try:
                doc, _state = MANAGER.submit(request, {**identity, "reservoir": (reservoir or {}).get("sha256")},
                                             {"engine": engine, "live_snapshot": str(snap_path), "live": live_block,
                                              "live_reservoir": reservoir_body, "live_run_time": iso(now)})
                run_id = doc["run_id"]
                break
            except TooSoon as error:
                time.sleep(min(error.retry_after_s, 5))
            except QueueFull:
                self._fail(st, now, "engine", "engine queue is full; serving the last good run")
                return None
        if run_id is None:
            self._fail(st, now, "engine", "could not start the live run")
            return None
        self.running_run_id = run_id
        MANAGER.annotate(run_id, live=live_block, _live_inputs=extra_inputs)
        deadline = time.time() + config.run_timeout_s() + 120
        doc = MANAGER.get(run_id)
        while doc and doc["state"] in ("queued", "running") and time.time() < deadline:
            time.sleep(1.0)
            doc = MANAGER.get(run_id)
        if not doc or doc["state"] != "completed":
            self._fail(st, now, "engine", f"live run {doc['state'] if doc else 'missing'}: {(doc or {}).get('error') or ''}".strip(), run_id)
            return None

        coupling = _engine_coupling(MANAGER.run_dir(run_id))
        if coupling:
            live_block = {**live_block, "reservoir_coupling_rule": f"{coupling.get('rule_id')} ({str(coupling.get('status', '')).split(':')[0]})"}
            MANAGER.annotate(run_id, live=live_block)

        # 5 publish + retention
        with self.state_lock:
            st = self.load()
            runs = [r for r in st.get("runs", []) if r != run_id] + [run_id]
            _retire(runs[:-KEEP_LAST], sorted(self._dir().glob("forecast_*.npz"))[:-KEEP_LAST])  # B103: archived, not deleted
            st["runs"] = runs[-KEEP_LAST:]
            for older in st["runs"][:-KEEP_HEAVY]:
                MANAGER.slim_run(older)
            st["last_good_run_id"] = run_id
            st["last_error"] = None
            self.save(st)
        try:  # B103: skill history survives retention (append-only, once per headline)
            from . import skill
            skill.record_cycle(MANAGER.get(run_id) or {"run_id": run_id})
        except Exception:  # noqa: BLE001
            log.exception("skill history failed")
        # B91 alerts on the published headline (members never trigger them); a failure never affects the cycle
        try:
            from . import alerts
            alerts.evaluate(MANAGER.get(run_id) or {"run_id": run_id})
        except Exception:  # noqa: BLE001
            log.exception("live alerts failed")
        # 6 CR-023 members (after the headline is published, so they never delay or endanger it)
        if engine == "a25" and members_enabled():
            try:
                self._members(run_id, snapshot, spread, stamp, now, live_block, reservoir_body, extra_inputs, engine,
                              identity, cycle_t0)
            except Exception:  # noqa: BLE001 - members are context; the headline stays published
                log.exception("live members failed")
        return run_id

    def _members(self, headline_id: str, snapshot, spread: dict | None, stamp: str, now: datetime, live_block: dict,
                 reservoir_body, extra_inputs: list, engine: str, identity: dict, cycle_t0: float) -> None:
        """CR-023 (B68): run the driest and median forecast models as 60 m members, one after another, within the cycle
        budget. Each member is its own live run driven by that model alone (saved from the snapshot already fetched)."""
        from services.flood_engine import forcing as fm

        from . import weather
        from .runs import MANAGER, QueueFull, TooSoon

        plan = member_plan(spread)
        if not plan:
            return
        headline = MANAGER.get(headline_id) or {}
        head_cell = int((headline.get("request") or {}).get("cell_m") or MEMBER_CELL_M)
        head_s = _wall_s(headline)
        self._update_members(headline_id, plan)
        for member in plan:
            if member["state"] != "queued":
                continue
            request = {**LIVE_REQUEST, "cell_m": MEMBER_CELL_M}
            estimate = MANAGER.estimate_s(request)
            if head_s:
                estimate = max(estimate, int(head_s * (head_cell / MEMBER_CELL_M) ** 2 * MEMBER_SAFETY))
            left = CYCLE_BUDGET_S - (time.time() - cycle_t0)
            if estimate > left:
                member.update(state="skipped", skipped_reason=f"cycle budget (needs ~{estimate} s, {max(int(left), 0)} s left)")
                self._update_members(headline_id, plan)
                continue
            model = next((m for m in snapshot.usable if m.model == member["model"]), None)
            if model is None:
                member.update(state="skipped", skipped_reason="model not in the fetched snapshot")
                self._update_members(headline_id, plan)
                continue
            path = self._dir() / f"member_{stamp}_{model.model}.npz"
            weather.save_snapshot(fm.ForcingSnapshot(fetched_at=snapshot.fetched_at, lattice_deg=snapshot.lattice_deg,
                                                     models=[model]), path)
            member_live = {**live_block, "member_of": {"headline_run_id": headline_id, "role": member["role"],
                                                       "model": model.model}}
            ident = {**identity, "label": f"Live member {member['role']} ({model.label}) {iso(now)}",
                     "forcing": model.response_sha256, "member_role": member["role"], "member_model": model.model}
            run_id = None
            for _attempt in range(3):
                try:
                    doc, _state = MANAGER.submit(request, ident, {"engine": engine, "live_snapshot": str(path), "live": member_live,
                                                                  "live_reservoir": reservoir_body, "live_run_time": iso(now)})
                    run_id = doc["run_id"]
                    break
                except TooSoon as error:
                    time.sleep(min(error.retry_after_s, 5))
                except QueueFull:
                    break
            if run_id is None:
                member.update(state="skipped", skipped_reason="engine queue full")
                self._update_members(headline_id, plan)
                continue
            self.running_run_id = run_id
            MANAGER.annotate(run_id, live=member_live, _live_inputs=extra_inputs)
            member.update(state="running", run_id=run_id)
            self._update_members(headline_id, plan)
            deadline = time.time() + config.run_timeout_s() + 120
            doc = MANAGER.get(run_id)
            while doc and doc["state"] in ("queued", "running") and time.time() < deadline:
                time.sleep(1.0)
                doc = MANAGER.get(run_id)
            if doc and doc["state"] == "completed":
                member.update(state="completed", summary=doc.get("summary"),
                              device=((doc.get("provenance") or {}).get("device") or {}).get("used"))
            else:
                member.update(state="failed", skipped_reason=f"{(doc or {}).get('state', 'missing')}: {(doc or {}).get('error') or ''}"[:200])
            self._update_members(headline_id, plan)
            with self.state_lock:  # CR-022 retention for members: pruned with their cycle, frames only for the newest cycles
                st = self.load()
                members = [r for r in st.get("member_runs", []) if r != run_id] + [run_id]
                _retire(members[:-2 * KEEP_LAST], sorted(self._dir().glob("member_*.npz"))[:-2 * KEEP_LAST])  # B103
                st["member_runs"] = members[-2 * KEEP_LAST:]
                for older in st["member_runs"][:-2 * KEEP_HEAVY]:
                    MANAGER.slim_run(older)
                self.save(st)
        self.running_run_id = None

    def _update_members(self, headline_id: str, plan: list[dict]) -> None:
        from .runs import MANAGER
        doc = MANAGER.get(headline_id)
        if doc is not None:
            MANAGER.annotate(headline_id, live={**(doc.get("live") or {}), "members": [dict(m) for m in plan]})

    # ------------------------------------------------------------------------------------------ views
    def latest(self) -> dict | None:
        from .runs import MANAGER
        st = self.load()
        run_id = st.get("last_good_run_id")
        doc = MANAGER.get(run_id) if run_id else None
        if not doc or doc["state"] != "completed":
            return None
        live = doc.get("live") or {}
        prov = doc.get("provenance") or {}
        engine_inputs = [i for i in prov.get("inputs", []) if i.get("source_mode") != "STATIC_REFERENCE"]
        has_reservoir = any(i.get("name") == "reservoir_snapshot" for i in engine_inputs)  # A28 engine reports its own
        extra = [] if has_reservoir else doc.get("_live_inputs", [])
        from .runs import utc_z
        inputs = [{**{k: i.get(k) for k in ("name", "source", "source_mode")}, "fetched_at": utc_z(i.get("fetched_at"))}
                  for i in engine_inputs + extra]
        return {"run_id": run_id, "run_kind": "LIVE_FORECAST", "state": "completed",
                "issued_at": utc_z(live.get("issued_at") or doc["created_at"]), "completed_at": doc.get("completed_at"),
                "forecast_valid_from": live.get("forecast_valid_from"), "forecast_valid_to": live.get("forecast_valid_to"),
                "horizon_hours": HORIZON_HOURS, "summary": doc.get("summary"), "inputs": inputs,
                "device": (prov.get("device") or {}).get("used"), "forecast_spread": live.get("forecast_spread"),
                "members": live.get("members"), "observed_so_far": _observed_so_far(doc),
                "disclaimer": DISCLAIMER}

    def status(self) -> dict:
        now = self.clock()
        st = self.load()
        on = enabled()
        last_manual = parse(st.get("last_manual_at"))
        manual_next = last_manual + timedelta(seconds=MANUAL_MIN_INTERVAL_S) if last_manual else None
        sources = {}
        for name, policy in (("open_meteo", "every 3 h + manual (min 600 s)"), ("cfm_dss", "at most daily")):
            src = (st.get("sources") or {}).get(name) or {}
            if not on:
                state = "disabled"
            elif src.get("last_error"):
                state = "error"
            elif src.get("last_success_at"):
                limit = RESERVOIR_MAX_AGE_S if name == "cfm_dss" else 2 * CYCLE_HOURS * 3600
                state = "ok" if (now - parse(src["last_success_at"])).total_seconds() < limit else "stale"
            else:
                state = "unknown"
            sources[name] = {"state": state, "refresh_policy": policy, "last_success_at": src.get("last_success_at"),
                             "last_attempt_at": src.get("last_attempt_at"), "data_time": src.get("data_time"),
                             "last_error": src.get("last_error"), "calls_today": self._calls(st, name, now)}
        sources["imerg"] = self._imerg_health(st, now)
        latest = self.latest() if on else None
        next_cell = _cycle_cell_m("a25") if config.a25_enabled() else None
        cell_info = ({"cell_size_m": next_cell, "cpu_fallback_cell_size_m": config.live_cpu_cell_m(),
                      "grid_version": config.live_grid_30m_version() if next_cell == 30 else None}
                     if config.a25_enabled() else {"cpu_fallback_cell_size_m": None})  # A06 pilot (600 m) has no choice
        return {"enabled": on, "cycle_hours": CYCLE_HOURS, **cell_info,
                "state": "disabled" if not on else ("running" if self.lock.locked() else "idle"),
                "running_run_id": self.running_run_id, "latest": latest, "last_good_run_id": st.get("last_good_run_id"),
                "next_scheduled_at": iso(self.next_scheduled_at(now)),
                "manual_refresh": {"min_interval_s": MANUAL_MIN_INTERVAL_S,
                                   "next_allowed_at": iso(manual_next) if manual_next and manual_next > now else None},
                "sources": sources, "last_error": st.get("last_error"),
                "retention": {"keep_last": KEEP_LAST, "stored": len(st.get("runs", []))}, "disclaimer": DISCLAIMER}


def _wall_s(doc: dict) -> float | None:
    """Wall time of a completed run (created_at -> completed_at), for the member time estimate."""
    start, end = parse((doc or {}).get("created_at")), parse((doc or {}).get("completed_at"))
    return (end - start).total_seconds() if start and end else None


def _cycle_cell_m(engine: str) -> int | None:
    """Citywide cell size of the next live cycle: TWINGUARD_V3_LIVE_CELL_M on CUDA, the CPU fallback size otherwise
    (CR-022, flipped in B62: 30 m citywide_30m_v2 on CUDA, 60 m on CPU)."""
    if engine != "a25":
        return None
    from . import device
    on_gpu = device.resolve(device.engine_supports_gpu())["used"] == "cuda"
    return config.live_cell_m() if on_gpu else config.live_cpu_cell_m()


def _engine_coupling(run_dir: Path) -> dict | None:
    try:
        return (json.loads((run_dir / "result.json").read_text(encoding="utf-8")).get("diagnostics") or {}).get("reservoir_coupling")
    except (OSError, ValueError):
        return None


def _past_hours() -> int:
    from services.flood_engine import forcing as fm
    return fm.PAST_HOURS


SCHEDULER = LiveScheduler()
