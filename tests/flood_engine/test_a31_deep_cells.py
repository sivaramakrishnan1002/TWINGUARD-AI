"""A31: deep-cell classifier precedence (pure function, no data needed)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pipelines.a25_hires.deep_cell_check import CLASS_CODE, classify_cells  # noqa: E402
from test_a25 import NX, static_root  # noqa: E402,F401  (fixture re-export)


def _layers(n=7):
    z = np.zeros(n, bool)
    return dict(landcover=np.full(n, 50), lake=z.copy(), river=z.copy(), burned=z.copy(), waterway=z.copy(), quarry=z.copy(),
                fill=np.zeros(n), pit=np.zeros(n), bridge=z.copy(), building_cover=np.zeros(n))


def test_precedence_and_rules():
    L = _layers()
    L["landcover"][0] = 80                       # WorldCover water
    L["lake"][1] = True; L["burned"][1] = True   # lake wins over channel
    L["waterway"][2] = True; L["pit"][2] = 5.0   # channel wins over artefact
    L["quarry"][3] = True; L["fill"][3] = 3.0    # quarry wins over artefact
    L["pit"][4] = 2.5                            # local pit -> artefact
    L["building_cover"][5] = 0.7; L["pit"][5] = 1.2  # building canyon pit -> artefact
    # cell 6: nothing -> plausible
    code = classify_cells(**L)
    inv = {v: k for k, v in CLASS_CODE.items()}
    assert [inv[c] for c in code] == ["water_body", "water_body", "channel", "quarry", "dem_artefact", "dem_artefact", "plausible_flood"]


def test_thresholds_are_inclusive_and_shallow_pits_stay_plausible():
    L = _layers(4)
    L["fill"][0] = 1.0     # sink exactly 1 m -> artefact
    L["fill"][1] = 0.99    # shallower -> plausible
    L["pit"][2] = 1.5      # pit < 2 m without buildings -> plausible
    L["bridge"][3] = True
    assert classify_cells(**L).tolist() == [4, 0, 0, 4]


def test_pitfilled_grid_raises_only_unprotected_pits_and_is_selectable(static_root, tmp_path, monkeypatch):
    import shutil
    from pipelines.a25_hires import build_static as bs
    from services.flood_engine import scenario
    root = tmp_path / "static"
    shutil.copytree(static_root, root)  # never mutate the shared module fixture
    src = root / "citywide_120m"
    with np.load(src / "static.npz") as b:
        arrays = {k: b[k] for k in b.files}
    z = arrays["z"].copy()
    z[5, 5] -= 6.0   # unprotected pit -> raised
    z[3, 3] -= 6.0   # pit inside a mapped water body -> kept
    arrays["z"] = z
    np.savez_compressed(src / "static.npz", **arrays)
    cls = np.where(arrays["active"], 0, 255).astype(np.uint8)
    cls[3, 3] = 1
    mask = tmp_path / "mask.npz"
    np.savez_compressed(mask, cell_class=cls)
    monkeypatch.setattr(bs, "OUT", root)
    meta = bs.build_pitfilled_grid("citywide_120m", "citywide_120m_v2", mask_path=mask)
    with np.load(root / "citywide_120m_v2" / "static.npz") as v2, np.load(src / "static.npz") as v1:
        assert v2["z"][5, 5] > v1["z"][5, 5] + 4 and v2["z"][3, 3] == v1["z"][3, 3]
        assert np.array_equal(np.delete(v2["z"].ravel(), [5 * NX + 5]), np.delete(v1["z"].ravel(), [5 * NX + 5]))
    assert meta["pit_fill"]["cells_raised"] == 1 and meta["derived_from"] == "citywide_120m"
    runs = tmp_path / "runs"
    doc = scenario.run_scenario(root, runs, mode="event", event_key="2015-12-01", duration_hours=6, citywide_grid="citywide_120m_v2")
    base = scenario.run_scenario(root, runs, mode="event", event_key="2015-12-01", duration_hours=6)
    assert doc["provenance"]["static_bundle"] == "citywide_120m_v2" and base["provenance"]["static_bundle"] == "citywide_120m"
    assert doc["run_id"] != base["run_id"] and doc["request"]["citywide_grid"] == "citywide_120m_v2" and "citywide_grid" not in base["request"]
    try:
        scenario.grid_name("citywide", None, 30, "citywide_120m_v2")
        raise AssertionError("mismatched grid must be refused")
    except scenario.ScenarioError:
        pass


def test_v2_mask_keeps_classes_1_3_and_recomputes_class_4(tmp_path):
    import hashlib
    from pipelines.a25_hires.deep_cell_check import _write_v2_mask, artefact_rule
    c1 = np.array([[0, 1, 2], [3, 4, 4], [0, 255, 0]], np.uint8)
    act = c1 != 255
    cand = np.array([[True, True, True], [True, False, True], [False, False, True]])  # artefact candidates on v2
    v1 = tmp_path / "v1.npz"
    np.savez_compressed(v1, cell_class=c1)
    before = hashlib.sha256(v1.read_bytes()).hexdigest()
    info = _write_v2_mask(c1, cand, act, v1, tmp_path / "v2.npz", "citywide_30m_v2", hashlib)
    with np.load(tmp_path / "v2.npz") as m:
        c2 = m["cell_class"]
    assert c2.tolist() == [[4, 1, 2], [3, 0, 4], [0, 255, 4]]  # 1-3 and 255 kept; 0/4 follow the v2 candidates
    assert info["transitions"] == {"dem_artefact->plausible_flood": 1, "plausible_flood->dem_artefact": 2}
    assert info["changed_cells"] == 3 and info["v1_mask_sha256"] == before == hashlib.sha256(v1.read_bytes()).hexdigest()
    assert info["counts"]["water_body"] == info["v1_counts"]["water_body"] == 1
    assert artefact_rule(np.array([1.0, 0.0, 0.0, 0.0]), np.array([0.0, 2.0, 1.2, 1.2]), np.array([False] * 4),
                         np.array([0.0, 0.0, 0.6, 0.4])).tolist() == [True, True, True, False]
