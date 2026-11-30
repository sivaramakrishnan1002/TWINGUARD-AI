"""B102: in-product IMERG archive refresh (A49) from the live loop, and the imerg entry in /v3/live/status."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
sys.path.insert(0, str(ROOT))

from app.v3 import live  # noqa: E402
from app.v3.runs import MANAGER  # noqa: E402

T0 = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


class Runner:
    def __init__(self, out='{"appended": 12, "upgraded_days": ["2026-11-20"], "error": null}', code=0, exc=None):
        self.calls, self.out, self.code, self.exc = [], out, code, exc

    def __call__(self, cmd, timeout_s):
        self.calls.append((cmd, timeout_s))
        if self.exc:
            raise self.exc
        return SimpleNamespace(returncode=self.code, stdout=self.out)


@pytest.fixture()
def sched(tmp_path, monkeypatch):
    monkeypatch.setenv("TWINGUARD_V3_RUNS", str(tmp_path / "runs"))
    monkeypatch.setenv("TWINGUARD_V3_IMERG", str(tmp_path / "imerg"))
    monkeypatch.delenv("TWINGUARD_V3_IMERG_REFRESH", raising=False)
    monkeypatch.setattr(MANAGER, "running", None)
    monkeypatch.setattr(MANAGER, "queue", type(MANAGER.queue)())
    s = live.LiveScheduler(clock=Clock())
    s.imerg_runner = Runner()
    return s


def started(s, **kw):
    ok = s._maybe_imerg(**kw)
    if ok:
        s._imerg_thread.join(10)
    return ok


def health(s):
    return s._imerg_health(s.load(), s.clock())


def test_runs_at_most_once_per_24h_and_reports_success(sched):
    assert started(sched) is True
    cmd, timeout = sched.imerg_runner.calls[0]
    assert cmd[1:] == ["-m", "pipelines.a40_imerg.refresh"] and timeout == 900
    h = health(sched)
    assert h["state"] == "ok" and h["last_success_at"] == "2026-11-30T06:00:00Z" and h["last_error"] is None
    assert sched.load()["sources"]["imerg"]["last_appended"] == 12
    sched.clock.t += timedelta(hours=23)
    assert started(sched) is False
    sched.clock.t += timedelta(hours=2)
    assert started(sched) is True and len(sched.imerg_runner.calls) == 2


def test_startup_runs_only_when_stale(sched):
    assert started(sched, startup=True) is True  # never refreshed: stale
    sched.clock.t += timedelta(hours=1)
    assert started(sched, startup=True) is False  # succeeded 1 h ago
    sched.clock.t += timedelta(hours=30)
    assert started(sched, startup=True) is True


def test_skips_while_gpu_job_or_live_cycle(sched, monkeypatch):
    monkeypatch.setattr(MANAGER, "running", "sim-20261130T060000Z-00000001")
    assert started(sched) is False
    monkeypatch.setattr(MANAGER, "running", None)
    with sched.lock:  # a live cycle holds the live lock
        assert started(sched) is False
    assert sched.imerg_runner.calls == [] and started(sched) is True


def test_timeout_and_failures_are_reported_without_provider_text(sched, caplog):
    sched.imerg_runner = Runner(exc=subprocess.TimeoutExpired(cmd="x", timeout=900))
    started(sched)
    h = health(sched)
    assert h["state"] == "error" and h["last_error"] == "timed out after 900 s"
    sched.clock.t += timedelta(hours=25)
    sched.imerg_runner = Runner(out=json.dumps({"error": "EEException: project twinguard-ee token=abc123 denied"}))
    started(sched)
    h = health(sched)
    assert h["last_error"] == "EEException" and "abc123" not in json.dumps(h) and "abc123" not in caplog.text
    sched.clock.t += timedelta(hours=25)
    sched.imerg_runner = Runner(out="", code=1)
    started(sched)
    assert health(sched)["last_error"] == "refresh exited with code 1"
    sched.clock.t += timedelta(hours=25)
    sched.imerg_runner = Runner()
    started(sched)
    assert health(sched)["state"] == "ok"  # a later success clears the error


def test_locked_by_another_refresh_is_not_an_error(sched):
    sched.imerg_runner = Runner(out="skipped: another refresh holds archive/.refresh.lock")
    started(sched)
    h = health(sched)
    assert h["last_error"] is None and h["last_success_at"] is None and h["state"] == "unknown"


def test_disabled_and_status_entry(sched, monkeypatch):
    st = sched.status()
    assert set(st["sources"]) >= {"open_meteo", "cfm_dss", "imerg"}
    assert {"state", "refresh_policy", "latency_h", "data_time"} <= set(st["sources"]["imerg"])
    monkeypatch.setenv("TWINGUARD_V3_IMERG_REFRESH", "0")
    assert started(sched) is False and health(sched)["state"] == "disabled"
