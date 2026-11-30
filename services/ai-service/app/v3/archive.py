"""Run-store archive (B77, OD-2026-11-24): MOVE runs that are not shown any more to an archive folder; never delete.

KEEP   the canonical event replays (_catalogue.json), the current live headline, live runs inside the CR-022 retention
       list (_live/state.json "runs") and their members ("member_runs"), user runs younger than USER_KEEP_DAYS, and
       any queued or running run.
ARCHIVE non-canonical event replays, failed or interrupted runs, user runs older than USER_KEEP_DAYS, live runs (and
       members) outside the retention lists.

Layout: <runs_archive>/<run_id>/ and <runs_archive>/_a25/<engine_run_id>/ (the engine output moves with its run unless
a kept run shares it), plus <runs_archive>/_manifest.json with sha256 per file, so restore is checked byte for byte.
The running service follows moves without a restart (RunManager store sync). Hard deletion of the archive is only
ever the owner's manual decision; nothing here deletes. Moves are atomic renames on the same volume (the archive sits
next to the store); a run whose files are in use (memory-mapped by the service) is skipped with a reason, never half moved.

    cd services/ai-service
    python -m app.v3.archive plan                 # dry run: what would move, with sizes (default)
    python -m app.v3.archive apply --yes          # move per the plan
    python -m app.v3.archive restore <run_id>...  # move back and verify sha256 of every file
    python -m app.v3.archive list                 # what is in the archive

Optional daily job (off by default): TWINGUARD_V3_ARCHIVE_DAILY=1 lets the live scheduler archive user runs older than
USER_KEEP_DAYS once a day.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config

USER_KEEP_DAYS = 7
USER_MODES = ("custom", "forecast", "what_if")
MANIFEST = "_manifest.json"


class ArchiveError(ValueError):
    pass


def archive_dir() -> Path:
    return Path(os.environ.get("TWINGUARD_V3_ARCHIVE", str(config.runs_dir().parent / "runs_archive")))


def daily_enabled() -> bool:
    return os.environ.get("TWINGUARD_V3_ARCHIVE_DAILY", "0") == "1"


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _parse(text):
    try:
        value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _bytes(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else 0


def _hashes(path: Path) -> dict:
    out = {}
    for f in sorted(path.rglob("*")):
        if f.is_file():
            h = hashlib.sha256()
            with open(f, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            out[f.relative_to(path).as_posix()] = h.hexdigest()
    return out


def protected(store: Path | None = None) -> dict:
    """Run ids that must never move, by reason."""
    store = store or config.runs_dir()
    cat = _read(store / "_catalogue.json") or {}
    canonical = set((cat.get("canonical") or {}).values())
    superseded = set((cat.get("superseded") or {}).keys())  # B99: never moved without the coordinator's word
    st = _read(store / "_live" / "state.json") or {}
    return {"canonical": canonical, "superseded": superseded, "live_headline": {st["last_good_run_id"]} if st.get("last_good_run_id") else set(),
            "live_retention": set(st.get("runs") or []), "live_members": set(st.get("member_runs") or [])}


def classify(doc: dict, prot: dict, now: datetime) -> tuple[str, str]:
    """('keep'|'archive', reason) for one run document."""
    rid, mode, state = doc["run_id"], doc.get("mode"), doc.get("state")
    if state in ("queued", "running"):
        return "keep", "queued or running"
    for key, why in (("canonical", "canonical event replay"), ("superseded", "superseded canonical replay (B99)"),
                     ("live_headline", "current live headline"),
                     ("live_retention", "live run inside CR-022 retention"), ("live_members", "member of a retained live run")):
        if rid in prot[key]:
            return "keep", why
    if state != "completed":
        return "archive", "failed or interrupted"
    if mode == "event":
        return "archive", "non-canonical event replay"
    if mode == "live":
        return "archive", "live run outside the retention lists"
    if mode in USER_MODES:
        created = _parse(doc.get("created_at"))
        if created and now - created > timedelta(days=USER_KEEP_DAYS):
            return "archive", f"user run older than {USER_KEEP_DAYS} days"
        return "keep", f"user run younger than {USER_KEEP_DAYS} days"
    return "keep", "unclassified (kept)"


def plan(now: datetime | None = None, user_only: bool = False, store: Path | None = None) -> list[dict]:
    store = store or config.runs_dir()
    now = now or datetime.now(timezone.utc)
    prot = protected(store)
    docs = {}
    for d in sorted(store.iterdir()):
        if d.is_dir() and not d.name.startswith("_"):
            doc = _read(d / "run.json")
            if doc:
                docs[doc["run_id"]] = doc
    rows = []
    for rid, doc in docs.items():
        action, reason = classify(doc, prot, now)
        if user_only and not reason.startswith("user run older"):
            action = "keep"
        rows.append({"run_id": rid, "action": action, "reason": reason, "mode": doc.get("mode"), "state": doc.get("state"),
                     "created_at": doc.get("created_at"), "engine_run_id": doc.get("_engine_run_id"),
                     "bytes": _bytes(store / rid)})
    kept_engines = {r["engine_run_id"] for r in rows if r["action"] == "keep" and r["engine_run_id"]}
    for r in rows:
        eng = r["engine_run_id"]
        edir = store / "_a25" / str(eng) if eng else None
        r["engine_moves"] = bool(r["action"] == "archive" and edir and edir.is_dir() and eng not in kept_engines
                                 and "/" not in eng and "\\" not in eng and ".." not in eng)
        r["engine_bytes"] = _bytes(edir) if r["engine_moves"] else 0
    return rows


def _check_movable(run_id: str, store: Path) -> None:
    prot = protected(store)
    if run_id in prot["canonical"]:
        raise ArchiveError(f"{run_id} is a canonical event replay")
    if run_id in prot["superseded"]:
        raise ArchiveError(f"{run_id} is a superseded canonical replay; moving it needs the coordinator's word")
    if run_id in prot["live_headline"]:
        raise ArchiveError(f"{run_id} is the current live headline")
    doc = _read(store / run_id / "run.json")
    if doc is None:
        raise ArchiveError(f"{run_id} is not in the store")
    if doc.get("state") in ("queued", "running"):
        raise ArchiveError(f"{run_id} is {doc['state']}")


def apply(rows: list[dict], store: Path | None = None) -> list[dict]:
    """Move every 'archive' row (and its engine output when not shared) into the archive, recording sha256 per file."""
    store = store or config.runs_dir()
    dest = archive_dir()
    (dest / "_a25").mkdir(parents=True, exist_ok=True)
    manifest = _read(dest / MANIFEST) or {"runs": {}}
    moved, skipped = [], []
    for r in rows:
        if r["action"] != "archive":
            continue
        rid = r["run_id"]
        _check_movable(rid, store)
        if (dest / rid).exists():
            raise ArchiveError(f"{rid} is already in the archive")
        try:  # an atomic rename only: never a copy-then-delete fallback that could leave a run half moved
            os.rename(store / rid, dest / rid)
        except OSError as error:
            skipped.append({"run_id": rid, "reason": f"in use, not moved ({type(error).__name__}); retry after a service restart"})
            continue
        try:
            files = _hashes(dest / rid)
        except OSError:
            files = None
        entry = {"archived_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "reason": r["reason"],
                 "bytes": r["bytes"], "engine_run_id": r["engine_run_id"] if r["engine_moves"] else None,
                 "engine_bytes": r["engine_bytes"], "files": files}
        if r["engine_moves"]:
            try:
                os.rename(store / "_a25" / r["engine_run_id"], dest / "_a25" / r["engine_run_id"])
                entry["engine_files"] = _hashes(dest / "_a25" / r["engine_run_id"])
            except OSError:  # engine output in use: it stays in the store; the run restores without moving it back
                entry["engine_run_id"], entry["engine_bytes"] = None, 0
        manifest["runs"][rid] = entry
        moved.append({"run_id": rid, "reason": r["reason"], "bytes": r["bytes"] + r["engine_bytes"]})
        _write_manifest(dest, manifest)
    apply.skipped = skipped  # type: ignore[attr-defined] - read by main() and the evidence script
    return moved


RETENTION_REASON = "live run beyond CR-022 retention (newest 16 kept)"


def move_live_runs(run_ids: list[str], reason: str = RETENTION_REASON, store: Path | None = None) -> dict:
    """B103 (OD-2026-11-30b): live retention moves runs to the archive instead of deleting them. Same mechanism as
    apply() (atomic rename, sha256 manifest, restorable). A run whose files are in use stays in the store and is
    picked up by a later pass or the daily plan; nothing is ever deleted. Returns {"moved": [...], "skipped": [...]}."""
    store = store or config.runs_dir()
    ids = [r for r in dict.fromkeys(run_ids) if (store / r / "run.json").exists()]
    if not ids:
        return {"moved": [], "skipped": []}
    others = set()
    for d in store.iterdir():  # engine output shared with a run that stays must stay too
        if d.is_dir() and not d.name.startswith("_") and d.name not in ids:
            doc = _read(d / "run.json") or {}
            if doc.get("_engine_run_id"):
                others.add(doc["_engine_run_id"])
    rows = []
    for rid in ids:
        doc = _read(store / rid / "run.json") or {}
        eng = doc.get("_engine_run_id")
        edir = store / "_a25" / str(eng) if eng else None
        moves = bool(edir and edir.is_dir() and eng not in others and "/" not in eng and "\\" not in eng and ".." not in eng)
        rows.append({"run_id": rid, "action": "archive", "reason": reason, "engine_run_id": eng, "bytes": _bytes(store / rid),
                     "engine_moves": moves, "engine_bytes": _bytes(edir) if moves else 0})
    skipped = []
    moved = []
    for row in rows:
        try:
            moved += apply([row], store)
            skipped += getattr(apply, "skipped", [])
        except ArchiveError as error:  # e.g. already archived or now protected: leave it in place
            skipped.append({"run_id": row["run_id"], "reason": str(error)})
    return {"moved": moved, "skipped": skipped}


def move_files(paths: list[Path], subdir: str) -> list[str]:
    """Move small live side files (forecast snapshots) into <archive>/<subdir>/ instead of deleting them (B103)."""
    dest = archive_dir() / subdir
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for path in paths:
        target = dest / path.name
        if target.exists():
            continue
        try:
            os.rename(path, target)
            out.append(path.name)
        except OSError:
            pass
    return out


def size() -> dict:
    """Archive size for /v3/system (B103): runs and bytes."""
    dest = archive_dir()
    if not dest.exists():
        return {"runs": 0, "bytes": 0}
    runs = [d for d in dest.iterdir() if d.is_dir() and not d.name.startswith("_")]
    return {"runs": len(runs), "bytes": _bytes(dest)}


def _write_manifest(dest: Path, manifest: dict) -> None:
    tmp = dest / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(dest / MANIFEST)


def restore(run_id: str, store: Path | None = None) -> dict:
    """Move one run (and its engine output) back and verify every file's sha256 against the manifest."""
    store = store or config.runs_dir()
    dest = archive_dir()
    manifest = _read(dest / MANIFEST) or {"runs": {}}
    entry = manifest["runs"].get(run_id)
    if entry is None or not (dest / run_id).is_dir():
        raise ArchiveError(f"{run_id} is not in the archive")
    if (store / run_id).exists():
        raise ArchiveError(f"{run_id} already exists in the store")
    eng = entry.get("engine_run_id")
    if eng and (store / "_a25" / eng).exists():
        raise ArchiveError(f"engine output {eng} already exists in the store")
    if _hashes(dest / run_id) != entry["files"] or (eng and _hashes(dest / "_a25" / eng) != entry.get("engine_files")):
        raise ArchiveError(f"{run_id}: archived files do not match the manifest; not restored")
    if eng:
        (store / "_a25").mkdir(parents=True, exist_ok=True)
        os.rename(dest / "_a25" / eng, store / "_a25" / eng)
    os.rename(dest / run_id, store / run_id)
    ok = _hashes(store / run_id) == entry["files"] and (not eng or _hashes(store / "_a25" / eng) == entry.get("engine_files"))
    del manifest["runs"][run_id]
    _write_manifest(dest, manifest)
    return {"run_id": run_id, "byte_identical": ok, "engine_run_id": eng}


