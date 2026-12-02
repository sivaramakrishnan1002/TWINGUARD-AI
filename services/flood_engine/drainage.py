"""A41: storm-drainage sink, rule A41-DRAIN-LC-v1 (ASSUMPTION, behind a switch, OFF by default).

The engine has no drain network. This rule removes ponded water at a capacity in mm/h that depends on land cover
(ESA WorldCover class of the cell):
  built-up (50)                           urban_mm_h   piped storm drains along streets (not mapped citywide)
  other land (10/20/30/40/60/90/95)        rural_mm_h   open field drains, ditches and nalas below the 30 m DEM
  permanent water (80)                     0
It is added to the cell's loss rate (the solvers' infiltration term: loss = min(ponded volume, rate * dt) every step),
so both CPU and GPU solvers apply it and the mass balance counts it with infiltration ("losses incl. drainage").

OSM drains are not used to place capacity: OSM maps 198.5 km of waterway=drain and 20.6 km of ditch inside the CMA
(chennai_osm_features.gpkg), about 1 % of the 16,649 km drivable network (A37), so absence of a mapped drain says
nothing about a street. Coverage is documented in pipelines/a41_drainage/.

Enabling: run_scenario(..., drainage={...}) or TWINGUARD_DRAINAGE=1 (DEFAULT parameters). The parameters enter the
request key and the run document (``drainage`` block, labelled ASSUMPTION). Default parameters are the A41
calibration result; they apply only when switched on (Integrator review, coordinator decision).
"""
from __future__ import annotations

import os
from dataclasses import replace

import numpy as np

RULE_ID = "A41-DRAIN-LC-v1"
ENV = "TWINGUARD_DRAINAGE"
BUILT_UP, WATER = 50, 80
DEFAULT = {"urban_mm_h": 0.0, "rural_mm_h": 0.0}  # set from the A41 calibration (pipelines/a41_drainage/)


def enabled() -> bool:
    return os.environ.get(ENV, "0").strip() == "1"


def params(drainage) -> dict | None:
    """Normalise the run's drainage choice: None/False = off, True = DEFAULT, dict = explicit parameters."""
    if drainage is None:
        drainage = enabled()
    if drainage is False:
        return None
    p = dict(DEFAULT) if drainage is True else {**DEFAULT, **dict(drainage)}
    out = {"rule_id": RULE_ID, "urban_mm_h": float(p["urban_mm_h"]), "rural_mm_h": float(p["rural_mm_h"]), "basis": "ASSUMPTION"}
    if out["urban_mm_h"] < 0 or out["rural_mm_h"] < 0:
        raise ValueError("drainage capacities must be >= 0 mm/h")
    return out


def capacity_mm_h(landcover: np.ndarray, active: np.ndarray, p: dict) -> np.ndarray:
    """Per-cell drainage capacity (mm/h, float32); 0 outside the active domain and on permanent water."""
    cap = np.where(landcover == BUILT_UP, np.float32(p["urban_mm_h"]), np.float32(p["rural_mm_h"])).astype(np.float32)
    cap[(landcover == WATER) | ~np.asarray(active, bool)] = 0.0
    return cap


def apply(grid, landcover: np.ndarray, p: dict | None):
    """HiresGrid with the drainage capacity added to its loss rate (unchanged when p is None)."""
    if p is None:
        return grid
    cap = capacity_mm_h(landcover, grid.active, p)
    return replace(grid, infiltration_mm_h=(np.asarray(grid.infiltration_mm_h, np.float32) + cap).astype(np.float32))
