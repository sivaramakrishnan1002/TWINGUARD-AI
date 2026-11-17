"""C4 v3 runtime settings (environment variables; read on each call so tests can override them)."""
from __future__ import annotations

import os
from pathlib import Path

ENGINE_VERSION = "twinguard-v3-engine/1.0.0 (A06/A23 local-inertial solver, services.flood_engine)"
ENGINE_VERSION_A25 = "twinguard-v3-engine/1.1.0 (A25 services.flood_engine.scenario)"
BADGE = "DEMO / SIMULATION"
RUN_ID_PATTERN = r"^(sim|evt|whatif)-[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}$"
FOCUS_AREAS = ("VELACHERY", "ADYAR", "T_NAGAR", "PORUR")
MAX_QUEUE = 4
FLOOD_THRESHOLD_M = 0.15
DEFAULT_BLOCK_THRESHOLD_M = 0.30
CHENNAI = {"lon": 80.2707, "lat": 13.0827}

LIMITATIONS = [
    "Coarse 600 m local-inertial pilot (A06/A23); no storm-drain network, surveyed channels or hydraulic validation.",
    "Event rainfall is archived IMERG/ERA5 (REPLAY) and forecast rainfall is Open-Meteo model output, not gauge observation.",
    "Reservoir release and tide what-ifs are assumption-based forcing proxies, not routed river hydraulics.",
    "Road states, shelter capacities, incidents and resource plans are derived demo indicators, not official guidance.",
    "Building and population exposure use the model cell containing each building or population cell.",
]
LIMITATIONS_A06 = LIMITATIONS  # 600 m A06/A23 pilot (fallback engine)


def limitations_for(engine: str, resolution: str, cell_size_m: float | None) -> list[str]:
    """Thesis limitation notes (<= 5) matching the engine and grid the run actually used (B13 finding)."""
    if engine != "a25":
        return list(LIMITATIONS_A06)
    size = int(cell_size_m) if cell_size_m else (30 if resolution == "focus" else a25_citywide_cell_m())
    scope = "focus-area" if resolution == "focus" else "citywide"
    return [
        f"A25 local-inertial model on a {size} m {scope} grid (Copernicus GLO-30 DEM); no storm-drain network or hydraulic validation.",
        "Event rainfall is archived IMERG/ERA5 (REPLAY) and forecast rainfall is Open-Meteo model output, not gauge observation.",
        "Reservoir releases enter at one river cell per reservoir and tide is a constant sea-level offset; not routed river hydraulics.",
        "Road states, shelter capacities, incidents and resource plans are derived demo indicators, not official guidance.",
        "Building and population exposure use the model cell containing each building; most building heights are estimated.",
    ]


def env_path(name: str, default: str) -> Path:
    return Path(os.environ.get(name, default))


GRID_30M = {"v1": "citywide_30m", "v2": "citywide_30m_v2"}  # B61: v2 = A31-PITFILL-v1 (Lane A dc15f1b)
MASK_DIR = "/app/data/features/simulation/a31_deep_cells_v1"


def _grid_version(name: str) -> str:
    value = os.environ.get(name, "v2")
    return value if value in GRID_30M else "v2"


def grid_30m_version() -> str:
    """Default 30 m citywide grid version of user runs (TWINGUARD_V3_GRID_30M, default v2 per the 2026-11-16 adoption)."""
    return _grid_version("TWINGUARD_V3_GRID_30M")


def live_grid_30m_version() -> str:
    """30 m grid version of live cycles (TWINGUARD_V3_LIVE_GRID_30M, default v2); used only when the live cell is 30."""
    return _grid_version("TWINGUARD_V3_LIVE_GRID_30M")


def citywide_grid_name(cell_m: int, grid_version: str | None = None) -> str:
    """Static grid folder of a citywide run: citywide_<m>m, or the versioned 30 m grid (v1 when unspecified)."""
    if int(cell_m) == 30:
        return GRID_30M.get(grid_version or "v1", "citywide_30m")
    return f"citywide_{int(cell_m)}m"


def display_mask_path(grid_version: str = "v1") -> Path:
    """A31 (v1) / A32 (v2) display mask: uint8 cell_class on that 30 m grid (B61 / CR-022)."""
    v1 = env_path("TWINGUARD_V3_DISPLAY_MASK", MASK_DIR + "/display_mask_citywide_30m.npz")
    if grid_version == "v2":  # A32 sits next to the v1 mask unless set explicitly
        return env_path("TWINGUARD_V3_DISPLAY_MASK_V2", str(v1.with_name("display_mask_citywide_30m_v2.npz")))
    return v1


def grid_static_dir(resolution: str = "citywide", focus_area: str | None = None, cell_m: int | None = None,
                    engine: str | None = None, grid_version: str | None = None) -> Path:
    """A25 grid when installed (citywide_<cell_m>m / focus_30m_<AREA>), else the A06 600 m grid (citywide only).
    ``cell_m`` is the run's own citywide cell size (B59 part 3); None means the service default."""
    if engine != "a06" and a25_enabled():
        size = cell_m if cell_m in CITYWIDE_CELL_M else a25_citywide_cell_m()
        name = citywide_grid_name(size, grid_version) if resolution == "citywide" else f"focus_30m_{focus_area}"
        return engine_root_for(name) / name
    if resolution == "citywide":
        return env_path("TWINGUARD_LIVE_STATIC", "/app/data/features/live/a06_live_static_v1")
    return Path("/nonexistent/focus-resolution-not-installed")


