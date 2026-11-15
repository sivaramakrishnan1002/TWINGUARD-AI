"""A31: deep-cell classifier precedence (pure function, no data needed)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipelines.a25_hires.deep_cell_check import CLASS_CODE, classify_cells  # noqa: E402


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
