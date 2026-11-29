/**
 * C4 v3 product API types, mirroring docs/api/ai-service.yaml § x-c4-v3-product-api
 * (CR-019 / OD-2026-11-07). Field names, units and enums follow the contract exactly.
 * Units: depth/height/tide m, distance m, duration s, rainfall mm per interval, flow m³/s.
 * `null` means unknown or outside the domain, never zero.
 */

export type SourceMode = 'SIMULATED' | 'MODEL_FORECAST' | 'PUBLISHED_SNAPSHOT' | 'SCENARIO_INPUT' | 'REPLAY' | 'STATIC_REFERENCE';
export interface LonLat { lon: number; lat: number }
export interface ApiError { detail: string; code: 'bad_request' | 'not_found' | 'conflict' | 'invalid' | 'rate_limited' | 'unavailable'; retry_after_s?: number | null }

export interface ProvenanceInput { name: string; source: string; source_mode: SourceMode; fetched_at?: string | null; sha256?: string | null }
export interface Provenance { engine_version: string; run_id: string; forcing_sha256?: string | null; static_assets_version?: string | null; inputs: ProvenanceInput[]; device?: { used?: string; name?: string | null; fallback_reason?: string | null } | null;
  /** B74 run statistics (null when not measured) */
  stats?: { active_cells?: number | null; wet_cells_peak?: number | null; flooded_cells_peak?: number | null; compute_s?: number | null; wall_s?: number | null } | null }

/** Contract enum is 30/90/100/120 m; saved A05/A06/A23 runs are 600 m (flagged to the Integrator). */
export interface GridSpec { crs: 'EPSG:32644'; origin_x_m: number; origin_y_m: number; cell_size_m: number; rows: number; cols: number; bbox_wgs84: [number, number, number, number];
  /** B61 (contract 3c57c2f): citywide 30 m runs name their grid; stored 30 m runs without it are v1. */
  grid_name?: string | null; grid_version?: 'v1' | 'v2' | null }
export interface Frame {
  index: number; valid_time_utc: string; elapsed_minutes?: number;
  /** B78: over the full-resolution grid (30 m grids: display-mask class 0 only); null for cleared runs and older user runs. */
  max_depth_m?: number | null;
  /** B78: cells >= 0.10 m on the same basis. */
  wet_cells?: number | null;
  wet_area_km2?: number | null;
}

export type SimMode = 'event' | 'custom' | 'forecast' | 'what_if';
export type FocusArea = 'VELACHERY' | 'ADYAR' | 'T_NAGAR' | 'PORUR';
export type ReservoirKey = 'CHEMBARAMBAKKAM' | 'POONDI' | 'PUZHAL' | 'CHOLAVARAM';
export interface CustomRainfall { start_time_utc: string; interval_minutes: 15 | 30 | 60; values_mm: number[] }
export interface WhatIfModifiers { base_run_id: string; rainfall_scale_pct?: number; reservoir_release_m3s?: Partial<Record<ReservoirKey, number>>; tide_offset_m?: number }
export interface SimulationRequest {
  mode: SimMode;
  event_key?: string;
  custom_rainfall?: CustomRainfall;
  what_if?: WhatIfModifiers;
  duration_hours?: number;
  resolution?: 'citywide' | 'focus';
  focus_area?: FocusArea;
  frame_interval_minutes?: 15 | 30;
}
export interface SimulationAccepted { run_id: string; state: 'queued' | 'running' | 'cached'; status_url: string; estimated_seconds?: number | null }
export interface SimulationSummary {
  max_depth_m?: number | null;
  flooded_area_km2?: number | null;
  buildings_affected?: number | null;
  population_exposed?: number | null;
  roads_blocked_km?: number | null;
  wards_affected?: number | null;
  peak_time_utc?: string | null;
}
/** What kind of run this is, for the badge (separate from source_mode, which stays SIMULATED for results). */
export type RunKind = 'LIVE_FORECAST' | 'REPLAY' | 'WHAT_IF' | 'CUSTOM' | 'FORECAST';
export type SourceHealthState = 'ok' | 'stale' | 'error' | 'disabled' | 'unknown';
export interface SourceHealth { state: SourceHealthState; refresh_policy: string; last_success_at?: string | null; last_attempt_at?: string | null; data_time?: string | null; last_error?: string | null; calls_today?: number | null }
export interface LiveLatest {
  run_id: string;
  run_kind: 'LIVE_FORECAST';
  state: 'completed';
  issued_at: string;
  completed_at?: string | null;
  forecast_valid_from?: string | null;
  forecast_valid_to?: string | null;
  horizon_hours?: number;
  summary?: SimulationSummary;
  inputs?: { name: string; source?: string; source_mode: SourceMode; fetched_at?: string | null }[];
  device?: 'cuda' | 'cpu' | null;
  disclaimer: string;
  /** B66: spread of the forecast models fetched for this cycle; null for runs before B66. */
  forecast_spread?: LiveForecastSpread | null;
  /** B68 (CR-023): extra 60 m live members driven by other models; null when none. */
  members?: LiveMember[] | null;
}
/** B66 (C4 v3 LiveForecastSpread): Open-Meteo models fetched for a live cycle; the run is driven by one of them. */
export interface LiveForecastModel { model: string; label?: string; status: 'ok' | 'excluded'; reason?: string | null; domain_mean_total_mm?: number | null; domain_max_hourly_mm?: number | null; used_by_run: boolean;
  /** B74: domain-mean mm/h for each hour after window_utc[0] (72 values); null for excluded models / runs before B74 */
  hourly_mm?: (number | null)[] | null; next24_mm?: number | null }
