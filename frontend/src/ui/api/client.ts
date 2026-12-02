import { ApiRequestError, type ApiError, type DepthLayer, type RouteRequest, type ResourceSet, type Severity, type SimulationRequest, type StaticLayer, type TwinGuardApi } from './v3types';
import type * as T from './v3types';
import { parseTgv3 } from '../twin/mapbox/tgv3';

/** Same-origin C4 v3 base (nginx and the Vite dev proxy forward /api/ai/v3/ to the AI service). */
import { parseTgr1 } from './tgr1';
export const V3_BASE = '/api/ai/v3';
type Fetcher = typeof fetch;

async function call<R>(fetcher: Fetcher, path: string, init?: RequestInit): Promise<R> {
  const res = await fetcher(`${V3_BASE}${path}`, { ...init, headers: { Accept: 'application/json', ...(init?.body ? { 'Content-Type': 'application/json' } : {}), ...init?.headers } });
  if (!res.ok) {
    let body: ApiError | null = null;
    try { body = (await res.json()) as ApiError; } catch { body = null; }
    throw new ApiRequestError(res.status, body);
  }
  return (await res.json()) as R;
}

const q = (params: Record<string, string | number | boolean | null | undefined>) => {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null) s.set(k, String(v));
  const out = s.toString();
  return out ? `?${out}` : '';
};
const bboxParam = (b?: [number, number, number, number]) => (b ? b.map((v) => v.toFixed(5)).join(',') : undefined);

/** Grids above this many cells are read as strided binary frames (citywide 30 m = 1760 x 1370). */
export const BIG_GRID_CELLS = 1_000_000;
export const BIG_GRID_STRIDE = 4;

/** GET depth.bin (TGV3 uint16 mm) as a DepthFrame on the returned lattice (every `stride`-th cell). */
async function depthBin(fetcher: Fetcher, id: string, frame: number | null, layer: DepthLayer, stride: number): Promise<T.DepthFrame> {
  const res = await fetcher(`${V3_BASE}/simulations/${encodeURIComponent(id)}/depth.bin${q({ frame_index: frame, layer, stride })}`, { headers: { Accept: 'application/octet-stream' } });
  if (!res.ok) {
    let body: ApiError | null = null;
    try { body = (await res.json()) as ApiError; } catch { body = null; }
    throw new ApiRequestError(res.status, body);
  }
  const f = parseTgv3(await res.arrayBuffer());
  const g = f.header.grid;
  const u = new Uint16Array(f.payload, f.offset, g.rows * g.cols);
  let max = 0;
  const values: (number | null)[][] = new Array(g.rows);
  for (let r = 0; r < g.rows; r += 1) {
    const row: (number | null)[] = new Array(g.cols);
    for (let c = 0; c < g.cols; c += 1) { const v = u[r * g.cols + c]; if (v === 65535) row[c] = null; else { const m = v / 1000; row[c] = m; if (m > max) max = m; } }
    values[r] = row;
  }
  return { run_id: id, frame_index: frame, valid_time_utc: f.header.valid_time_utc ?? null, unit: 'm', layer, rows: g.rows, cols: g.cols, grid: { ...g, crs: 'EPSG:32644' } as T.DepthFrame['grid'], values, max_value: Math.round(max * 100) / 100, display_stride: stride };
}

/**
 * A 500 / 502 from the dev proxy while the service itself is down (e.g. :8000 restarting: the proxy turns
 * ECONNREFUSED into a 500) is not an API error: when /v3/status is unreachable too, say "reconnecting", wait a moment
 * and retry once. 503 is a real "unavailable" answer (e.g. cleared frames) and is never retried here.
 */
export type ServiceState = 'ok' | 'reconnecting';
const serviceListeners = new Set<(s: ServiceState) => void>();
export const onServiceState = (f: (s: ServiceState) => void) => { serviceListeners.add(f); return () => { serviceListeners.delete(f); }; };
const setServiceState = (s: ServiceState) => { for (const f of serviceListeners) f(s); };
export function withReconnect(fetcher: Fetcher, waitMs = 2500): Fetcher {
  return (async (input: RequestInfo | URL, init?: RequestInit) => {
    const res = await fetcher(input, init);
    if (res.status !== 500 && res.status !== 502) return res;
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (/\/v3\/status\b/.test(url)) return res;
    const up = await fetcher(`${V3_BASE}/status`, { headers: { Accept: 'application/json' } }).then((r) => r.ok).catch(() => false);
    if (up) return res; // the service answered: a real server error, shown as such
    const abs = typeof location !== 'undefined' ? new URL(url, location.href).href : url;
    console.info(`[tg-reconnect] ${abs}`);
    setServiceState('reconnecting');
    await new Promise<void>((resolve, reject) => {
      const t = setTimeout(resolve, waitMs);
      init?.signal?.addEventListener('abort', () => { clearTimeout(t); reject(new DOMException('Aborted', 'AbortError')); }, { once: true });
    });
    const again = await fetcher(input, init).catch((e) => { setServiceState('reconnecting'); throw e; });
    setServiceState(again.status === 500 || again.status === 502 ? 'reconnecting' : 'ok');
    return again;
  }) as Fetcher;
}

