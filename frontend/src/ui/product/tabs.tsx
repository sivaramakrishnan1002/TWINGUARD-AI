import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { depthClass, type FocusFile } from '../api/fixtures';
import { haversineM } from '../api/geo';
import { ApiRequestError } from '../api/v3types';
import type * as T from '../api/v3types';
import { EDGE_STYLE } from '../twin/constants';
import type { PickInfo, TwinLayers } from '../twin/Twin3D';
import { Columns, Donut, LineChart } from './Charts';
import { DEFAULT_LAYERS, Icon, LAYER_LABELS, MapStage, RunOptions, Timeline, sampleFrames, useGazetteer, type ProductSection } from './ProductExperience';
import { depthHistogram, frameArea, type TwinData } from './state';
import { badgeFor, catalogueLabel, gridVersion, gridVersionLabel, isAssumptionInput, runCatalogue, runKindOf } from './runs';
import { modelShort, spreadFor } from './ForecastSpread';

interface TabProps { data: TwinData; go: (s: ProductSection) => void }

/* ───────── shared bits ───────── */

/** B70: the lower panel rows mount when the browser is idle after a tab switch (the map and side panels first), so the
 *  switch itself stays smooth on integrated graphics. Server rendering (tests) renders them immediately. */
function DeferredRow({ className, children }: { className: string; children: ReactNode }) {
  const [ready, setReady] = useState(typeof window === 'undefined');
  useEffect(() => {
    if (ready) return;
    const w = window as Window & { requestIdleCallback?: (f: () => void, o?: { timeout: number }) => number; cancelIdleCallback?: (h: number) => void };
    const h = w.requestIdleCallback ? w.requestIdleCallback(() => setReady(true), { timeout: 700 }) : window.setTimeout(() => setReady(true), 150);
    return () => { if (w.cancelIdleCallback) w.cancelIdleCallback(h); else window.clearTimeout(h); };
  }, [ready]);
  return ready ? <div className={className}>{children}</div> : <div className={`${className} tg-deferred`} aria-busy="true" />;
}

function Panel({ title, icon, sub, actions, children, className = '' }: { title: string; icon?: string; sub?: string; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`tg-panel ${className}`} aria-label={title}>
      <header className="tg-panel__head"><h2>{icon && <Icon name={icon} />}{title}{sub && <small> {sub}</small>}</h2>{actions && <div className="tg-panel__actions">{actions}</div>}</header>
      <div className="tg-panel__body">{children}</div>
    </section>
  );
}
function Stat({ label, value, unit, note, tone, icon }: { label: string; value: ReactNode; unit?: string; note?: ReactNode; tone?: 'red' | 'amber' | 'cyan' | 'green' | 'violet'; icon?: string }) {
  return (
    <div className={`tg-stat${tone ? ` tg-stat--${tone}` : ''}`}>
      {icon && <span className="tg-stat__icon"><Icon name={icon} size={22} /></span>}
      <div><span className="tg-stat__label">{label}</span><strong className="tg-stat__value">{value}{unit && <small> {unit}</small>}</strong>{note && <span className="tg-stat__note">{note}</span>}</div>
    </div>
  );
}
const fmtN = (v: number | null | undefined, d = 1) => (v === null || v === undefined ? '—' : v.toLocaleString('en-IN', { maximumFractionDigits: d }));
const fmtTime = (iso?: string | null) => (iso ? `${iso.slice(0, 16).replace('T', ' ')} UTC` : '—');
const sevTone = (s: T.Severity) => (s === 'critical' ? 'red' : s === 'warning' ? 'amber' : s === 'watch' ? 'cyan' : 'green');
const errText = (e: unknown) => (e instanceof ApiRequestError ? `${e.body?.detail ?? e.message}${e.body?.retry_after_s ? ` (retry in ${e.body.retry_after_s} s)` : ''}` : e instanceof Error ? e.message : String(e));