export interface LiveForecastSpread {
  window_utc: [string, string]; horizon_hours: number; driving_model: string; driving_label?: string; models: LiveForecastModel[];
  min_total_mm?: number | null; max_total_mm?: number | null; range_mm?: number | null; ratio_max_over_min?: number | null;
  agreement: 'agree' | 'disagree'; source_mode: 'MODEL_FORECAST'; fetched_at?: string | null; disclaimer: string;
}
/** B68 (C4 v3 LiveMember): a 60 m live run driven by another model's forcing (driest / median); context only. */
export interface LiveMember {
  role: 'driest' | 'median'; model: string; label?: string; cell_size_m: number; grid_name?: string;
  state: 'queued' | 'running' | 'completed' | 'failed' | 'skipped'; run_id?: string | null; skipped_reason?: string | null;
  domain_mean_total_mm?: number | null; summary?: SimulationSummary | null; device?: 'cuda' | 'cpu' | null;
}
export interface LiveError { at: string; stage: 'fetch_forecast' | 'fetch_reservoir' | 'coupling' | 'engine' | 'publish'; message: string; run_id?: string | null }
export interface LiveStatus {
  enabled: boolean;
  /** B61: grid the live cycle runs on (30 m v1 / v2). */
  grid_version?: 'v1' | 'v2' | null;
  cycle_hours: number;
  state: 'idle' | 'running' | 'disabled';
  running_run_id?: string | null;
  latest?: LiveLatest | null;
  last_good_run_id?: string | null;
  next_scheduled_at?: string | null;
  manual_refresh?: { min_interval_s: number; next_allowed_at?: string | null };
  sources: { open_meteo: SourceHealth; cfm_dss: SourceHealth };
  last_error?: LiveError | null;
  retention?: { keep_last?: number; stored?: number };
  disclaimer: string;
}
export interface LiveRefreshAccepted { accepted: boolean; state: 'started' | 'already_running'; run_id?: string | null; next_allowed_at?: string | null }

export interface SimulationRun {
  run_id: string;
  /** B79: false when the run's flood frames were removed (depth, tiles and /comparison then return 503). */
  frames_available?: boolean;
  /** B79: why the frames are gone; "live_retention" = only the newest live forecasts keep their frames. */
  frames_removed_reason?: 'live_retention' | string | null;
  run_kind?: RunKind;
  state: 'queued' | 'running' | 'completed' | 'failed';
  mode: SimMode;
  request?: SimulationRequest;
  source_mode: 'SIMULATED';
  label?: string;
  created_at: string;
  completed_at?: string | null;
  progress_pct?: number | null;
  error?: string | null;
  grid?: GridSpec;
  frame_interval_minutes?: number;
  frames: Frame[];
  summary?: SimulationSummary;
  provenance: Provenance;
  limitations?: string[];
  /** Live runs only (run_kind LIVE_FORECAST). */
  live?: { cycle?: 'scheduled' | 'manual' | 'catch_up'; issued_at?: string; forecast_valid_from?: string; forecast_valid_to?: string; forecast_spread?: LiveForecastSpread | null; members?: LiveMember[] | null } | null;
}
export interface SimulationList { runs: SimulationRun[]; next_cursor?: string | null }
/** B76 (contract a71b2b3): GET /v3/simulations?view=catalogue */
export type CatalogueRole = 'canonical_event' | 'live_latest' | 'live_member' | 'recent_user';
export interface CatalogueRun extends SimulationRun { catalogue_role: CatalogueRole; featured_label?: string | null }
export interface CatalogueList { runs: CatalogueRun[]; canonical?: Record<string, string | null>; default_baseline_run_id?: string | null; next_cursor?: null }

