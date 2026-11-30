"""A40: IMERG V07 extraction format and the recorded comparison."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipelines.a40_imerg import compare  # noqa: E402

IM = ROOT / "data/features/v3/imerg"
EVID = ROOT / "pipelines/a40_imerg/A40_IMERG_EVIDENCE.json"


def test_hourly_from_halfhour():
    rate = np.array([2.0, 4.0, np.nan, 6.0, 0.0, 1.0])  # mm/h half-hour means; NaN counts as no rain
    np.testing.assert_allclose(compare.hourly_from_halfhour(rate), [3.0, 3.0, 0.5])


@pytest.mark.skipif(not (IM / "event_2015-12-01.npz").exists(), reason="IMERG not extracted")
@pytest.mark.parametrize("name", ["event_2015-12-01", "event_2021-11-11", "event_2023-12-03", "live_last72h"])
def test_npz_format(name):
    with np.load(IM / f"{name}.npz", allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        t, lon, lat, rate, cm, st = (z[k] for k in ("time_start_utc", "lon", "lat", "rate_mm_h", "cma_mean_mm_h", "status"))
    assert meta["source_mode"] == "OBSERVED_SATELLITE" and meta["collection"] == "NASA/GPM_L3/IMERG_V07"
    assert rate.shape == (len(t), len(lon)) == (len(cm), len(lat)) and len(st) == len(t)
    assert list(t) == sorted(t) and np.nanmin(rate) >= 0
    if name.startswith("event_"):
        assert len(t) == 144 and set(st) == {"permanent"}  # canonical events: complete, Final run


@pytest.mark.skipif(not EVID.exists(), reason="A40 evidence not generated")
def test_recorded_totals_agree_with_event_inputs():
    d = json.loads(EVID.read_text(encoding="utf-8"))
    for key, e in d["events"].items():
        assert 0.97 <= e["total_72h_mm"]["ratio_imerg_to_input"] <= 1.03, key  # the inputs were built from IMERG daily totals
        assert sum(x["event_input_mm"] for x in e["daily"]) == pytest.approx(e["total_72h_mm"]["event_input"], abs=0.3)
    live = d["live_last72h"]
    assert live["newest_image_age_h"] > 0 and live["missing_half_hours"] == 144 - live["images"]


# ------------------------------------------------------------------------------------------------ A48 archive
def _fake_fetcher(calls, status="provisional", pts=((80.1, 13.0), (80.2, 13.0))):
    from datetime import timezone

    def f(t0, t1):
        calls.append((t0, t1))
        times = list(range(int(t0.timestamp() * 1000), int(t1.timestamp() * 1000), 1800_000))
        rate = np.array([[(t // 1800_000) % 7, 1.0] for t in times], np.float32)
        return {"n": len(times), "times": times, "pts": list(pts), "rate": rate, "cma_mean": rate.mean(axis=1),
                "status": np.array([status] * len(times))}
    return f


def test_window_archive_idempotent(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from pipelines.a40_imerg import extract as ex
    monkeypatch.setattr(ex, "ARCHIVE", tmp_path / "archive")
    t0 = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 11, 18, 6, 0, tzinfo=timezone.utc)
    calls = []
    idx = ex.window(t0, t1, "x", fetcher=_fake_fetcher(calls), log=lambda m: None)
    assert idx["2026-11-17"]["half_hours"] == 24 and idx["2026-11-18"]["half_hours"] == 12 and len(calls) == 2
    with np.load(tmp_path / "archive/2026-11-17.npz", allow_pickle=False) as z:
        assert z["time_start_utc"][0] == "2026-11-17T12:00:00Z" and z["rate_mm_h"].shape == (24, 2)
    calls.clear()
    idx2 = ex.window(t0, t1, "x", fetcher=_fake_fetcher(calls), log=lambda m: None)
    assert calls == [] and all(v["fetched_now"] == 0 for v in idx2.values())  # nothing refetched
    # extending the window fetches only the new half-hours of the first day
    ex.window(datetime(2026, 11, 17, 0, 0, tzinfo=timezone.utc), t1, "x", fetcher=_fake_fetcher(calls), log=lambda m: None)
    assert len(calls) == 1 and calls[0][0].hour == 0 and calls[0][1].hour == 12
    with np.load(tmp_path / "archive/2026-11-17.npz", allow_pickle=False) as z:
        assert len(z["time_start_utc"]) == 48 and list(z["time_start_utc"]) == sorted(z["time_start_utc"])
    calls.clear()
    idx3 = ex.window(t0, t1, "x", refresh_provisional=True, fetcher=_fake_fetcher(calls, status="permanent"), log=lambda m: None)
    assert idx3["2026-11-18"]["status_counts"] == {"permanent": 12} and len(calls) == 2
    index = json.loads((tmp_path / "archive/index.json").read_text(encoding="utf-8"))
    assert set(index["days"]) == {"2026-11-17", "2026-11-18"}


def test_window_rejects_lattice_change(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from pipelines.a40_imerg import extract as ex
    monkeypatch.setattr(ex, "ARCHIVE", tmp_path / "archive")
    t0 = datetime(2026, 11, 17, 0, 0, tzinfo=timezone.utc)
    ex.window(t0, datetime(2026, 11, 17, 2, 0, tzinfo=timezone.utc), "x", fetcher=_fake_fetcher([]), log=lambda m: None)
    with pytest.raises(SystemExit):
        ex.window(t0, datetime(2026, 11, 17, 4, 0, tzinfo=timezone.utc), "x",
                  fetcher=_fake_fetcher([], pts=((80.1, 13.0), (80.3, 13.0))), log=lambda m: None)


# ------------------------------------------------------------------------------------------------ A49 refresh
def test_refresh_appends_upgrades_locks_and_logs(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from pipelines.a40_imerg import extract as ex, refresh as rf
    monkeypatch.setattr(ex, "ARCHIVE", tmp_path / "archive")
    now = datetime(2026, 11, 20, 6, 0, tzinfo=timezone.utc)
    newest = int(datetime(2026, 11, 19, 3, 30, tzinfo=timezone.utc).timestamp() * 1000)
    calls = []
    rec = rf.refresh(now=now, append_days=1, fetcher=_fake_fetcher(calls), newest_ms=newest, has_final=lambda d: False)
    # 19 Nov 00:00 .. 04:00 (just after the newest image) = 8 half-hours; nothing to upgrade yet
    assert rec["appended"] == 8 and rec["upgraded_days"] == [] and rec["error"] is None and rec["newest_image_age_h"] == 26.0
    assert not (tmp_path / "archive/.refresh.lock").exists()
    calls.clear()
    rec2 = rf.refresh(now=now, append_days=1, fetcher=_fake_fetcher(calls, status="permanent"), newest_ms=newest,
                      has_final=lambda d: d == "2026-11-19")
    assert rec2["appended"] == 0 and rec2["upgraded_days"] == ["2026-11-19"] and rec2["upgraded_half_hours"] == 8
    with np.load(tmp_path / "archive/2026-11-19.npz", allow_pickle=False) as z:
        assert set(z["status"].tolist()) == {"permanent"}
    lines = (tmp_path / "archive/refresh.log.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and json.loads(lines[1])["upgraded_days"] == ["2026-11-19"]
    (tmp_path / "archive/.refresh.lock").write_text("{}")  # a fresh lock held by another run
    with pytest.raises(rf.Locked):
        rf.refresh(now=now, append_days=1, fetcher=_fake_fetcher([]), newest_ms=newest, has_final=lambda d: False)
