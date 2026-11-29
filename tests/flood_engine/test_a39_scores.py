"""A39: contingency scores and the recorded SAR baseline (extent only)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipelines.a39_sar_validation import run as a39  # noqa: E402

EVID = ROOT / "pipelines/a39_sar_validation/A39_SAR_SCORES.json"


def test_scores_contingency():
    model = np.array([1, 1, 0, 0, 1, 0, 1, 0], bool)
    sar = np.array([1, 0, 1, 0, 1, 0, 0, 1], bool)
    sel = np.array([1, 1, 1, 1, 1, 1, 1, 0], bool)  # last cell not scored
    s = a39.scores(model, sar, sel)
    assert (s["hits"], s["misses"], s["false_alarms"], s["correct_negatives"], s["cells"]) == (2, 1, 2, 2, 7)
    assert s["pod"] == round(2 / 3, 4) and s["far"] == 0.5 and s["csi"] == 0.4 and s["bias"] == round(4 / 3, 4)
    assert s["sar_flood_km2"] == round(3 * 0.0009, 2)


def test_scores_empty_denominators():
    z = np.zeros(4, bool)
    s = a39.scores(z, z, np.ones(4, bool))
    assert s["pod"] is None and s["far"] is None and s["csi"] is None and s["bias"] is None and s["correct_negatives"] == 4


@pytest.mark.skipif(not EVID.exists(), reason="A39 evidence not generated")
def test_recorded_baseline_consistent():
    d = json.loads(EVID.read_text(encoding="utf-8"))
    assert set(d["events"]) == {"2015-12-01", "2021-11-11", "2023-12-03"}
    assert d["events"]["2023-12-03"]["scored"] is False and "Sentinel-1" in d["events"]["2023-12-03"]["reason"]
    for key in ("2015-12-01", "2021-11-11"):
        e = d["events"][key]
        assert e["scored"] and e["map"] and (ROOT / e["map"]).exists()
        for blk in (e["nearest_frame"], e["peak_frame_sensitivity"]):
            m = blk["main_excluding_built_up"]
            h, mi, f, c = m["hits"], m["misses"], m["false_alarms"], m["correct_negatives"]
            assert h + mi + f + c == m["cells"]
            assert m["csi"] == round(h / (h + mi + f), 4) and m["pod"] == round(h / (h + mi), 4) and m["far"] == round(f / (h + f), 4)
            # per-class cells add up to the scored cells including built-up
            assert sum(v["cells"] for v in blk["per_land_cover"].values()) == blk["including_built_up_indicative"]["cells"]
            assert blk["per_land_cover"]["built-up"]["indicative_only"] is True
        # the model frame is the one nearest the SAR acquisition (the last frame: SAR came ~4 days after the window)
        assert e["model_frame_index"] == 96 and e["hours_sar_after_model_frame"] > 90
