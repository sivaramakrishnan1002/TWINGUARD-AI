import { FOCUS_AREAS } from '../api/fixtures';
import type * as T from '../api/v3types';

/** Citywide (A25 120 m) vs 30 m focus-area runs; legacy/fixture runs without a request count as citywide. */
export const isFocusRun = (r: T.SimulationRun | null | undefined) => r?.request?.resolution === 'focus';

/** Grid size for labels: the run's own grid when listed, else the C4 v3 defaults for the resolution. */
export function runCellSize(r: T.SimulationRun): number | null {
  if (r.grid?.cell_size_m) return r.grid.cell_size_m;
  if (!r.request) return null;
  return r.request.resolution === 'focus' ? 30 : 120;
}

export function focusAreaLabel(r: T.SimulationRun | null | undefined): string | null {
  const id = r?.request?.focus_area;
  return id ? FOCUS_AREAS.find((a) => a.id === id)?.label ?? id : null;
}

/** e.g. "Chennai floods, Dec 2015 · citywide 120 m · 48 h" or "Velachery focus 30 m · Chennai floods, Dec 2015 · 24 h". */
/** 30 m citywide grid version (contract 3c57c2f): grid.grid_version, stored 30 m runs without it are v1; null otherwise. */
export function gridVersion(r: T.SimulationRun | null | undefined): 'v1' | 'v2' | null {
  if (!r || isFocusRun(r)) return null;
  const cell = runCellSize(r);
  if (cell !== 30) return null;
  // the run's grid wins; listings may omit it, then the request says which grid was asked for; neither = stored v1 run
  const req = (r.request as { grid_version?: 'v1' | 'v2' } | undefined)?.grid_version;
  return r.grid?.grid_version ?? (r.grid?.grid_name ? (r.grid.grid_name.endsWith('_v2') ? 'v2' : 'v1') : req ?? 'v1');
}
/** "30 m v2 (pit-filled)" / "30 m v1" for citywide 30 m runs. */
export const gridVersionLabel = (v: 'v1' | 'v2' | null) => (v === 'v2' ? 'v2 (pit-filled)' : v === 'v1' ? 'v1' : '');

export function runTitle(r: T.SimulationRun): string {
  const base = r.label ?? r.run_id;
  const cell = runCellSize(r);
  const hours = r.request?.duration_hours ?? (r.frames.length > 1 && r.frame_interval_minutes ? Math.round(((r.frames.length - 1) * r.frame_interval_minutes) / 60) : null);
  const h = hours ? ` · ${hours} h` : '';
  if (isFocusRun(r)) return `${focusAreaLabel(r) ?? 'Focus'} focus${cell ? ` ${cell} m` : ''} · ${base}${h}`;
  const gv = gridVersion(r);
  return `${base}${r.request ? ` · citywide${cell ? ` ${cell} m` : ''}${gv ? ` ${gv}` : ''}` : ''}${h}`;
}

/** Completed citywide runs first, then completed focus runs, then running/queued/failed; newest first within each. */
export function sortRuns(runs: T.SimulationRun[]): T.SimulationRun[] {
  const rank = (r: T.SimulationRun) => (r.state === 'completed' ? (isFocusRun(r) ? 1 : 0) : r.state === 'failed' ? 3 : 2);
  return [...runs].sort((a, b) => rank(a) - rank(b) || (b.created_at ?? '').localeCompare(a.created_at ?? ''));
}

/** The citywide run that gives a focus run its city context: same forcing (event/forecast/custom), longest overlap. */
export function contextRunFor(run: T.SimulationRun | null, runs: T.SimulationRun[]): T.SimulationRun | null {
  if (!run || !isFocusRun(run)) return null;
  const city = runs.filter((r) => r.state === 'completed' && !isFocusRun(r) && r.frames.length);
  const sameForcing = (r: T.SimulationRun) => r.mode === run.mode && (run.mode !== 'event' || r.request?.event_key === run.request?.event_key);
  const pool = city.filter(sameForcing);
  const covers = (r: T.SimulationRun) => (r.request?.duration_hours ?? 0) >= (run.request?.duration_hours ?? 0);
  return pool.find(covers) ?? pool[0] ?? null;
}

/** Index of the frame in `run` closest in valid time to `iso` (null when the run has no frames). */
export function nearestFrameByTime(run: T.SimulationRun, iso: string | undefined): number | null {
  if (!run.frames.length) return null;
  if (!iso) return run.frames[0].index;
  const t = Date.parse(iso);
  let best = run.frames[0];
  for (const f of run.frames) if (Math.abs(Date.parse(f.valid_time_utc) - t) < Math.abs(Date.parse(best.valid_time_utc) - t)) best = f;
  return best.index;
}

