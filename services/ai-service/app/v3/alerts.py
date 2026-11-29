"""Alert rule engine with an outbox and pluggable notifiers (B91, OD-2026-11-29).

After each live headline run is published, four rules compare it with the previous state:

1. ``ward_risk_change``: a ward's peak risk level rises compared with the previous live headline.
2. ``corridor_blocked``: blocked length on key corridors (A37 motorway / trunk / primary, grouped by ward, or the
   owner's named corridors) reaches ``min_km``.
3. ``reservoir_storage``: CFM-DSS storage % (on the A28 nominal capacity, an assumption) crosses 90 % or 100 % upward.
4. ``forecast_disagreement``: the forecast models start to disagree (B66 spread).

Alerts are deduplicated (same rule + subject + level within DEDUP_HOURS), rate-limited (per cycle and per hour,
highest severity first), written to an append-only outbox (``<runs>/_alerts/outbox-YYYY-MM.jsonl``, git-ignored) and
handed to the notifiers: console (log), file (the outbox) and webhook (OFF unless the owner sets
``TWINGUARD_V3_ALERT_WEBHOOK_URL``). SMS and WhatsApp adapters exist but are hard-disabled until the owner provides
an account (M10). Every alert is generated from the model and says so; none is an official warning.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from . import config

log = logging.getLogger("twinguard.v3.alerts")

DISCLAIMER = "Generated from the model, not an official warning"
RULES = ("ward_risk_change", "corridor_blocked", "reservoir_storage", "forecast_disagreement")
SEVERITY_ORDER = {"warning": 0, "watch": 1, "info": 2}
RISK_ORDER = ["low", "moderate", "high", "severe"]
RISK_SEVERITY = {"moderate": "info", "high": "watch", "severe": "warning"}
DEDUP_HOURS = 6
WARD_HIGH_WINDOW_H = 24  # hysteresis: a ward alert needs a level above the highest alerted for it in the last 24 h


def ward_min_population() -> int:
    """Minimum population_exposed for a ward alert (TWINGUARD_V3_ALERT_MIN_POPULATION, default 500)."""
    try:
        return max(0, int(os.environ.get("TWINGUARD_V3_ALERT_MIN_POPULATION", "500")))
    except ValueError:
        return 500
PER_CYCLE = 20
PER_HOUR = 40
CORRIDOR_CLASSES = ("motorway", "trunk", "primary")
CORRIDOR_MIN_KM = 0.5
CORRIDOR_WARNING_KM = 2.0
RESERVOIR_LEVELS = ((100.0, "warning"), (90.0, "watch"))
RESERVOIR_MAX_AGE_H = 48  # the CFM-DSS snapshot's source_date must be at most this old
WEBHOOK_TIMEOUT_S = 5
_LOCK = threading.Lock()


def enabled() -> bool:
    return os.environ.get("TWINGUARD_V3_ALERTS", "1") != "0"


def _dir() -> Path:
    path = config.runs_dir() / "_alerts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------ notifiers
class HardDisabled(RuntimeError):
    pass


class ConsoleNotifier:
    name = "console"

    def state(self) -> dict:
        return {"name": self.name, "state": "enabled", "reason": None}

    def send(self, alert: dict) -> str:
        log.info("alert %s %s %s: %s", alert["severity"], alert["rule"], alert["subject"]["id"], alert["title"])
        return "sent"


class FileNotifier:
    """The outbox itself: one JSON line per alert, one file per month, append-only."""
    name = "file"

    def state(self) -> dict:
        return {"name": self.name, "state": "enabled", "reason": None}

    def send(self, alert: dict) -> str:
        month = alert["created_at"][:7]
        with open(_dir() / f"outbox-{month}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(alert, separators=(",", ":")) + "\n")
        return "sent"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect is a failure, never followed
        return None


_NO_REDIRECT = urllib.request.build_opener(_NoRedirect)


class WebhookNotifier:
    """POST of the alert JSON to the owner's URL. OFF unless TWINGUARD_V3_ALERT_WEBHOOK_URL is set; never echoed."""
    name = "webhook"

    def __init__(self, opener=None):
        self._open = opener or _NO_REDIRECT.open

    @staticmethod
    def url() -> str | None:
        value = os.environ.get("TWINGUARD_V3_ALERT_WEBHOOK_URL", "").strip()
        return value if value.startswith("https://") else None  # https only

    def state(self) -> dict:
        configured = self.url() is not None
        return {"name": self.name, "state": "enabled" if configured else "disabled", "configured": configured,
                "reason": None if configured else "TWINGUARD_V3_ALERT_WEBHOOK_URL is not set to an https URL (off by default)"}

    def send(self, alert: dict) -> str:
        url = self.url()
        if not url:
            return "disabled"
        body = {k: v for k, v in alert.items() if k != "delivery"}
        request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json", "User-Agent": "TwinGuard-alerts/1"})
        try:
            with self._open(request, timeout=WEBHOOK_TIMEOUT_S) as response:
                return "sent" if 200 <= int(getattr(response, "status", 200)) < 300 else "failed"
        except Exception as error:  # noqa: BLE001 - one attempt; never log the URL
            log.warning("alert webhook failed: %s", type(error).__name__)
            return "failed"