export type DepthLayer = 'depth_mean' | 'depth_p05' | 'depth_p95' | 'velocity_mps';
export interface DepthFrame {
  run_id: string;
  frame_index?: number | null;
  valid_time_utc?: string | null;
  unit: 'm';
  layer?: DepthLayer;
  rows: number;
  cols: number;
  grid: GridSpec;
  /** Row-major, north row first, 0.01 m. null = outside model domain (not dry); 0 = dry. */
  values: (number | null)[][];
  max_value?: number | null;
  /** B60: set when the frame is every n-th cell of a large grid (depth.bin stride); values and max are of that lattice. */
  display_stride?: number;
}

/** C4 v3 FlowFrame (B49): depth-averaged velocity and water-surface elevation for one saved frame.
 *  u = eastward, v = northward (m/s); row 0 is north. null = outside the model domain; dry cells have u = v = 0 and wse = null. */
export interface FlowFrame {
  run_id: string;
  frame_index: number;
  valid_time_utc?: string | null;
  source_mode?: SourceMode;
  grid: GridSpec;
  stride: number;
  rows: number;
  cols: number;
  u: (number | null)[][];
  v: (number | null)[][];
  wse?: (number | null)[][];
  wse_vertical_datum?: string;
  wet_threshold_m?: number;
  speed_max_mps?: number | null;
}

export type DepthClass = 'dry' | 'lt_0_15' | '0_15_to_0_5' | '0_5_to_1_0' | 'gt_1_0' | 'unknown';
export interface BuildingDepth {
  building_id: string;
  centroid?: LonLat;
  ward_id?: number | null;
  height_m?: number | null;
  height_source?: 'osm_height' | 'osm_levels' | 'estimated';
  max_depth_m: number | null;
  time_of_max_utc?: string | null;
  depth_class: DepthClass;
}
export interface BuildingDepthPage { run_id: string; frame_index?: number | null; count: number; total?: number; buildings: BuildingDepth[]; next_cursor?: string | null }

export type RiskLevel = 'low' | 'moderate' | 'high' | 'severe';
export interface WardSummary {
  ward_id: number;
  ward_name: string;
  zone?: string | null;
  max_depth_m?: number | null;
  mean_flooded_depth_m?: number | null;
  flooded_area_km2?: number | null;
  flooded_fraction?: number | null;
  buildings_affected?: number | null;
  population_exposed?: number | null;
  roads_blocked_km?: number | null;
  shelters_reachable?: number | null;
  risk_level: RiskLevel;
}
export interface WardSummaryList { run_id: string; frame_index?: number | null; source_mode?: 'SIMULATED'; wards: WardSummary[] }

export type EdgeState = 'ASSESSED_PASSABLE' | 'ASSESSED_BLOCKED' | 'UNKNOWN';
export interface LineStringGeom { type: 'LineString'; coordinates: [number, number][] }
export interface RoadFeature {
  type: 'Feature';
  geometry: LineStringGeom;
  properties: { edge_id: string; state: EdgeState; unknown_reason?: string | null; depth_m?: number | null; speed_factor?: number | null; road_class?: string | null };
}
/** B82 (contract B81): GET /v3/static/road-network */
export interface RoadNetwork {
  network_version: string; edge_count: number; classes: string[];
  tiles: { url_template: string; minzoom: number; maxzoom: number; layer: string; id_property: string };
  bbox_wgs84?: [number, number, number, number]; source?: string;
}
export type { RoadStates, RoadStatesHeader } from './tgr1';
export interface RoadFeatureCollection { type: 'FeatureCollection'; run_id?: string; frame_index?: number | null; features: RoadFeature[] }

export type RoutePolicy = 'avoid_blocked' | 'avoid_blocked_and_unknown' | 'shortest_dry';
export type RouteProfile = 'car' | 'emergency_vehicle' | 'walk';
export interface RouteRequest { run_id: string; frame_index?: number | null; origin: LonLat; destination: LonLat; policy?: RoutePolicy; profile?: RouteProfile; blocked_depth_threshold_m?: number }
export interface RouteOption {
  policy: string;
  route_status: 'ASSESSED_PASSABLE' | 'CONDITIONAL' | 'NO_ROUTE';
  distance_m: number | null;
  travel_time_s: number | null;
  geometry: LineStringGeom | null;
  length_by_state_m?: Partial<Record<EdgeState, number>>;
  max_depth_on_route_m?: number | null;
}
export interface RouteResponse { run_id: string; frame_index?: number | null; status: 'found' | 'no_route' | 'origin_unreachable' | 'destination_unreachable'; routes: RouteOption[]; dry_baseline?: RouteOption | null; source_mode: 'SIMULATED' }

