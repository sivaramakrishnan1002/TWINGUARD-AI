"""Isolation for the ai_service tests (B65: deterministic suite).

Two leaks made the suite flaky ("live cycle failed at engine: live run missing", cache-key misses):

1. Tests that open ``with TestClient(app)`` run the app lifespan, which starts the real live scheduler. Its
   start-up catch-up cycle kept running in the background, made real Open-Meteo / CFM-DSS calls, and its run-manager
   calls re-pointed the shared RunManager at whatever store the next test had configured, wiping that test's runs.
   Here the real scheduler is disabled for the whole session (TWINGUARD_V3_LIVE_SCHEDULER=0); tests drive their own
   LiveScheduler instances directly.
2. An accepted ``POST /v3/live/refresh`` starts a background cycle thread that could outlive its test and run after
   the test's environment was restored. Every test now waits for such threads (and for the run queue) before its
   monkeypatched environment is undone, and fails loudly if one does not finish.

Outside a test's own settings, the run store defaults to a session temporary directory instead of /app/data/v3/runs.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_SESSION_STORE = Path(tempfile.mkdtemp(prefix="tg-ai-tests-runs-"))
os.environ["TWINGUARD_V3_LIVE_SCHEDULER"] = "0"  # never start the real background scheduler in tests
os.environ.setdefault("TWINGUARD_V3_RUNS", str(_SESSION_STORE))
LIVE_THREADS = ("v3-live-manual", "v3-live-scheduler")


def _live_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name in LIVE_THREADS and t.is_alive()]


@pytest.fixture(autouse=True)
def _no_background_work_after_test(monkeypatch):
    """Teardown runs before ``monkeypatch`` restores the environment: drain live cycle threads and the run queue."""
    yield
    for thread in _live_threads():
        thread.join(timeout=120)
    stuck = [t.name for t in _live_threads()]
    manager = sys.modules.get("app.v3.runs")
    idle = manager.MANAGER.wait_idle(120) if manager else True
    if stuck or not idle:
        pytest.fail(f"background work outlived the test: live threads {stuck}, run queue idle={idle}")


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_SESSION_STORE, ignore_errors=True)