class SmsNotifier:
    name = "sms"
    REASON = "owner account not provided (M10)"

    def state(self) -> dict:
        return {"name": self.name, "state": "hard_disabled", "reason": self.REASON}

    def send(self, alert: dict) -> str:
        raise HardDisabled(f"{self.name} is hard-disabled: {self.REASON}")


class WhatsAppNotifier(SmsNotifier):
    name = "whatsapp"


NOTIFIERS = [ConsoleNotifier(), FileNotifier(), WebhookNotifier(), SmsNotifier(), WhatsAppNotifier()]


# ------------------------------------------------------------------------------------------------ state
def _state_path() -> Path:
    return _dir() / "state.json"


def load_state() -> dict:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ward_levels": {}, "reservoir_levels": {}, "agreement": None, "sent": {}, "hour": [],
                "counts": {"sent": 0, "suppressed_duplicate": 0, "suppressed_rate": 0}, "last_evaluated_at": None,
                "last_run_id": None, "rule_errors": {}}


def _save_state(state: dict) -> None:
    tmp = _state_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(_state_path())


# ------------------------------------------------------------------------------------------------ rules
def _alert(rule: str, severity: str, subject: dict, title: str, message: str, run_id: str, now: datetime,
           evidence: dict, source_mode: str, level: str) -> dict:
    key = f"{rule}|{subject['type']}:{subject['id']}|{level}"
    digest = hashlib.sha256(f"{key}|{run_id}".encode()).hexdigest()[:8]
    return {"alert_id": f"alr-{now.strftime('%Y%m%dT%H%M%SZ')}-{digest}", "rule": rule, "severity": severity,
            "subject": subject, "title": title, "message": f"{message} {DISCLAIMER}.", "run_id": run_id,
            "created_at": iso(now), "valid_time_utc": None, "evidence": evidence, "source_mode": source_mode,
            "generated": True, "disclaimer": DISCLAIMER, "dedup_key": key}


def rule_ward_risk(doc: dict, state: dict, now: datetime, ward_rows) -> list[dict]:
    rows = ward_rows(doc)
    previous = state.get("ward_levels") or {}
    since = now - timedelta(hours=WARD_HIGH_WINDOW_H)
    alerted = {w: [h for h in hist if (_parse(h.get("at")) or now) > since]
               for w, hist in (state.get("ward_alerted") or {}).items()}
    min_pop = ward_min_population()
    out = []
    for row in rows:
        wid, level = str(row["ward_id"]), row["risk_level"]
        before = previous.get(wid)
        high = max((RISK_ORDER.index(h["level"]) for h in alerted.get(wid, [])), default=-1)
        rises = before is not None and RISK_ORDER.index(level) > RISK_ORDER.index(before)
        new_high = RISK_ORDER.index(level) > high  # hysteresis: forecast noise between cycles does not re-alert
        if rises and new_high and level in RISK_SEVERITY and (row.get("population_exposed") or 0) >= min_pop:
            alerted.setdefault(wid, []).append({"level": level, "at": iso(now)})
            out.append(_alert("ward_risk_change", RISK_SEVERITY[level],
                              {"type": "ward", "id": wid, "name": row.get("ward_name")},
                              f"Ward {row.get('ward_name') or wid}: modelled risk {before} -> {level}",
                              f"The latest live forecast raises ward {row.get('ward_name') or wid} from {before} to {level} risk "
                              f"(peak depth {row.get('max_depth_m')} m, {round(100 * (row.get('flooded_fraction') or 0))} % of "
                              "cells flooded).",
                              doc["run_id"], now, {"previous_level": before, "level": level, "max_depth_m": row.get("max_depth_m"),
                                                   "flooded_fraction": row.get("flooded_fraction"),
                                                   "population_exposed": row.get("population_exposed")}, "SIMULATED", level))
    state["ward_levels"] = {str(r["ward_id"]): r["risk_level"] for r in rows}
    state["ward_alerted"] = {w: h for w, h in alerted.items() if h}
    return out