export function createHttpApi(fetcher0: Fetcher = fetch): TwinGuardApi {
  const fetcher = withReconnect(fetcher0);
  const get = <R>(path: string) => call<R>(fetcher, path);
  // Focus (30 m) runs must be read with resolution=focus&focus_area=…; remember each run's request from the listings.
  const requests = new Map<string, T.SimulationRequest | undefined>();
  const grids = new Map<string, T.SimulationRun['grid']>();
  const remember = (r: T.SimulationRun) => { requests.set(r.run_id, r.request); if (r.grid) grids.set(r.run_id, r.grid); return r; };
  /** B60: citywide 30 m runs (A30, CR-022) hold ~2.4 M cells; a JSON depth frame is ~11 MB. */
  const isBig = (id: string) => { const g = grids.get(id); return !!g && g.rows * g.cols > BIG_GRID_CELLS; };
  const known = async (id: string) => { if (!requests.has(id) || !grids.has(id)) await get<T.SimulationRun>(`/simulations/${encodeURIComponent(id)}`).then(remember).catch(() => requests.set(id, requests.get(id))); };
  const gridParams = (id: string) => { const rq = requests.get(id); return rq?.resolution === 'focus' ? { resolution: 'focus', focus_area: rq.focus_area } : {}; };
  return {
    kind: 'api',
    status: () => get<T.EngineStatus>('/status'),
    overview: () => get<T.Overview>('/overview'),
    events: () => get<T.EventList>('/events'),
    weather: (refresh = false) => get<T.Weather>(`/weather${q({ refresh: refresh || undefined })}`),
    createSimulation: (req: SimulationRequest) => call<T.SimulationAccepted>(fetcher, '/simulations', { method: 'POST', body: JSON.stringify(req) }),
    listSimulations: async () => {
      // B75: follow next_cursor (pages of 50; live runs accumulate every 3 h, so past-flood runs can sit beyond page 1)
      const all: T.SimulationRun[] = [];
      let cursor: string | null | undefined;
      for (let page = 0; page < 8; page += 1) {
        const l = await get<T.SimulationList>(`/simulations${q({ limit: 50, cursor: cursor ?? undefined })}`);
        all.push(...l.runs);
        cursor = (l as { next_cursor?: string | null }).next_cursor;
        if (!cursor || !l.runs.length) break;
      }
      all.forEach(remember);
      return { runs: all } as T.SimulationList;
    },
    catalogue: async () => {
      const l = await get<T.CatalogueList>('/simulations?view=catalogue');
      // an API without the view returns the plain list (no catalogue_role): fall back to the client rule
      if (!l.runs.length || !l.runs.every((r) => r.catalogue_role)) return null;
      l.runs.forEach(remember);
      return l;
    },
    getSimulation: (id) => get<T.SimulationRun>(`/simulations/${encodeURIComponent(id)}`).then(remember),
    depth: async (id, frame, layer: DepthLayer = 'depth_mean') => {
      await known(id);
      // big grids: the panels and the Cesium fallback read every 4th cell from the binary frame (B59 depth.bin);
      // the Mapbox 3D water streams full-resolution depth tiles itself
      if (isBig(id)) return depthBin(fetcher, id, frame, layer, BIG_GRID_STRIDE);
      return get<T.DepthFrame>(`/simulations/${encodeURIComponent(id)}/depth${q({ frame_index: frame, layer, ...gridParams(id) })}`);
    },
    liveStatus: () => get<T.LiveStatus>('/live/status'),
    liveLatest: () => get<T.LiveLatest>('/live/latest'),
    liveRefresh: () => call<T.LiveRefreshAccepted>(fetcher, '/live/refresh', { method: 'POST' }),
    flow: (id, frame, stride = 4) => get<T.FlowFrame>(`/simulations/${encodeURIComponent(id)}/flow${q({ frame_index: frame, stride })}`),
    buildings: (id, frame, bbox) => get<T.BuildingDepthPage>(`/simulations/${encodeURIComponent(id)}/buildings${q({ frame_index: frame, bbox: bboxParam(bbox), limit: 5000 })}`),
    wards: (id, frame) => get<T.WardSummaryList>(`/simulations/${encodeURIComponent(id)}/wards${q({ frame_index: frame })}`),
    roadNetwork: () => get<T.RoadNetwork>('/static/road-network'),
    roadStates: async (id, frame, signal) => {
      const res = await fetcher(`${V3_BASE}/simulations/${encodeURIComponent(id)}/roads.bin${q({ frame_index: frame })}`, { headers: { Accept: 'application/octet-stream' }, signal });
      if (!res.ok) {
        let body: ApiError | null = null;
        try { body = (await res.json()) as ApiError; } catch { body = null; }
        throw new ApiRequestError(res.status, body);
      }
      return parseTgr1(await res.arrayBuffer());
    },
    roads: (id, frame, bbox, threshold) => get<T.RoadFeatureCollection>(`/simulations/${encodeURIComponent(id)}/roads${q({ frame_index: frame, bbox: bboxParam(bbox), blocked_depth_threshold_m: threshold })}`),
    shelters: (id, frame, factor) => get<T.ShelterReport>(`/simulations/${encodeURIComponent(id)}/shelters${q({ frame_index: frame, capacity_factor: factor })}`),
    // big grids generate tens of thousands of watch-level incidents per frame: ask for warning and above
    incidents: async (id, frame, min?: Severity) => { await known(id); const m = isBig(id) && (!min || min === 'watch' || min === 'info') ? 'warning' : min; return get<T.IncidentList>(`/simulations/${encodeURIComponent(id)}/incidents${q({ frame_index: frame, min_severity: m })}`); },
    emergencyPlan: (id, frame) => get<T.EmergencyPlan>(`/simulations/${encodeURIComponent(id)}/emergency-plan${q({ frame_index: frame })}`),
    comparison: (id, base) => get<T.Comparison>(`/simulations/${encodeURIComponent(id)}/comparison${q({ baseline_run_id: base })}`),
    route: (req: RouteRequest) => call<T.RouteResponse>(fetcher, '/routes', { method: 'POST', body: JSON.stringify(req) }),
    getResources: () => get<T.ResourceSet>('/scenario-resources'),
    putResources: (set: ResourceSet) => call<T.ResourceSet>(fetcher, '/scenario-resources', { method: 'PUT', body: JSON.stringify(set) }),
    staticLayer: (layer: StaticLayer, bbox) => get<T.StaticFeatureCollection>(`/static/${layer}${q({ bbox: bboxParam(bbox), limit: layer === 'rivers' ? undefined : 5000 })}`),
    wardSeries: (id, ward) => get<T.WardSeries>(`/simulations/${encodeURIComponent(id)}/wards/${ward}/series`),
    reservoirs: () => get<T.ReservoirSet>('/reservoirs'),
    evacuation: (id, frame, o = {}) => get<T.Evacuation>(`/simulations/${encodeURIComponent(id)}/evacuation${q({ frame_index: frame, ward_id: o.wardId, threshold_m: o.thresholdM, capacity_factor: o.capacityFactor })}`),
    system: () => get<T.SystemInfo>('/system'),
  };
}