const SHARES = new WeakMap<T.RoadFeatureCollection, Record<T.EdgeState, number>>();
/** km of road per state, cached per roads response (panels re-render every frame during playback). */
function roadShares(roads: T.RoadFeatureCollection | null) {
  if (roads && SHARES.has(roads)) return SHARES.get(roads)!;
  const out = roadSharesRaw(roads);
  if (roads) SHARES.set(roads, out);
  return out;
}
function roadSharesRaw(roads: T.RoadFeatureCollection | null) {
  const km: Record<T.EdgeState, number> = { ASSESSED_PASSABLE: 0, ASSESSED_BLOCKED: 0, UNKNOWN: 0 };
  for (const f of roads?.features ?? []) {
    let m = 0;
    const c = f.geometry.coordinates;
    for (let i = 1; i < c.length; i += 1) m += haversineM(c[i - 1], c[i]);
    km[f.properties.state] += m / 1000;
  }
  return km;
}
function RoadDonut({ roads, size = 130, compact = false }: { roads: T.RoadFeatureCollection | null; size?: number; compact?: boolean }) {
  const km = roadShares(roads);
  const total = km.ASSESSED_PASSABLE + km.ASSESSED_BLOCKED + km.UNKNOWN;
  return <Donut title="Road status" size={size} compact={compact} centre={total ? `${Math.round((km.ASSESSED_PASSABLE / total) * 100)}%` : '—'} sub="passable"
    slices={(Object.keys(km) as T.EdgeState[]).map((k) => ({ label: `${EDGE_STYLE[k].label} (${km[k].toFixed(0)} km)`, value: km[k], color: EDGE_STYLE[k].color }))} />;
}
export function focusStats(focus: FocusFile | null, depth: T.DepthFrame | null) {
  const counts: Record<T.DepthClass, number> = { dry: 0, lt_0_15: 0, '0_15_to_0_5': 0, '0_5_to_1_0': 0, gt_1_0: 0, unknown: 0 };
  let osmLevels = 0;
  if (focus) for (const [, levels, e, n] of focus.buildings) {
    if (levels) osmLevels += 1;
    let d: number | null = null;
    if (depth) {
      const c = Math.floor((e - depth.grid.origin_x_m) / depth.grid.cell_size_m);
      const r = Math.floor((depth.grid.origin_y_m - n) / depth.grid.cell_size_m);
      d = r >= 0 && c >= 0 && r < depth.rows && c < depth.cols ? depth.values[r][c] : null;
    }
    counts[depthClass(d)] += 1;
  }
  return { counts, total: focus?.buildings.length ?? 0, osmLevels, affected: counts['0_15_to_0_5'] + counts['0_5_to_1_0'] + counts.gt_1_0 };
}
/** Inundated area (>= 0.10 m) for up to 12 evenly sampled frames of a run; labels match the sampled frames. */
/**
 * B83: the current frame's max depth and wet area. The API's full-resolution per-frame values (B78) when present
 * ("exact"); otherwise the loaded raster, which for 30 m citywide runs is a 1-in-N cell sample (a lower bound for the
 * max, an estimate for the area) and must be labelled as such.
 */
export function frameStats(run: T.SimulationRun | null | undefined, frameIndex: number, depth: T.DepthFrame | null | undefined): { max: number | null; area: number | null; exact: boolean; stride: number } {
  const f = run?.frames.find((x) => x.index === frameIndex);
  if (f && f.max_depth_m != null && f.wet_area_km2 != null) return { max: f.max_depth_m, area: f.wet_area_km2, exact: true, stride: 1 };
  return { max: depth?.max_value ?? null, area: frameArea(depth ?? null), exact: false, stride: depth?.display_stride ?? 1 };
}

