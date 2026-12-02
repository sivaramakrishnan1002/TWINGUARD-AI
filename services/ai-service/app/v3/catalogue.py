"""Run catalogue (B75, OD-2026-11-20): the canonical event replays, today's live forecast and recent user runs.

The owner wants pickers to show only the past events (Dec 2015, Nov 2021, Dec 2023) and today's live forecast, not
every stored run. ``GET /v3/simulations?view=catalogue`` returns, in order:

1. the canonical replay of each event (one per event_key, citywide 30 m v2), by event date;
2. the latest live headline run, then its completed CR-023 members;
3. the user's own completed custom / forecast / what-if runs from the last RECENT_HOURS (at most RECENT_MAX).

The canonical mapping {event_key: run_id} lives in the run store (``_catalogue.json``) and is written only by this
module's CLI, which checks the run first:

    python -m app.v3.catalogue set-canonical <run_id>
    python -m app.v3.catalogue show

Nothing is deleted here; the default listing (view=all) is unchanged.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config

RECENT_HOURS = 24
RECENT_MAX = 5
USER_MODES = ("custom", "forecast", "what_if")
FILE = "_catalogue.json"


class CatalogueError(ValueError):
    pass


def _path() -> Path:
    return config.runs_dir() / FILE


def load() -> dict:
    try:
        doc = json.loads(_path().read_text(encoding="utf-8"))
        return {"canonical": dict(doc.get("canonical") or {}), "superseded": dict(doc.get("superseded") or {})}
    except (OSError, ValueError):
        return {"canonical": {}, "superseded": {}}


def check_canonical(doc: dict | None) -> str:
    """Return the event_key if ``doc`` may be a canonical replay, else raise CatalogueError."""
    if doc is None:
        raise CatalogueError("run not found")
    req = doc.get("request") or {}
    if doc.get("mode") != "event" or doc.get("state") != "completed":
        raise CatalogueError("a canonical run must be a completed event replay")
    if req.get("resolution", "citywide") != "citywide" or int(req.get("cell_m") or 0) != 30:
        raise CatalogueError("a canonical run must be citywide at 30 m")
    version = req.get("grid_version") or (doc.get("grid") or {}).get("grid_version")
    if version != "v2":
        raise CatalogueError("a canonical run must be on the citywide_30m_v2 grid")
    return str(req["event_key"])


def set_canonical(run_id: str) -> dict:
    from .runs import MANAGER
    key = check_canonical(MANAGER.get(run_id))
    cat = load()
    previous = cat["canonical"].get(key)
    if previous and previous != run_id:  # B99: the old canonical stays retrievable, labelled superseded, never archived
        prev_doc = MANAGER.get(previous) or {}
        hours = (prev_doc.get("request") or {}).get("duration_hours")
        cat["superseded"][previous] = {"event_key": key, "superseded_by": run_id,
                                       "superseded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                       "duration_hours": hours}
    cat["superseded"].pop(run_id, None)  # re-promoting an older run makes it canonical again
    cat["canonical"][key] = run_id
    path = _path()
    tmp = path.with_name(FILE + ".tmp")
    tmp.write_text(json.dumps(cat, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)
    return cat


_SUP_CACHE: dict = {}


def superseded_info(run_id: str) -> dict | None:
    """SimulationRun.superseded (B99): {superseded_by, superseded_at, label} for a superseded canonical run, else None.
    _catalogue.json is re-read only when it changes."""
    path = _path()
    try:
        stamp = (str(path), path.stat().st_mtime_ns)
    except OSError:
        _SUP_CACHE.clear()
        return None
    if _SUP_CACHE.get("stamp") != stamp:
        sup = load()["superseded"]
        try:
            from . import static
            labels = {e["event_key"]: e.get("label") or e["event_key"] for e in static.events()}
        except Exception:  # noqa: BLE001 - no event catalogue installed
            labels = {}
        out = {}
        for rid, info in sup.items():
            hours = info.get("duration_hours")
            base = featured_label(labels.get(info.get("event_key"), info.get("event_key") or "Event"))
            out[rid] = {"superseded_by": info.get("superseded_by"), "superseded_at": info.get("superseded_at"),
                        "label": f"{base} ({f'{hours} h, ' if hours else ''}superseded)"}
        _SUP_CACHE.clear()
        _SUP_CACHE.update(stamp=stamp, map=out)
    return _SUP_CACHE["map"].get(run_id)


def superseded_labels() -> dict:
    """SimulationList.superseded for the catalogue view: {run_id: label}."""
    superseded_info("")
    return {rid: v["label"] for rid, v in (_SUP_CACHE.get("map") or {}).items()}


def featured_label(event_label: str) -> str:
    """'Chennai floods, Dec 2015' -> 'Chennai floods · Dec 2015'."""
    head, sep, tail = event_label.rpartition(", ")
    return f"{head} · {tail}" if sep else event_label


def _parse(text):
    try:
        value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def entries(docs_by_id: dict, events: list[dict], live_latest_id: str | None, now: datetime | None = None) -> list[tuple]:
    """[(doc, catalogue_role, featured_label)] in catalogue order."""
    now = now or datetime.now(timezone.utc)
    out: list[tuple] = []
    canonical = load()["canonical"]
    labels = {e["event_key"]: e.get("label") or e["event_key"] for e in events}
    for key in sorted(canonical):  # event keys are dates, so this is event-date order
        doc = docs_by_id.get(canonical[key])
        try:
            check_canonical(doc)
        except CatalogueError:
            continue  # a canonical run that disappeared or no longer qualifies is skipped, never guessed
        out.append((doc, "canonical_event", featured_label(labels.get(key, key))))
    head = docs_by_id.get(live_latest_id) if live_latest_id else None
    if head and head.get("state") == "completed":
        issued = _parse((head.get("live") or {}).get("issued_at") or head.get("created_at"))
        ist = (issued + timedelta(hours=5, minutes=30)).strftime("%H:%M IST") if issued else ""
        out.append((head, "live_latest", f"Live forecast · {ist}".strip(" ·")))
        for member in (head.get("live") or {}).get("members") or []:
            mdoc = docs_by_id.get(member.get("run_id")) if member.get("run_id") else None
            if mdoc and mdoc.get("state") == "completed":
                label = f"Live member · {member.get('role')} ({member.get('label') or member.get('model')}, 60 m)"
                out.append((mdoc, "live_member", label))
    recent = []
    for doc in docs_by_id.values():
        created = _parse(doc.get("created_at"))
        if (doc.get("mode") in USER_MODES and doc.get("state") == "completed" and created
                and now - created <= timedelta(hours=RECENT_HOURS)):
            recent.append(doc)
    recent.sort(key=lambda d: (d["created_at"], d["run_id"]), reverse=True)
    out += [(d, "recent_user", d.get("label") or d["mode"]) for d in recent[:RECENT_MAX]]
    return out


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "set-canonical":
        try:
            cat = set_canonical(argv[1])
        except CatalogueError as error:
            print(f"refused: {error}")
            return 2
        print(json.dumps(cat, indent=1))
        return 0
    if argv and argv[0] == "show":
        print(json.dumps(load(), indent=1))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