/**
 * Picks the live C4 v3 API when GET /v3/status answers 200 with an engine; otherwise the typed fixtures.
 * A 500 / 502 from the dev proxy means the proxy is up but the service is restarting (ECONNREFUSED behind it): show
 * "reconnecting" and ask again every `retryMs` for up to `restartWaitMs` before falling back. No answer at all (no
 * proxy, a timeout) falls back at once, as before. Also run when the user presses "Retry API".
 */
export async function resolveApi(fixtures: () => Promise<TwinGuardApi>, fetcher: Fetcher = fetch, timeoutMs = 2500, restartWaitMs = 20000, retryMs = 2500): Promise<TwinGuardApi> {
  const t0 = Date.now();
  for (let attempt = 0; ; attempt += 1) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    let restarting = false;
    try {
      const res = await fetcher(`${V3_BASE}/status`, { signal: controller.signal, headers: { Accept: 'application/json' } });
      if (res.ok) {
        const body = (await res.json()) as Partial<T.EngineStatus>;
        if (typeof body.engine_version === 'string' && typeof body.running === 'boolean') { if (attempt > 0) setServiceState('ok'); return createHttpApi(fetcher); }
      }
      restarting = res.status === 500 || res.status === 502;
    } catch {
      /* not mounted yet: fall through to fixtures */
    } finally {
      clearTimeout(timer);
    }
    if (!restarting || Date.now() - t0 + retryMs > restartWaitMs) break;
    if (attempt === 0) { console.info(`[tg-reconnect] ${typeof location !== 'undefined' ? new URL(`${V3_BASE}/status`, location.href).href : `${V3_BASE}/status`}`); setServiceState('reconnecting'); }
    await new Promise((r) => setTimeout(r, retryMs));
  }
  setServiceState('ok');
  return fixtures();
}