def _corridors(net) -> list[tuple[str, str, np.ndarray]]:
    """[(corridor_id, name, edge indices)]: the owner's file when set, else class x ward groups."""
    path = os.environ.get("TWINGUARD_V3_ALERT_CORRIDORS")
    if path:
        spec = json.loads(Path(path).read_text(encoding="utf-8"))
        osmid = net.column("osmid")
        return [(str(c["corridor_id"]), str(c.get("name") or c["corridor_id"]),
                 np.flatnonzero(np.isin(osmid, np.asarray(c["osmids"], np.int64)))) for c in spec]
    classes = list(net.manifest["classes"])
    cls, ward = net.column("road_class_index"), net.column("ward_id")
    out = []
    for name in CORRIDOR_CLASSES:
        if name not in classes:
            continue
        sel = cls == classes.index(name)
        for w in np.unique(ward[sel]):
            if w > 0:
                out.append((f"corridor:{name}:{int(w)}", f"{name} roads, ward {int(w)}", np.flatnonzero(sel & (ward == w))))
    return out


def rule_corridor(doc: dict, state: dict, now: datetime, road_states) -> list[dict]:
    net, state_arr = road_states(doc)
    length = net.column("length_m")
    out = []
    for cid, name, idx in _corridors(net):
        if not idx.size:
            continue
        km = float(length[idx][state_arr[idx] == 1].sum()) / 1000.0
        if km < CORRIDOR_MIN_KM:
            continue
        severity = "warning" if km >= CORRIDOR_WARNING_KM else "watch"
        out.append(_alert("corridor_blocked", severity, {"type": "corridor", "id": cid, "name": name},
                          f"{name}: {km:.1f} km modelled as blocked",
                          f"In the latest live forecast {km:.1f} km of {name} reach the blocking depth at the peak.",
                          doc["run_id"], now, {"blocked_km": round(km, 2), "edges": int(idx.size),
                                               "threshold_m": config.DEFAULT_BLOCK_THRESHOLD_M}, "SIMULATED", severity))
    return out


def rule_reservoir(doc: dict, state: dict, now: datetime, reservoirs) -> list[dict]:
    rows = reservoirs()
    last = state.get("reservoir_levels") or {}
    out = []
    stale = []
    for row in rows:
        pct = row.get("storage_pct")
        if pct is None:
            continue
        day = _parse(f"{row.get('source_date')}T00:00:00Z") if row.get("source_date") else None
        if day is None or now - day > timedelta(hours=RESERVOIR_MAX_AGE_H):
            stale.append(str(row["reservoir_id"]))
            continue
        level = next((sev for limit, sev in RESERVOIR_LEVELS if pct >= limit), None)
        rank = {None: 0, "watch": 1, "warning": 2}
        rid = str(row["reservoir_id"])
        if rank[level] > rank[last.get(rid)]:
            limit = next(lim for lim, sev in RESERVOIR_LEVELS if sev == level)
            out.append(_alert("reservoir_storage", level, {"type": "reservoir", "id": rid, "name": row.get("name")},
                              f"{row.get('name')}: storage {pct:.0f} % of nominal capacity",
                              f"The CFM-DSS snapshot of {row.get('source_date')} puts {row.get('name')} at {pct:.1f} % of its "
                              f"nominal capacity (an assumption), at or above {limit:.0f} %.",
                              doc["run_id"], now, {"storage_pct": pct, "source_date": row.get("source_date"),
                                                   "capacity_mcm": row.get("capacity_mcm"), "capacity_basis": "assumption"},
                              "PUBLISHED_SNAPSHOT", level))
        last[rid] = level
    state["reservoir_levels"] = last
    state["reservoir_skipped"] = ({"reservoirs": stale, "reason": f"CFM-DSS source_date older than {RESERVOIR_MAX_AGE_H} h"}
                                  if stale else None)
    if stale:
        state.setdefault("counts", {}).setdefault("skipped_stale_reservoir", 0)
        state["counts"]["skipped_stale_reservoir"] += len(stale)
    return out