export interface Shelter {
  shelter_id: string;
  name: string;
  category: 'shelter' | 'school' | 'college' | 'community_hall';
  location: LonLat;
  ward_id?: number | null;
  capacity_people: number;
  capacity_source: 'assumed' | 'scenario_input' | 'published';
  site_max_depth_m?: number | null;
  reachable: boolean;
  assigned_population?: number | null;
  utilisation_pct?: number | null;
}
export interface ShelterReport {
  run_id: string;
  frame_index?: number | null;
  source_mode: 'SIMULATED';
  capacity_factor?: number;
  shelters: Shelter[];
  totals: { demand_people?: number | null; served_people?: number | null; unserved_people?: number | null; unreachable_people?: number | null; reachable_shelters?: number };
}

export type Severity = 'info' | 'watch' | 'warning' | 'critical';
export interface Incident {
  incident_id: string;
  generated: true;
  generated_from?: 'simulation';
  type: 'building_flooding' | 'road_blocked' | 'shelter_unreachable' | 'population_cut_off' | 'reservoir_release';
  severity: Severity;
  ward_id?: number | null;
  location: LonLat;
  valid_time_utc: string;
  title?: string;
  metrics?: Record<string, number | null>;
}
export interface IncidentList { run_id: string; source_mode: 'SIMULATED'; incidents: Incident[] }

export type ResourceType = 'boat' | 'rescue_team' | 'vehicle' | 'ambulance' | 'pump';
export interface Resource { resource_id: string; type: ResourceType; count: number; base: { name: string; location: LonLat }; source_mode?: 'SCENARIO_INPUT' }
export interface ResourceSet { version?: number; updated_at?: string | null; resources: Resource[] }
export interface EmergencyPlan {
  run_id: string;
  frame_index?: number | null;
  source_mode: 'SIMULATED';
  resource_set_version?: number;
  assignments: { incident_id: string; resource_id: string; units: number; eta_s?: number | null; route_status?: string | null }[];
  unassigned_incidents?: string[];
}
export interface Comparison {
  run_id: string;
  baseline_run_id: string;
  modifiers?: WhatIfModifiers;
  delta: SimulationSummary;
  ward_changes?: { ward_id: number; max_depth_change_m?: number | null; risk_level_before?: string; risk_level_after?: string }[];
}
export interface ApiEvent { event_key: string; label: string; start_utc: string; end_utc: string; rainfall_source?: string; source_mode?: SourceMode }
export interface EventList { events: ApiEvent[] }
export interface Weather {
  provider: 'open-meteo';
  model?: string | null;
  fetched_at: string;
  cache_age_s?: number;
  min_refresh_interval_s: number;
  location?: LonLat;
  current?: { temperature_c?: number | null; precipitation_mm?: number | null; relative_humidity_pct?: number | null; wind_speed_kmh?: number | null };
  hourly?: { time_utc: string; precipitation_mm?: number | null; precipitation_probability_pct?: number | null }[];
  source_mode: 'MODEL_FORECAST';
  attribution: string;
}
export interface Overview {
  generated_at: string;
  badge: 'DEMO / SIMULATION';
  latest_run?: SimulationRun | null;
  weather?: Weather | null;
  reservoirs?: Record<string, unknown> | null;
  incident_counts?: Record<string, number>;
  top_wards?: WardSummary[];
}
export interface EngineStatus {
  engine_version: string;
  static_available: boolean;
  running: boolean;
  running_run_id?: string | null;
  queue_length?: number;
  last_completed_run_id?: string | null;
  weather_min_refresh_interval_s?: number;
  weather_next_fetch_allowed_at?: string | null;
  device?: { requested?: string; resolved?: string; name?: string | null; cuda_available?: boolean } | null;
}
export interface StaticFeatureCollection { type: 'FeatureCollection'; layer?: string; source?: string; source_mode?: 'STATIC_REFERENCE'; attribution?: string; features: { type: 'Feature'; geometry: { type: string; coordinates: unknown }; properties: Record<string, unknown> }[]; next_cursor?: string | null }
export type StaticLayer = 'wards' | 'buildings' | 'shelters' | 'focus_areas' | 'rivers';