/** Run kind from the API, or derived from the request mode for older runs and saved results. */
export function runKindOf(r: T.SimulationRun | null | undefined): T.RunKind | null {
  if (!r) return null;
  if (r.run_kind) return r.run_kind;
  const mode = r.request?.mode ?? r.mode;
  return mode === 'event' ? 'REPLAY' : mode === 'what_if' ? 'WHAT_IF' : mode === 'custom' ? 'CUSTOM' : mode === 'forecast' ? 'FORECAST' : null;
}

/** Badge text from run_kind: LIVE FORECAST | REPLAY | WHAT-IF | CUSTOM | FORECAST; DEMO / SIMULATION before a run is known. */
export function badgeFor(kind: T.RunKind | null): 'LIVE FORECAST' | 'REPLAY' | 'WHAT-IF' | 'CUSTOM' | 'FORECAST' | 'DEMO / SIMULATION' {
  return kind === 'LIVE_FORECAST' ? 'LIVE FORECAST' : kind === 'REPLAY' ? 'REPLAY' : kind === 'WHAT_IF' ? 'WHAT-IF' : kind === 'CUSTOM' ? 'CUSTOM' : kind === 'FORECAST' ? 'FORECAST' : 'DEMO / SIMULATION';
}

/** Default when live is unavailable: the newest completed citywide event replay, else the newest completed citywide run. */
export function defaultRun(runs: T.SimulationRun[]): T.SimulationRun | null {
  const city = runs.filter((r) => r.state === 'completed' && !isFocusRun(r));
  return city.find((r) => runKindOf(r) === 'REPLAY') ?? city[0] ?? runs.find((r) => r.state === 'completed') ?? null;
}

/** The fixed disclaimer (contract const), shown on every tab. */
export const LIVE_DISCLAIMER = 'Model forecast — not an official warning';

/** An input that is an assumption rather than an observation (e.g. A28 reservoir outlet inflow). */
export const isAssumptionInput = (i: { name: string; source?: string | null; source_mode?: string }) => /inflow|release/i.test(i.name) || /assumption/i.test(i.source ?? '') || i.source_mode === 'SCENARIO_INPUT';