def rule_forecast(doc: dict, state: dict, now: datetime) -> list[dict]:
    spread = (doc.get("live") or {}).get("forecast_spread") or {}
    agreement = spread.get("agreement")
    out = []
    if agreement == "disagree" and state.get("agreement") != "disagree":
        models = [{"model": m.get("model"), "total_72h_mm": m.get("domain_mean_total_mm")} for m in spread.get("models") or []
                  if m.get("status") == "ok"]
        out.append(_alert("forecast_disagreement", "info", {"type": "forecast", "id": "open_meteo", "name": "Forecast models"},
                          "Forecast models disagree on the next 72 h of rain",
                          "The weather models used by the live forecast differ widely on rainfall; the flood forecast is "
                          "driven by one of them, so treat it as one possible outcome.",
                          doc["run_id"], now, {"models": models, "range_mm": spread.get("range_mm"),
                                               "ratio_max_over_min": spread.get("ratio_max_over_min")},
                          "MODEL_FORECAST", "disagree"))
    if agreement is not None:
        state["agreement"] = agreement
    return out


# ------------------------------------------------------------------------------------------------ engine
def _filter(candidates: list[dict], state: dict, now: datetime) -> list[dict]:
    sent = {k: v for k, v in (state.get("sent") or {}).items() if (_parse(v) or now) > now - timedelta(hours=DEDUP_HOURS)}
    hour = [t for t in state.get("hour") or [] if (_parse(t) or now) > now - timedelta(hours=1)]
    counts = state.setdefault("counts", {"sent": 0, "suppressed_duplicate": 0, "suppressed_rate": 0})
    out = []
    for alert in sorted(candidates, key=lambda a: (SEVERITY_ORDER[a["severity"]], a["dedup_key"])):
        if alert["dedup_key"] in sent:
            counts["suppressed_duplicate"] += 1
            continue
        if len(out) >= PER_CYCLE or len(hour) >= PER_HOUR:
            counts["suppressed_rate"] += 1
            continue
        out.append(alert)
        sent[alert["dedup_key"]] = alert["created_at"]
        hour.append(alert["created_at"])
    counts["sent"] += len(out)
    state["sent"], state["hour"] = sent, hour
    return out


def _deliver(alert: dict, notifiers) -> dict:
    delivery = {}
    for notifier in notifiers:
        if notifier.state()["state"] == "hard_disabled":
            continue
        if notifier.name == "file":
            continue  # written last, with the delivery results
        try:
            delivery[notifier.name] = notifier.send(alert)
        except Exception as error:  # noqa: BLE001 - a notifier never breaks the cycle
            log.warning("alert notifier %s failed: %s", notifier.name, type(error).__name__)
            delivery[notifier.name] = "failed"
    delivery["file"] = "sent"
    alert["delivery"] = delivery
    next(n for n in notifiers if n.name == "file").send(alert)
    return alert