/* ───────── B74 (Lane B eef203c) ───────── */
export interface WardSeries { ward_id?: number; ward_name: string; flood_threshold_m: number; valid_time_utc: string[]; max_depth_m: (number | null)[]; mean_flooded_depth_m: (number | null)[]; flooded_area_km2: (number | null)[] }
export interface ReservoirRow { name: string; source_date: string | null; water_level_m: number | null; storage_mcm: number | null; storage_pct: number | null; capacity_mcm: number | null; capacity_mcft?: number | null; capacity_basis?: string | null; capacity_source?: string | null; frl_m: number | null; frl_note?: string | null; assumed_release_m3s?: number | null; release_basis?: string | null; rule_id?: string | null; projected_72h: unknown | null; projected_note?: string | null }
export interface ReservoirSet { reservoirs: ReservoirRow[]; source_mode: string; fetched_at: string | null; disclaimer?: string | null }
export interface EvacTarget { shelter_id: string; name: string; people: number; travel_min: number | null; conditional: boolean }
export interface EvacWard { ward_id: number; ward_name: string; people_to_move: number; targets: EvacTarget[]; unplaced_people: number }
export interface Evacuation { run_id?: string; frame_index?: number | null; wards: EvacWard[]; totals: { people_to_move: number; placed: number; unplaced: number }; source_mode: string; basis?: string | null }
export interface SystemInfo {
  weather_budget?: { calls_today: number | null; daily_cap: number | null } | null;
  sources?: { source: string; last_success_at?: string | null; data_time?: string | null; state: string; version?: string | null }[];
  licences?: { source: string; use?: string | null; licence: string; attribution?: string | null }[];
  facts?: { live_grid_version?: string | null; live_cell_size_m?: number | null; forecast_agreement?: string | null; validation_status?: string | null } | null;
}

/** The operations the UI needs. Implemented by the HTTP client (B47) and by typed fixtures until then. */
export interface TwinGuardApi {
  readonly kind: 'api' | 'fixture';
  status(): Promise<EngineStatus>;
  overview(): Promise<Overview>;
  events(): Promise<EventList>;
  weather(refresh?: boolean): Promise<Weather>;
  createSimulation(req: SimulationRequest): Promise<SimulationAccepted>;
  listSimulations(): Promise<SimulationList>;
  /** B76: the curated catalogue; null when the API does not serve the catalogue view yet. */
  catalogue(): Promise<CatalogueList | null>;
  getSimulation(runId: string): Promise<SimulationRun>;
  depth(runId: string, frameIndex: number | null, layer?: DepthLayer): Promise<DepthFrame>;
  liveStatus(): Promise<LiveStatus>;
  /** 404 before the first live run, 503 when live mode is disabled. */
  liveLatest(): Promise<LiveLatest>;
  /** 202 started | already_running; 429 within 600 s of the last manual refresh; 503 disabled/unavailable. */
  liveRefresh(): Promise<LiveRefreshAccepted>;
  /** Real flow velocities (503 for runs saved without flow output). */
  flow(runId: string, frameIndex: number, stride?: number): Promise<FlowFrame>;
  buildings(runId: string, frameIndex: number | null, bbox: [number, number, number, number]): Promise<BuildingDepthPage>;
  wards(runId: string, frameIndex: number | null): Promise<WardSummaryList>;
  roads(runId: string, frameIndex: number | null, bbox: [number, number, number, number], threshold?: number): Promise<RoadFeatureCollection>;
  /** B82: the static citywide road network (edge order, vector tiles). */
  roadNetwork(): Promise<RoadNetwork>;
  /** B82: per-edge states of a run frame (TGR1; 503 when the run's frames were cleared). */
  roadStates(runId: string, frameIndex: number | null, signal?: AbortSignal): Promise<import('./tgr1').RoadStates>;
  shelters(runId: string, frameIndex: number | null, capacityFactor?: 0.5 | 1 | 2): Promise<ShelterReport>;
  incidents(runId: string, frameIndex: number | null, minSeverity?: Severity): Promise<IncidentList>;
  emergencyPlan(runId: string, frameIndex: number | null): Promise<EmergencyPlan>;
  comparison(runId: string, baselineRunId?: string): Promise<Comparison>;
  route(req: RouteRequest): Promise<RouteResponse>;
  getResources(): Promise<ResourceSet>;
  putResources(set: ResourceSet): Promise<ResourceSet>;
  staticLayer(layer: StaticLayer, bbox?: [number, number, number, number]): Promise<StaticFeatureCollection>;
  /* B74 */
  wardSeries(runId: string, wardId: number): Promise<WardSeries>;
  reservoirs(): Promise<ReservoirSet>;
  evacuation(runId: string, frameIndex: number | null, opts?: { wardId?: number; thresholdM?: number; capacityFactor?: number }): Promise<Evacuation>;
  system(): Promise<SystemInfo>;
}

export class ApiRequestError extends Error {
  constructor(public status: number, public body: ApiError | null) { super(body?.detail ?? `HTTP ${status}`); }
}