def a25_root() -> Path:
    return env_path("TWINGUARD_V3_A25_STATIC", "/app/data/features/live/a25_static_v1")


def engine_roots() -> list[Path]:
    """Engine bundle roots, searched in order: A25 first, then extra roots (B59: A30's 30 m citywide bundle may be a
    separate versioned folder). TWINGUARD_V3_EXTRA_STATIC is an os.pathsep-separated list; the A30 default is used
    when it exists next to the A25 bundle."""
    roots = [a25_root()]
    extra = os.environ.get("TWINGUARD_V3_EXTRA_STATIC")
    if extra:
        roots += [Path(x) for x in extra.split(os.pathsep) if x.strip()]
    else:
        roots.append(a25_root().parent / "a30_static_v1")
    return roots


def engine_root_for(grid_name: str) -> Path:
    """The bundle root that holds ``grid_name`` (static.npz present); the A25 root when none does."""
    for root in engine_roots():
        if (root / grid_name / "static.npz").exists():
            return root
    return a25_root()


def a25_enabled() -> bool:
    """Use Lane A's A25 engine (120 m citywide / 30 m focus) when its bundle is installed, unless pinned to A06."""
    if os.environ.get("TWINGUARD_V3_ENGINE", "auto") == "a06":
        return False
    if not (a25_root() / "manifest.json").exists():
        return False
    try:
        import services.flood_engine.scenario  # noqa: F401
    except ImportError:
        return False
    return True


def a25_members() -> int:
    return 3 if os.environ.get("TWINGUARD_V3_A25_MEMBERS", "1") == "3" else 1


CITYWIDE_CELL_M = (30, 60, 90, 120)  # B59: 30 m citywide (A30) and a 60 m option alongside A25's 90/120 m


def live_cell_m() -> int:
    """Citywide cell size of live cycles on CUDA (TWINGUARD_V3_LIVE_CELL_M). Default 30 (CR-022 flip, B62; grid v2 via
    TWINGUARD_V3_LIVE_GRID_30M); set 120 to return to the CR-021 grid."""
    try:
        value = int(os.environ.get("TWINGUARD_V3_LIVE_CELL_M", "30"))
    except ValueError:
        return 30
    return value if value in CITYWIDE_CELL_M else 30


def live_cpu_cell_m() -> int:
    """Citywide cell size of live cycles when CUDA is unavailable (TWINGUARD_V3_LIVE_CPU_CELL_M, default 60); never
    finer than the CUDA setting."""
    try:
        value = int(os.environ.get("TWINGUARD_V3_LIVE_CPU_CELL_M", "60"))
    except ValueError:
        value = 60
    value = value if value in CITYWIDE_CELL_M else 60
    return max(value, live_cell_m())


def a25_citywide_cell_m() -> int:
    """TWINGUARD_V3_A25_CITYWIDE_M selects the citywide grid (bundle grid citywide_<m>m); default 120."""
    try:
        value = int(os.environ.get("TWINGUARD_V3_A25_CITYWIDE_M", "120"))
    except ValueError:
        return 120
    return value if value in CITYWIDE_CELL_M else 120


def product_static_dir() -> Path:
    return env_path("TWINGUARD_V3_PRODUCT_STATIC", "/app/data/features/v3/product_static_v1")


def runs_dir() -> Path:
    return env_path("TWINGUARD_V3_RUNS", "/app/data/v3/runs")


def weather_min_interval_s() -> int:
    return max(600, int(float(os.environ.get("TWINGUARD_V3_WEATHER_MIN_INTERVAL_S", "600"))))


def run_min_interval_s() -> float:
    return float(os.environ.get("TWINGUARD_V3_RUN_MIN_INTERVAL_S", "2"))


def run_timeout_s() -> float:
    return float(os.environ.get("TWINGUARD_V3_RUN_TIMEOUT_S", "5400"))


def members_setting() -> str:
    return os.environ.get("TWINGUARD_V3_MEMBERS", "3")


def worker_mode() -> str:
    """TWINGUARD_V3_WORKER = persistent | per_run | auto (default: persistent when runs resolve to CUDA)."""
    value = os.environ.get("TWINGUARD_V3_WORKER", "auto").strip().lower()
    if value in ("persistent", "per_run"):
        return value
    from . import device
    try:
        return "persistent" if device.resolve(device.engine_supports_gpu())["used"] == "cuda" else "per_run"
    except Exception:  # noqa: BLE001
        return "per_run"


def inline_worker() -> bool:
    """Tests may run simulations in a thread instead of a child process."""
    return os.environ.get("TWINGUARD_V3_INLINE_WORKER", "0") == "1"