def evaluate(doc: dict, now: datetime | None = None, ward_rows=None, road_states=None, reservoirs=None,
             notifiers=None) -> list[dict]:
    """Run the rules on a published live headline run document; returns the alerts sent (already in the outbox)."""
    if not enabled():
        return []
    now = now or datetime.now(timezone.utc)
    ward_rows, road_states, reservoirs = ward_rows or _ward_rows, road_states or _road_states, reservoirs or _reservoirs
    with _LOCK:
        state = load_state()
        errors = {}
        candidates: list[dict] = []
        for rule, call in (("ward_risk_change", lambda: rule_ward_risk(doc, state, now, ward_rows)),
                           ("corridor_blocked", lambda: rule_corridor(doc, state, now, road_states)),
                           ("reservoir_storage", lambda: rule_reservoir(doc, state, now, reservoirs)),
                           ("forecast_disagreement", lambda: rule_forecast(doc, state, now))):
            try:
                candidates += call()
            except Exception as error:  # noqa: BLE001 - a rule whose input is missing is skipped and reported
                errors[rule] = f"{type(error).__name__}: {str(error)[:160]}"
        sent = [_deliver(a, notifiers or NOTIFIERS) for a in _filter(candidates, state, now)]
        state.update(last_evaluated_at=iso(now), last_run_id=doc.get("run_id"), rule_errors=errors)
        _save_state(state)
    return sent


def _ward_rows(doc: dict) -> list[dict]:
    from .router import _ward_rows as rows
    return rows(doc, None)


def _road_states(doc: dict):
    from . import roads_city
    from .router import _depth, _grid_doc, _product
    state, _cm, _counts = roads_city.edge_states(_product(), _grid_doc(doc), _depth(doc, None), config.DEFAULT_BLOCK_THRESHOLD_M)
    return roads_city.network(), state


def _reservoirs() -> list[dict]:
    from fastapi import Response

    from .router import get_reservoirs
    return get_reservoirs(Response())["reservoirs"]


# ------------------------------------------------------------------------------------------------ reads
def list_alerts(since: str | None = None, rule: str | None = None, run_id: str | None = None, limit: int = 50,
                cursor: int = 0) -> tuple[list[dict], int | None]:
    files = sorted(_dir().glob("outbox-*.jsonl"), reverse=True)
    since_dt = _parse(since) if since else None
    rows = []
    for path in files:
        lines = path.read_text(encoding="utf-8").splitlines()
        for line in reversed(lines):
            try:
                alert = json.loads(line)
            except ValueError:
                continue
            if rule and alert.get("rule") != rule or run_id and alert.get("run_id") != run_id:
                continue
            if since_dt and (_parse(alert.get("created_at")) or since_dt) < since_dt:
                continue
            rows.append(alert)
    page = rows[cursor:cursor + limit]
    return page, (cursor + limit if cursor + limit < len(rows) else None)


def status() -> dict:
    state = load_state()
    return {"enabled": enabled(), "disclaimer": DISCLAIMER,
            "rules": [{"rule": "ward_risk_change", "enabled": True,
                       "thresholds": {"levels": RISK_ORDER[1:], "min_population_exposed": ward_min_population(),
                                      "hysteresis": f"level must rise above the previous headline and above the highest "
                                                    f"level alerted for the ward in the last {WARD_HIGH_WINDOW_H} h"}},
                      {"rule": "corridor_blocked", "enabled": True,
                       "thresholds": {"min_km": CORRIDOR_MIN_KM, "warning_km": CORRIDOR_WARNING_KM,
                                      "classes": list(CORRIDOR_CLASSES),
                                      "owner_corridors": bool(os.environ.get("TWINGUARD_V3_ALERT_CORRIDORS"))}},
                      {"rule": "reservoir_storage", "enabled": True,
                       "thresholds": {"watch_pct": 90.0, "warning_pct": 100.0, "max_source_age_h": RESERVOIR_MAX_AGE_H},
                       "skipped": state.get("reservoir_skipped")},
                      {"rule": "forecast_disagreement", "enabled": True, "thresholds": {}}],
            "notifiers": [n.state() for n in NOTIFIERS], "last_evaluated_at": state.get("last_evaluated_at"),
            "last_run_id": state.get("last_run_id"), "rule_errors": state.get("rule_errors") or {},
            "counts": state.get("counts") or {"sent": 0, "suppressed_duplicate": 0, "suppressed_rate": 0},
            "rate_limit": {"per_cycle": PER_CYCLE, "per_hour": PER_HOUR}, "dedup_window_hours": DEDUP_HOURS}