export const istTime = (iso?: string | null) => (iso ? new Date(iso).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Kolkata' }) : '—');

/* ───────── B75 (owner): curated run catalogue for every run picker ───────── */

/** The past floods the product offers (one canonical run each). */
export const PAST_FLOODS = [
  { year: '2015', label: 'Chennai floods, Dec 2015' },
  { year: '2021', label: 'Chennai heavy rain, Nov 2021' },
  { year: '2023', label: 'Cyclone Michaung, Dec 2023' },
] as const;
export interface RunCatalogue { live: T.SimulationRun[]; events: { label: string; run: T.SimulationRun }[]; scenarios: T.SimulationRun[]; ids: Set<string>; members: Map<string, string>; featured: Map<string, string> }
const eventYear = (r: T.SimulationRun) => (r.request?.event_key ?? '').slice(0, 4) || (r.label?.match(/(20\d\d)/)?.[1] ?? '');
/**
 * Owner rule: only today's live forecast (latest live run and its completed members), the past floods (2015, 2021,
 * 2023; per event the completed citywide run on the finest grid, v2 preferred, newest), and the user's recent
 * scenarios (what-if / custom / on-demand forecast, newest 6). No old live forecasts, focus/test runs, duplicates or
 * failed runs. Until the API's catalogue endpoint lands this is decided client-side from the run list.
 */
export function runCatalogue(runs: T.SimulationRun[], liveRunId: string | null, live?: T.LiveStatus | null, api?: T.CatalogueList | null, now = Date.now()): RunCatalogue {
  const members = new Map((live?.latest?.members ?? []).filter((m) => m.run_id).map((m) => [m.run_id as string, `${m.role}: ${m.label ?? m.model}`]));
  if (api && api.runs.length) {
    // B76: the API decides (order: canonical events by date, live headline + members, recent user runs)
    const by = (role: T.CatalogueRole) => api.runs.filter((r) => r.catalogue_role === role);
    // a role group the API leaves empty (e.g. canonical map not populated yet) falls back to the client rule
    const local = runCatalogue(runs, liveRunId, live, null, now);
    let events = by('canonical_event').map((r) => ({ label: r.featured_label ?? PAST_FLOODS.find((e) => eventYear(r) === e.year)?.label ?? runTitle(r), run: r as T.SimulationRun }));
    if (!events.length) events = local.events;
    let liveList = [...by('live_latest'), ...by('live_member')] as T.SimulationRun[];
    if (!liveList.length) liveList = local.live;
    const scenarios = by('recent_user') as T.SimulationRun[];
    const ids = new Set([...liveList, ...events.map((e) => e.run), ...scenarios].map((r) => r.run_id));
    return { live: liveList, events, scenarios, ids, members, featured: new Map(api.runs.filter((r) => r.featured_label).map((r) => [r.run_id, r.featured_label as string])) };
  }
  const done = runs.filter((r) => r.state === 'completed');
  const lives = done.filter((r) => runKindOf(r) === 'LIVE_FORECAST').sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''));
  const head = (liveRunId ? done.find((r) => r.run_id === liveRunId) : null) ?? lives.find((r) => !/member/i.test(r.label ?? '')) ?? lives[0] ?? null;
  const memberIds = new Set((live?.latest?.members ?? []).filter((m) => m.state === 'completed' && m.run_id).map((m) => m.run_id as string));
  const liveList = head ? [head, ...done.filter((r) => memberIds.has(r.run_id) && r.run_id !== head.run_id)] : [];
  const events: { label: string; run: T.SimulationRun }[] = [];
  for (const ev of PAST_FLOODS) {
    const c = done.filter((r) => runKindOf(r) === 'REPLAY' && !isFocusRun(r) && eventYear(r) === ev.year)
      .sort((a, b) => (a.grid?.cell_size_m ?? 999) - (b.grid?.cell_size_m ?? 999) || Number(gridVersion(b) === 'v2') - Number(gridVersion(a) === 'v2') || (b.created_at ?? '').localeCompare(a.created_at ?? ''))[0];
    if (c) events.push({ label: ev.label, run: c });
  }
  // contract recent_user: at most 5 completed custom / forecast / what-if runs from the last 24 h, newest first
  const scenarios = done.filter((r) => { const k = runKindOf(r); return (k === 'WHAT_IF' || k === 'CUSTOM' || k === 'FORECAST') && now - Date.parse(r.created_at ?? '') <= 24 * 3600_000; })
    .sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? '')).slice(0, 5);
  const ids = new Set([...liveList, ...events.map((e) => e.run), ...scenarios].map((r) => r.run_id));
  return { live: liveList, events, scenarios, ids, members, featured: new Map() };
}
/** Short option text for a catalogue entry. */
export function catalogueLabel(r: T.SimulationRun, cat: RunCatalogue): string {
  const grid0 = r.grid ? ` · ${r.grid.cell_size_m} m${gridVersion(r) === 'v2' ? ' v2' : ''}` : '';
  // featured labels that already name the grid ("… 60 m)") are not suffixed again
  if (cat.featured.has(r.run_id)) { const f = cat.featured.get(r.run_id)!; return /\d+ m\b/.test(f) ? f : `${f}${grid0}`; }
  const ev = cat.events.find((e) => e.run.run_id === r.run_id);
  const grid = r.grid ? ` · ${r.grid.cell_size_m} m${gridVersion(r) === 'v2' ? ' v2' : ''}` : '';
  if (ev) return `${ev.label}${grid}`;
  if (runKindOf(r) === 'LIVE_FORECAST') return cat.live[0]?.run_id === r.run_id ? `Live forecast (today) · ${istTime(r.created_at)} IST${grid}` : `Live member · ${cat.members.get(r.run_id) ?? r.label ?? r.run_id}${grid}`;
  return runTitle(r);
}

/** B80: a run's flood frames are readable (absent flag = older API: assume yes). */
export const framesOk = (r: T.SimulationRun | null | undefined) => !!r && r.frames_available !== false;
/** B80: the baseline a what-if was built on (or null). */
export const whatIfBase = (r: T.SimulationRun | null | undefined) => r?.request?.what_if?.base_run_id ?? null;
/** B80: plain-language reason a run's frames are gone ("" when they are available). */
export function framesGoneText(r: T.SimulationRun | null | undefined, role: 'Baseline' | 'What-if'): string {
  if (!r || framesOk(r)) return '';
  return r.frames_removed_reason === 'live_retention'
    ? `${role} flood frames were cleared by the automatic clean-up (only the newest 4 live forecasts keep them)`
    : r.state !== 'completed' ? `${role} run is ${r.state}: no flood frames yet` : `${role} flood frames are not available on the server`;
}
/**
 * B80: the default what-if to show. Recent scenarios (last 24 h) first, then older ones; within each, a scenario whose
 * own frames and whose baseline's frames are both available wins, then the wetter-than-baseline one, then the newest.
 */
export function pickWhatIf(recent: T.SimulationRun[], older: T.SimulationRun[], all: T.SimulationRun[]): T.SimulationRun | null {
  const byId = new Map(all.map((r) => [r.run_id, r]));
  const viewable = (r: T.SimulationRun) => framesOk(r) && (!whatIfBase(r) || framesOk(byId.get(whatIfBase(r)!) ?? null));
  const wetter = (r: T.SimulationRun) => (r.request?.what_if?.rainfall_scale_pct ?? 0) > 100;
  for (const group of [recent, older]) {
    const ok = group.filter(viewable);
    const pick = ok.find(wetter) ?? ok[0];
    if (pick) return pick;
  }
  return recent.find(wetter) ?? recent[0] ?? older.find(wetter) ?? older[0] ?? null;
}