function useFrameAreas(data: TwinData, runId: string | null) {
  const [state, setState] = useState<{ idx: number[]; labels: string[]; areas: (number | null)[] }>({ idx: [], labels: [], areas: [] });
  useEffect(() => {
    const run = data.runs.find((r) => r.run_id === runId);
    if (!data.api || !run) { setState({ idx: [], labels: [], areas: [] }); return; }
    let live = true;
    const idx = sampleFrames(run.frames.length, 12);
    const labels = idx.map((i) => `T+${Math.round((run.frames[i].elapsed_minutes ?? 0) / 60)}h`);
    if (idx.every((i) => run.frames[i].wet_area_km2 != null)) { setState({ idx, labels, areas: idx.map((i) => run.frames[i].wet_area_km2 as number) }); return () => { live = false; }; }
    Promise.all(idx.map((i) => data.api!.depth(run.run_id, run.frames[i].index).then((d) => frameArea(d, 0.1)).catch(() => null))).then((a) => live && setState({ idx, labels, areas: a }));
    return () => { live = false; };
  }, [data.api, data.runs, runId]);
  return state;
}
const nearestIdx = (idx: number[], f: number) => (idx.length ? idx.reduce((best, v, k) => (Math.abs(v - f) < Math.abs(idx[best] - f) ? k : best), 0) : undefined);
async function waitForRun(api: T.TwinGuardApi, accepted: T.SimulationAccepted, onProgress: (p: string) => void): Promise<T.SimulationRun> {
  for (let i = 0; i < 180; i += 1) {
    const run = await api.getSimulation(accepted.run_id);
    if (run.state === 'completed') return run;
    if (run.state === 'failed') throw new Error(run.error ?? 'Simulation failed.');
    onProgress(`${run.state} ${run.progress_pct != null ? `${Math.round(run.progress_pct)}%` : ''}`);
    await new Promise((r) => setTimeout(r, 2000));
  }
  throw new Error('Simulation did not finish in time.');
}
function RunSelect({ data, label = 'Simulation run', value, onChange, completedOnly = false }: { data: TwinData; label?: string; value?: string; onChange?: (id: string) => void; completedOnly?: boolean }) {
  return (
    <label className="tg-field"><span>{label}</span>
      <select aria-label={label} value={value ?? data.runId} onChange={(e) => (onChange ?? data.setRunId)(e.target.value)}>
        <RunOptions data={data} value={value ?? data.runId} exclude={completedOnly ? [] : []} />
      </select>
    </label>
  );
}
function IncidentRow({ i, onClick, active, area = '' }: { i: T.Incident; onClick?: () => void; active?: boolean; area?: string }) {
  return (
    <button type="button" className={`tg-alert tg-alert--${sevTone(i.severity)}${active ? ' is-active' : ''}`} onClick={onClick} aria-pressed={active}>
      <span className="tg-alert__sev">{i.severity}</span>
      <span className="tg-alert__text"><strong>{incidentTitle(i, area)}</strong><small>{i.type.replace(/_/g, ' ')} · generated · {fmtTime(i.valid_time_utc)}</small></span>
    </button>
  );
}
function PickCard({ pick }: { pick: PickInfo | null }) {
  if (!pick) return <p className="tg-muted">Click a building, road, shelter, incident or water cell on the map.</p>;
  return (
    <div className="tg-pick">
      <strong>{pick.title}</strong>
      <small>{pick.location.lat.toFixed(5)}° N, {pick.location.lon.toFixed(5)}° E</small>
      <dl>{pick.lines.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
    </div>
  );
}

/* ───────── alerts grouped by type and area ───────── */

const ALERT_KIND: Record<T.Incident['type'], { label: string; icon: string }> = {
  building_flooding: { label: 'Urban flood risk', icon: 'building' },
  road_blocked: { label: 'Roads blocked', icon: 'route' },
  shelter_unreachable: { label: 'Shelters cut off', icon: 'shelter' },
  population_cut_off: { label: 'Population cut off', icon: 'people' },
  reservoir_release: { label: 'Reservoir release', icon: 'dam' },
};
const SEV_RANK: Record<T.Severity, number> = { critical: 3, warning: 2, watch: 1, info: 0 };
export interface AlertGroup { type: T.Incident['type']; severity: T.Severity; count: number; bySeverity: Record<T.Severity, number>; areas: string[]; detail: string; first: T.Incident }
/** Group generated incidents by type; name the worst-hit areas from the nearest gazetteer locality (rank 1–2). */
/** Nearest named locality (gazetteer rank 1–2) within ~3 km, '' when none. */
export function localityFinder(places: { name: string; lon: number; lat: number; rank: number }[]) {
  const anchors = places.filter((p) => p.rank <= 2);
  const kx = Math.cos((13 * Math.PI) / 180);
  const memo = new Map<string, string>();
  return (lon: number, lat: number) => {
    const key = `${Math.round(lon * 1000)},${Math.round(lat * 1000)}`;
    const m = memo.get(key);
    if (m !== undefined) return m;
    let best = ''; let bd = Infinity;
    for (const p of anchors) { const dx = (p.lon - lon) * kx; const dy = p.lat - lat; const d = dx * dx + dy * dy; if (d < bd) { bd = d; best = p.name; } }
    const out = bd < 0.03 * 0.03 ? best : '';
    if (memo.size > 20000) memo.clear();
    memo.set(key, out);
    return out;
  };
}
export function groupAlerts(incidents: T.Incident[], places: { name: string; lon: number; lat: number; rank: number }[]): AlertGroup[] {
  const anchors = places.filter((p) => p.rank <= 2);
  const near = localityFinder(places);
  const groups = new Map<T.Incident['type'], { g: AlertGroup; areas: Map<string, number>; depth: number; sum: number }>();
  for (const i of incidents) {
    let e = groups.get(i.type);
    if (!e) { e = { g: { type: i.type, severity: i.severity, count: 0, bySeverity: { critical: 0, warning: 0, watch: 0, info: 0 }, areas: [], detail: '', first: i }, areas: new Map(), depth: 0, sum: 0 }; groups.set(i.type, e); }
    e.g.count += 1;
    e.g.bySeverity[i.severity] += 1;
    if (SEV_RANK[i.severity] > SEV_RANK[e.g.severity]) { e.g.severity = i.severity; e.g.first = i; }
    const a = anchors.length ? near(i.location.lon, i.location.lat) : '';
    if (a) e.areas.set(a, (e.areas.get(a) ?? 0) + 1 + 4 * SEV_RANK[i.severity] ** 2);
    const m = i.metrics ?? {};
    e.depth = Math.max(e.depth, m.depth_m ?? m.site_depth_m ?? 0);
    e.sum += (i.type === 'building_flooding' ? m.buildings : i.type === 'road_blocked' ? m.blocked_km : i.type === 'shelter_unreachable' ? m.capacity_people : 0) ?? 0;
  }
  const n = (v: number, d = 0) => v.toLocaleString('en-IN', { maximumFractionDigits: d });
  return [...groups.values()].map(({ g, areas, depth, sum }) => {
    const worst = g.bySeverity.critical ? `${n(g.bySeverity.critical)} critical · ` : g.bySeverity.warning ? `${n(g.bySeverity.warning)} warning · ` : '';
    const detail = g.type === 'building_flooding' ? `${worst}${n(sum)} buildings in ${n(g.count)} cells · max ${depth.toFixed(2)} m`
      : g.type === 'road_blocked' ? `${worst}${n(g.count)} segments · ${n(sum, 1)} km · max ${depth.toFixed(2)} m`
        : g.type === 'shelter_unreachable' ? `${worst}${n(g.count)} candidate sites · ${n(sum)} places`
          : `${worst}${n(g.count)} generated`;
    return { ...g, areas: [...areas.entries()].sort((a, b) => b[1] - a[1]).slice(0, 3).map(([k]) => k), detail };
  }).sort((a, b) => SEV_RANK[b.severity] - SEV_RANK[a.severity] || b.count - a.count);
}
function AlertGroupRow({ g, onClick }: { g: AlertGroup; onClick?: () => void }) {
  const k = ALERT_KIND[g.type];
  return (
    <button type="button" className={`tg-alert tg-alert--group tg-alert--${sevTone(g.severity)}`} onClick={onClick}>
      <span className="tg-alert__icon"><Icon name={k.icon} size={20} /></span>
      <span className="tg-alert__text"><strong>{k.label}{g.areas.length ? ` – ${g.areas.join(', ')}` : ''}</strong><small><span className="tg-alert__sev">{g.severity}</span> {g.detail}</small></span>
    </button>
  );
}
/** A readable incident title (the API names unnamed shelter sites "nan"). */
function incidentTitle(i: T.Incident, area = ''): string {
  const m = i.metrics ?? {};
  const at = area ? ` · ${area}` : '';
  if (i.type === 'building_flooding' && m.buildings != null && m.depth_m != null) return `${m.buildings} building${m.buildings === 1 ? '' : 's'} flooded to ${m.depth_m.toFixed(2)} m${at}`;
  if (i.type === 'road_blocked' && m.blocked_km != null) return `${m.blocked_km.toFixed(1)} km of road blocked${m.depth_m != null ? ` (${m.depth_m.toFixed(2)} m)` : ''}${at}`;
  if (i.type === 'shelter_unreachable') { const name = i.title?.replace(/^Shelter unreachable:\s*/i, '') ?? ''; return `Shelter cut off: ${name && !/^(nan|null|undefined)$/i.test(name) ? name : 'unnamed site'}${at}`; }
  return `${i.title ?? i.type.replace(/_/g, ' ')}${at}`;
}

/* ───────── 1 · Command overview (3D city dominant) ───────── */

/** B72: city risk derived from the ward risk counts (no official city-level rule exists). */
export function cityRisk(wards: T.WardSummary[]): { level: 'SEVERE' | 'HIGH' | 'MODERATE' | 'LOW' | '—'; counts: Record<T.RiskLevel, number> } {
  const counts: Record<T.RiskLevel, number> = { severe: 0, high: 0, moderate: 0, low: 0 };
  for (const w of wards) counts[w.risk_level] = (counts[w.risk_level] ?? 0) + 1;
  if (!wards.length) return { level: '—', counts };
  const level = counts.severe > 0 || counts.high >= 0.2 * wards.length ? 'HIGH' : counts.high > 0 || counts.moderate > 0 ? 'MODERATE' : 'LOW';
  return { level, counts };
}
const lakh = (v: number | null | undefined) => (v == null ? '—' : v >= 1e5 ? `${(v / 1e5).toLocaleString('en-IN', { maximumFractionDigits: 1 })} lakh` : v.toLocaleString('en-IN'));

export function OverviewTab({ data, go }: TabProps) {
  const s = data.run?.summary;
  const fs = frameStats(data.run, data.frameIndex, data.depth);
  const { level, counts } = cityRisk(data.wards);
  const gaz = useGazetteer();
  const groups = useMemo(() => groupAlerts(data.incidents, gaz?.places ?? []), [data.incidents, gaz]);
  const affected = data.wards.filter((w) => (w.max_depth_m ?? 0) >= 0.1).length;
  const { spread } = spreadFor({ run: data.run, runId: data.runId, live: data.live });
  const liveSpread = spread ?? data.live?.latest?.forecast_spread ?? null;
  const frames = data.run?.frames ?? [];
  const cur = frames[data.frameIndex];
  return (
    <div className="tg-layout tg-layout--three tg-layout--cmd">
      <div className="tg-col">
        <Panel title="City Risk – Chennai (CMA)" icon="gauge">
          <div className={`tg-risk tg-risk--big tg-risk--${level === 'HIGH' || level === 'SEVERE' ? 'red' : level === 'MODERATE' ? 'amber' : 'green'}`}>
            <strong>{level}</strong>
            <div><small>{counts.severe} severe · {counts.high} high · {counts.moderate} moderate wards</small><small className="tg-source">derived from ward risk</small></div>
          </div>
        </Panel>
        <div className="tg-kpis">
          <Stat icon="waves" label="Max Depth" value={fmtN(s?.max_depth_m ?? fs.max, 2)} unit="m" note={fs.exact ? `this frame ${fmtN(fs.max, 2)} m` : fs.stride > 1 ? `this frame ≥ ${fmtN(fs.max, 2)} m (1-in-${fs.stride} cell sample)` : `this frame ${fmtN(fs.max, 2)} m`} tone="violet" />
          <Stat icon="pin" label="Flooded Area" value={fmtN(s?.flooded_area_km2, 1)} unit="km²" note={fs.exact || fs.stride <= 1 ? `this frame ${fmtN(fs.area, 1)} km²` : `this frame ~${fmtN(fs.area, 1)} km² (1-in-${fs.stride} cell sample)`} tone="cyan" />
          <Stat icon="building" label="Wards Affected" value={<>{fmtN(s?.wards_affected ?? affected, 0)}<small> / {data.wards.length || 200}</small></>} note="peak of the run" tone="amber" />
          <Stat icon="people" label="People Exposed" value={lakh(s?.population_exposed)} note="WorldPop, peak" tone="red" />
        </div>
      </div>
      <div className="tg-col tg-col--map">
        <MapStage data={data} title="Chennai Digital Twin (3D city)" height="fill" layersInit={{ incidents: false, shelters: false }} />
      </div>
      <div className="tg-col">
        <Panel title={`Active Alerts (${Math.min(3, groups.length)})`} icon="alert" actions={<button type="button" className="tg-link" onClick={() => go('emergency')}>View all →</button>}>
          <div className="tg-alerts">{groups.slice(0, 3).map((g) => <AlertGroupRow key={g.type} g={g} onClick={() => go('emergency')} />)}{!groups.length && <p className="tg-muted">No generated alerts for this frame.</p>}</div>
          <p className="tg-source">Alerts are generated from the simulation, not issued warnings.</p>
        </Panel>
        <Panel title="Ward Risk" icon="building" actions={<button type="button" className="tg-link" onClick={() => go('wards')}>Wards →</button>}>
          <ul className="tg-risklegend">{(['severe', 'high', 'moderate', 'low'] as T.RiskLevel[]).map((r) => <li key={r}><i className={`is-${r}`} /><span>{r[0].toUpperCase() + r.slice(1)}</span><b>{counts[r]}</b></li>)}</ul>
        </Panel>
        <Panel title="Forecast Models (72 h)" icon="cloud" actions={liveSpread ? <span className={`tg-chip tg-chip--${liveSpread.agreement === 'disagree' ? 'red' : 'green'}`}>{liveSpread.agreement === 'disagree' ? 'DISAGREE' : 'AGREE'}</span> : undefined}>
          {liveSpread ? <table className="tg-table tg-table--mini"><tbody>{liveSpread.models.map((m) => <tr key={m.model}><th>{modelShort(m)}{m.used_by_run ? <small> · drives run</small> : null}</th><td>{m.status === 'ok' && m.domain_mean_total_mm != null ? `${m.domain_mean_total_mm.toFixed(1)} mm` : '—'}</td></tr>)}</tbody></table>
            : <p className="tg-muted">No live forecast spread yet.</p>}
          <button type="button" className="tg-link" onClick={() => go('forecast')}>Forecast details →</button>
        </Panel>
      </div>
      <div className="tg-span-all">
        <Panel title={`Forecast Timeline${data.run?.live ? ' (next 72 hours)' : ''}`} icon="clock" sub={cur ? `· ${istStamp(cur.valid_time_utc)}` : undefined}>
          <Timeline data={data} />
        </Panel>
      </div>
    </div>
  );
}
/** "18 Nov 08:00 IST" */
export function istStamp(iso?: string | null) {
  if (!iso) return '—';
  const d = new Date(iso);
  return `${d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', timeZone: 'Asia/Kolkata' })} ${d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Kolkata' })} IST`;
}

/* ───────── 2 · Flood simulation ───────── */

export function SimulationTab({ data }: TabProps) {
  const fs = frameStats(data.run, data.frameIndex, data.depth);
  const [mode, setMode] = useState<T.SimMode>('event');
  const [events, setEvents] = useState<T.ApiEvent[]>([]);
  const [eventKey, setEventKey] = useState('2015-12-02');
  const [rain, setRain] = useState<number[]>([5, 12, 30, 45, 22, 8, 2, 0, 0, 0, 0, 0]);
  const [duration, setDuration] = useState(48);
  const [resolution, setResolution] = useState<'citywide' | 'focus'>('citywide');
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const areas = useFrameAreas(data, data.runId);
  const hist = depthHistogram(data.depth);
  useEffect(() => { data.api?.events().then((e) => { setEvents(e.events); if (e.events[0]) setEventKey(e.events[0].event_key); }).catch(() => setEvents([])); }, [data.api]);
  const run = async () => {
    if (!data.api) return;
    setBusy(true);
    setStatus('Submitting…');
    try {
      const req: T.SimulationRequest = { mode, duration_hours: duration, resolution, frame_interval_minutes: 30, ...(resolution === 'focus' ? { focus_area: data.focusArea } : {}),
        ...(mode === 'event' ? { event_key: eventKey } : {}),
        ...(mode === 'custom' ? { custom_rainfall: { start_time_utc: new Date().toISOString().slice(0, 13) + ':00:00Z', interval_minutes: 60, values_mm: rain } } : {}) };
      const acc = await data.api.createSimulation(req);
      setStatus(acc.state === 'cached' ? 'Identical run already computed (cached).' : `Run ${acc.state}…`);
      const done = acc.state === 'cached' ? await data.api.getSimulation(acc.run_id) : await waitForRun(data.api, acc, (p) => setStatus(`Running: ${p}`));
      await data.refreshRuns();
      data.setRunId(done.run_id);
      setStatus(`Completed: ${done.label ?? done.run_id}`);
    } catch (e) {
      setStatus(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const [layers, setLayers] = useState<TwinLayers>({ ...DEFAULT_LAYERS, incidents: false, shelters: false });
  const s = data.run?.summary;
  const frames = data.run?.frames ?? [];
  const cur = frames[data.frameIndex];
  const hh = (m?: number) => (m == null ? '—' : `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`);
  // the run picker: the latest live run, one replay per event, the latest what-if runs
  // B75 (owner): today's live forecast (+ members), the past floods 2015 / 2021 / 2023, the user's recent scenarios
  const cat = useMemo(() => runCatalogue(data.runs, data.liveRunId, data.live, data.catalogue), [data.runs, data.liveRunId, data.live, data.catalogue]);
  const picks = useMemo(() => [...cat.live.slice(0, 1), ...cat.events.map((e) => e.run), ...cat.scenarios.slice(0, 3)], [cat]);
  return (
    <div className="tg-layout tg-layout--three">
      <div className="tg-col">
        <Panel title="Select Run" icon="layers">
          <div className="tg-runpick" role="radiogroup" aria-label="Simulation run">{picks.map((r) => { const k = runKindOf(r); return (
            <label key={r.run_id} className={r.run_id === data.runId ? 'is-active' : ''}><input type="radio" name="sim-run" checked={r.run_id === data.runId} onChange={() => data.setRunId(r.run_id)} />
              <span><b>{k === 'LIVE_FORECAST' ? 'LIVE FORECAST (today)' : badgeFor(k)}</b> {catalogueLabel(r, cat)}<small>{r.grid ? `${r.grid.cell_size_m} m` : ''}{r.summary?.max_depth_m != null ? ` · ${r.summary.max_depth_m.toFixed(2)} m max` : ''}</small></span></label>); })}</div>
          <details className="tg-details"><summary>More (live members, scenarios)</summary><RunSelect data={data} /></details>
        </Panel>
        <Panel title="Simulation Settings" icon="gauge">
          <fieldset className="tg-radio-row"><legend>New run</legend>
            {(['event', 'custom', 'forecast'] as T.SimMode[]).map((m) => <label key={m}><input type="radio" name="sim-mode" checked={mode === m} onChange={() => setMode(m)} />{m === 'event' ? 'Historical event' : m === 'custom' ? 'Custom rainfall' : 'Open-Meteo forecast'}</label>)}
          </fieldset>
          {mode === 'event' && <label className="tg-field"><span>Event</span><select aria-label="Simulation event" value={eventKey} onChange={(e) => setEventKey(e.target.value)}>{events.map((e) => <option key={e.event_key} value={e.event_key}>{e.label}</option>)}</select></label>}
          {mode === 'custom' && <div className="tg-hyeto"><span>Rainfall input (mm per hour)</span>
            <Columns title="Custom hyetograph" unit="mm" labels={rain.map((_, i) => `${i}h`)} values={rain} height={90} />
            <div className="tg-hyeto__inputs">{rain.map((v, i) => <input key={i} type="number" min={0} max={200} value={v} aria-label={`Rainfall hour ${i}`} onChange={(e) => setRain(rain.map((x, j) => (j === i ? Math.max(0, Math.min(200, Number(e.target.value))) : x)))} />)}</div></div>}
          {mode === 'forecast' && <p className="tg-muted">Fetches the Open-Meteo forecast on demand (cached, at most once every 10 minutes).</p>}
          <div className="tg-field-row">
            <label className="tg-field"><span>Duration</span><select aria-label="Duration" value={duration} onChange={(e) => setDuration(Number(e.target.value))}>{[6, 12, 24, 48, 72].map((h) => <option key={h} value={h}>{h} hours</option>)}</select></label>
            <label className="tg-field"><span>Grid size</span><select aria-label="Resolution" value={resolution} onChange={(e) => setResolution(e.target.value as 'citywide' | 'focus')}><option value="citywide">Citywide (default grid)</option><option value="focus">Focus area (30 m)</option></select></label>
          </div>
          <button type="button" className="tg-btn tg-btn--primary tg-btn--wide" onClick={run} disabled={busy || !data.api}><Icon name="play" />Run Simulation</button>
          {status && <p className="tg-status" role="status">{status}</p>}
        </Panel>
        <Panel title="Map Layers" icon="layers">
          <div className="tg-checks">{(['water', 'hqWater', 'buildings', 'roads', 'wards'] as (keyof TwinLayers)[]).map((k) => <label key={k} className="tg-check"><input type="checkbox" checked={layers[k]} onChange={(e) => setLayers({ ...layers, [k]: e.target.checked })} />{k === 'hqWater' ? 'Flow velocity (animated water)' : LAYER_LABELS[k]}</label>)}</div>
        </Panel>
      </div>
      <div className="tg-col tg-col--map">
        <MapStage data={data} title={`GPU Flood Simulation – Chennai CMA${data.run?.grid ? ` · Grid ${data.run.grid.cell_size_m} m` : ''}`} height="fill" layers={layers} onLayers={setLayers} />
        <div className="tg-player"><Timeline data={data} /><span className="tg-player__clock">T + {hh(cur?.elapsed_minutes)} / {hh(frames[frames.length - 1]?.elapsed_minutes)}</span></div>
      </div>
      <div className="tg-col">
        <Panel title="Flood Extent (Current)" icon="waves">
          <ul className="tg-fresh tg-fresh--tight">
            <li><span>Flooded area</span><b>{fs.exact || fs.stride <= 1 ? '' : '~'}{fmtN(fs.area, 1)} km²</b><small>≥ 0.10 m{fs.exact || fs.stride <= 1 ? '' : ` · 1-in-${fs.stride} sample`} · peak {fmtN(s?.flooded_area_km2, 1)} km²</small></li>
            <li><span>Max depth</span><b>{fs.exact || fs.stride <= 1 ? '' : '≥ '}{fmtN(fs.max, 2)} m</b><small>peak {fmtN(s?.max_depth_m, 2)} m</small></li>
            <li><span>Wards affected</span><b>{data.wards.filter((w) => (w.max_depth_m ?? 0) >= 0.1).length} / {data.wards.length || 200}</b></li>
          </ul>
        </Panel>
        <Panel title="Inundation Growth (Area)" icon="waves">
          <LineChart title="Inundation area by frame" unit="km²" xLabels={areas.labels} series={[{ name: 'Area', values: areas.areas.map((a) => a ?? 0), color: '#2fa8ff' }]} highlightIndex={nearestIdx(areas.idx, data.frameIndex)} height={150} />
        </Panel>
        <Panel title="Depth (m)" icon="layers">
          <div className="tg-depthbar" aria-hidden="true"><i /></div>
          <div className="tg-depthbar__ticks"><span>0.05</span><span>0.1</span><span>0.3</span><span>0.5</span><span>1.0</span><span>2.0</span><span>3.0+</span></div>
          <ul className="tg-mini tg-mini--plain">
            <li><i style={{ background: '#2b6f9e' }} /><span>Normal river / lake (permanent)</span></li>
            <li><i style={{ background: 'repeating-linear-gradient(45deg,#c9a227 0 3px,transparent 3px 6px)' }} /><span>Uncertain (terrain data)<small> DEM artefact, hatched ≥ 1 m</small></span></li>
          </ul>
          <p className="tg-source">Colour capped at 3 m (A31){hist.nodata ? ` · ${hist.nodata} no-data cells` : ''}</p>
        </Panel>
        <details className="tg-details tg-panel"><summary>Run details</summary>
          <ul className="tg-fresh">
            <li><span>Run</span><b>{data.run?.state ?? '—'}</b><small>{data.run?.run_id}</small></li>
            <li><span>Engine</span><b>SIMULATED</b><small>{data.run?.provenance.engine_version}</small></li>
            {data.run?.provenance.device?.used && <li><span>Compute</span><b>{data.run.provenance.device.used.toUpperCase()}</b><small>{data.run.provenance.device.name ?? ''}</small></li>}
            <li><span>Water motion</span><b>{data.flow ? 'MODELLED /flow' : 'ESTIMATED'}</b></li>
            <li><span>Grid</span><b>{data.run?.grid ? `${data.run.grid.cell_size_m} m${gridVersion(data.run) ? ` ${gridVersionLabel(gridVersion(data.run))}` : ''}` : '—'}</b></li>
            {(data.run?.provenance.inputs ?? []).map((i, k) => <li key={`${i.name}-${k}`}><span>{i.name.replace(/_/g, ' ')}</span><b>{i.source_mode}{isAssumptionInput(i) && /inflow|release/i.test(i.name) && <em className="tg-assume"> · ASSUMPTION</em>}</b><small>{i.source}</small></li>)}
          </ul>
        </details>
      </div>
    </div>
  );
}

/* B72: shared pieces for the new tab modules */

export { AlertGroupRow, DeferredRow, IncidentRow, Panel, PickCard, RoadDonut, RunSelect, Stat, errText, fmtN, fmtTime, incidentTitle, nearestIdx, roadShares, sevTone, useFrameAreas, waitForRun, SEV_RANK, lakh };
export type { TabProps };
