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