def daily(now: datetime | None = None) -> list[dict]:
    """The optional daily job: user runs older than USER_KEEP_DAYS only."""
    return apply(plan(now, user_only=True))


def _summary(rows: list[dict]) -> dict:
    out: dict = {}
    for r in rows:
        s = out.setdefault(f"{r['action']}: {r['reason']}", {"runs": 0, "bytes": 0})
        s["runs"] += 1
        s["bytes"] += r["bytes"] + r.get("engine_bytes", 0)
    return out


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "plan"
    try:
        if cmd == "plan":
            rows = plan()
            for r in rows:
                if r["action"] == "archive":
                    print(f"archive  {r['run_id']:34s} {(r['bytes'] + r['engine_bytes']) / 1e6:8.1f} MB  {r['reason']}")
            print(json.dumps(_summary(rows), indent=1))
            print("dry run: nothing moved (use 'apply --yes')")
            return 0
        if cmd == "apply":
            if "--yes" not in argv:
                print("refused: add --yes after reviewing 'plan'")
                return 2
            moved = apply(plan())
            print(json.dumps({"moved": len(moved), "bytes": sum(m["bytes"] for m in moved), "runs": moved,
                              "skipped": getattr(apply, "skipped", [])}, indent=1))
            return 0
        if cmd == "restore" and len(argv) > 1:
            print(json.dumps([restore(r) for r in argv[1:]], indent=1))
            return 0
        if cmd == "list":
            print(json.dumps((_read(archive_dir() / MANIFEST) or {"runs": {}})["runs"], indent=1)[:20000])
            return 0
    except ArchiveError as error:
        print(f"refused: {error}")
        return 2
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
