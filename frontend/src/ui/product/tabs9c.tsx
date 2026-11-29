/**
 * B72 tabs 7–9: What-if Scenario Lab (three 2D extent panels: baseline / what-if / difference), Reservoirs & Rivers
 * (2D schematic with the B74 rivers and the /v3/reservoirs snapshot) and Digital Twin Studio & Data (the 3D twin is
 * dominant here, with lighting presets, water style, a camera tour, and the B74 system / sources / licences panel).
 */
import { useEffect, useMemo, useState } from 'react';
import { FOCUS_AREAS, loadBoundary } from '../api/fixtures';
import { lonLatToUtm } from '../api/geo';
import type * as T from '../api/v3types';
import { TRACKB_REPLAY } from '../evidence/reports';
import { fetchReservoirHistory, CFM_DASHBOARD_URL, type ReservoirSnapshot } from '../reservoir-live/reservoirClient';
import type { PickInfo, TwinLayers } from '../twin/Twin3D';
import { LOD, perfController, type Quality } from '../twin/mapbox/quality';
import { LineChart } from './Charts';
import { CMA_BBOX, FlatLegend, FlatMap, depthRgba, dot, drawRaster, fillGeom, strokeGeom, type BBox } from './flatmap';
import { DEFAULT_LAYERS, Icon, LAYER_LABELS, MapStage, RunOptions, Timeline } from './ProductExperience';
import { framesGoneText, framesOk, pickWhatIf, runCatalogue, runKindOf, runTitle } from './runs';
import { frameArea } from './state';
import { Panel, PickCard, RunSelect, errText, fmtN, lakh, waitForRun, type TabProps } from './tabs';

const NA = ({ why }: { why: string }) => <span className="tg-na" title={why}>—</span>;
const pct = (a?: number | null, b?: number | null) => (a != null && b != null && a !== 0 ? `${b - a >= 0 ? '+' : ''}${(((b - a) / a) * 100).toFixed(0)}%` : '—');

/** Frame of a run nearest its peak time (falls back to the last frame). */
function peakIndex(r: T.SimulationRun | null): number | null {
  if (!r || !r.frames.length) return null;
  const pk = r.summary?.peak_time_utc;
  if (!pk) return r.frames[r.frames.length - 1].index;
  const t = Date.parse(pk);
  return r.frames.reduce((b, f) => (Math.abs(Date.parse(f.valid_time_utc) - t) < Math.abs(Date.parse(b.valid_time_utc) - t) ? f : b), r.frames[0]).index;
}
function usePeakDepth(api: T.TwinGuardApi | null, run: T.SimulationRun | null) {
  const [d, setD] = useState<T.DepthFrame | null>(null);
  useEffect(() => {
    if (!api || !run || !framesOk(run)) { setD(null); return; }
    let on = true;
    api.depth(run.run_id, peakIndex(run)).then((x) => on && setD(x)).catch(() => on && setD(null));
    return () => { on = false; };
  }, [api, run?.run_id, run?.frames_available]);
  return d;
}
/** Depth of frame `f` at a UTM point (null outside its grid). */
function depthAtUtm(f: T.DepthFrame, x: number, y: number): number | null {
  const g = f.grid; const c = Math.floor((x - g.origin_x_m) / g.cell_size_m); const r = Math.floor((g.origin_y_m - y) / g.cell_size_m);
  return r >= 0 && c >= 0 && r < f.rows && c < f.cols ? f.values[r][c] : null;
}

/* ───────── 7 · What-if scenario lab ───────── */

export function WhatIfTab({ data }: TabProps) {
  const done = data.runs.filter((r) => r.state === 'completed');
  // B75: baselines are today's live forecast or a past flood; saved scenarios are the user's recent what-if runs
  const cat = useMemo(() => runCatalogue(data.runs, data.liveRunId, data.live, data.catalogue), [data.runs, data.liveRunId, data.live, data.catalogue]);
  // ?scenario=<run_id> opens a specific what-if (deep link; also how the e2e opens a stale-baseline what-if)
  const [scenarioId, setScenarioId] = useState<string | null>(() => {
    try { const q = typeof window !== 'undefined' ? new URLSearchParams(window.location.search).get('scenario') : null; return q && /^whatif-[0-9TZ]+-[a-f0-9]+$/.test(q) ? q : null; } catch { return null; }
  });
  // a scenario is compared with the run it was built on (an older what-if keeps its own, older baseline)
  const scenBase = done.find((r) => r.run_id === scenarioId)?.request?.what_if?.base_run_id ?? null;
  const baseOk = (id: string) => cat.live.some((r) => r.run_id === id) || cat.events.some((e) => e.run.run_id === id) || (id === scenBase && done.some((r) => r.run_id === id && framesOk(r)));
  const [baseId, setBaseId] = useState(data.runId);
  useEffect(() => {
    if (baseOk(baseId)) return;
    const cur = done.find((r) => r.run_id === data.runId);
    const ev = cur && cat.events.find((e) => e.run.request?.event_key === cur.request?.event_key || (cur.label ?? '').startsWith(e.label));
    const b = (baseOk(data.runId) ? data.runId : null) ?? ev?.run.run_id ?? data.catalogue?.default_baseline_run_id ?? cat.live[0]?.run_id ?? cat.events[0]?.run.run_id;
    if (b) setBaseId(b);
  }, [cat, data.runId, baseId, scenBase]);
  const saved = useMemo(() => cat.scenarios.filter((r) => runKindOf(r) === 'WHAT_IF'), [cat]);
  const [rainPct, setRainPct] = useState(130);
  const [release, setRelease] = useState<Record<T.ReservoirKey, number>>({ CHEMBARAMBAKKAM: 0, POONDI: 0, PUZHAL: 0, CHOLAVARAM: 0 });
  const [tide, setTide] = useState(0);
  const [duration, setDuration] = useState(72);
  const [cell, setCell] = useState<number | 'base'>('base');
  const [cmp, setCmp] = useState<T.Comparison | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const builderBase = done.find((r) => r.run_id === baseId) ?? null;
  // B80: compare with the run the scenario was built on; the builder never offers a baseline without frames
  const base = (scenBase ? done.find((r) => r.run_id === scenBase) : null) ?? builderBase;
  const scen = done.find((r) => r.run_id === scenarioId) ?? null;
  // default: the newest wetter-than-baseline scenario (the Difference panel then shows newly flooded areas)
  // default: the newest wetter-than-baseline recent scenario; with none in the last 24 h, the newest completed what-if of
  // any age (labelled as older), so the three panels are not empty; with none at all, a call to action
  const older = useMemo(() => done.filter((r) => runKindOf(r) === 'WHAT_IF' && !saved.includes(r)).sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? '')), [data.runs, saved]);
  useEffect(() => {
    if (scenarioId) return;
    // B80: prefer a what-if whose own and baseline frames still exist (live retention clears old live runs' frames)
    const pick = pickWhatIf(saved, older, data.runs);
    if (pick) setScenarioId(pick.run_id);
  }, [saved, older, scenarioId, data.runs]);
  useEffect(() => {
    if (!data.api || !scen) { setCmp(null); return; }
    const b = scen.request?.what_if?.base_run_id ?? baseId;
    if (scen.request?.what_if?.base_run_id && scen.request.what_if.base_run_id !== baseId && done.some((r) => r.run_id === scen.request!.what_if!.base_run_id && framesOk(r))) setBaseId(scen.request.what_if.base_run_id);
    // B80: /comparison reads both runs' frames: skip it when either was cleared (it would answer 503)
    const bRun = data.runs.find((r) => r.run_id === b);
    if (!framesOk(scen) || (bRun && !framesOk(bRun))) { setCmp(null); return; }
    data.api.comparison(scen.run_id, b).then(setCmp).catch(() => setCmp(null));
  }, [data.api, scen?.run_id, data.runs]);
  const bd = usePeakDepth(data.api, base);
  const sd = usePeakDepth(data.api, scen);
  const run = async (again?: { base: string; what_if: NonNullable<T.SimulationRequest['what_if']>; duration_hours?: number }) => {
    if (!data.api) return;
    setBusy(true); setStatus('Submitting what-if…');
    try {
      const rel = Object.fromEntries(Object.entries(release).filter(([, v]) => v > 0)) as Partial<Record<T.ReservoirKey, number>>;
      const req = again
        ? { mode: 'what_if', what_if: { ...again.what_if, base_run_id: again.base }, duration_hours: again.duration_hours ?? duration }
        : { mode: 'what_if', what_if: { base_run_id: baseId, rainfall_scale_pct: rainPct, reservoir_release_m3s: rel, tide_offset_m: tide }, duration_hours: duration, ...(cell !== 'base' ? { cell_m: cell } : {}) };
      const acc = await data.api.createSimulation(req as T.SimulationRequest);
      const out = acc.state === 'cached' ? await data.api.getSimulation(acc.run_id) : await waitForRun(data.api, acc, (p) => setStatus(`Running: ${p}`));
      await data.refreshRuns();
      setScenarioId(out.run_id);
      setStatus(`Completed: ${out.label ?? out.run_id}`);
    } catch (e) { setStatus(errText(e)); } finally { setBusy(false); }
  };
  const bs = base?.summary; const ss = scen?.summary;
  const rows: [string, (s?: T.SimulationSummary) => number | null | undefined, (v: number | null | undefined) => string][] = [
    ['Flooded area', (s) => s?.flooded_area_km2, (v) => `${fmtN(v, 0)} km²`], ['Max depth', (s) => s?.max_depth_m, (v) => `${fmtN(v, 2)} m`],
    ['Wards affected', (s) => s?.wards_affected, (v) => fmtN(v, 0)], ['Buildings', (s) => s?.buildings_affected, (v) => fmtN(v, 0)],
    ['People exposed', (s) => s?.population_exposed, (v) => lakh(v)], ['Roads blocked', (s) => s?.roads_blocked_km, (v) => `${fmtN(v, 0)} km`],
  ];
  const mods = scen?.request?.what_if;
  // B80: frames cleared by live retention: say so, show the summaries only, and offer a re-run on today's forecast
  const stale = [framesGoneText(base, 'Baseline'), framesGoneText(scen, 'What-if')].filter(Boolean);
  const today = data.catalogue?.default_baseline_run_id ?? cat.live[0]?.run_id ?? null;
  const gone = (r: T.SimulationRun | null) => (r && !framesOk(r) ? (r.frames_removed_reason === 'live_retention' ? 'frames cleared' : 'no frames') : '—');
  const newly = bd && sd ? (() => { let n = 0; for (let r = 0; r < sd.rows; r += 1) for (let c = 0; c < sd.cols; c += 1) { const v = sd.values[r][c]; if (v == null || v < 0.1) continue; const g = sd.grid; const x = g.origin_x_m + (c + 0.5) * g.cell_size_m; const y = g.origin_y_m - (r + 0.5) * g.cell_size_m; const b = depthAtUtm(bd, x, y); if (b == null || b < 0.1) n += 1; } return (n * sd.grid.cell_size_m ** 2) / 1e6; })() : null;
  const extent = (d: T.DepthFrame | null, key: string, colour?: (v: number | null, r: number, c: number) => [number, number, number, number] | null) => (
    <FlatMap label={`${key} flood extent`} minHeight={380} controls={false} deps={[d, colour ? bd : null]} draw={(ctx, p) => { if (d) drawRaster(ctx, p, d, colour, colour ? { d, key } : d); }} />
  );
  const diffColour = (v: number | null, r: number, c: number): [number, number, number, number] | null => {
    if (!sd || !bd || v == null || v < 0.1) return null;
    const g = sd.grid; const b = depthAtUtm(bd, g.origin_x_m + (c + 0.5) * g.cell_size_m, g.origin_y_m - (r + 0.5) * g.cell_size_m);
    return b == null || b < 0.1 ? [255, 59, 92, 235] : [90, 120, 150, 120];
  };
  return (
    <div className="tg-layout tg-layout--three">
      <div className="tg-col">
        <Panel title="Scenario Builder" icon="branch">
          <label className="tg-field"><span>Baseline run</span><select aria-label="Baseline run" value={baseId} onChange={(e) => setBaseId(e.target.value)}><RunOptions data={data} value={baseId} exclude={['scenarios']} /></select></label>
          <label className="tg-field"><span>Rainfall change <b>{rainPct - 100 >= 0 ? '+' : ''}{rainPct - 100}%</b></span><input type="range" min={50} max={200} step={5} value={rainPct} aria-label="Rainfall percent of baseline" onChange={(e) => setRainPct(Number(e.target.value))} />
            <small className="tg-range-ticks"><span>−50%</span><span>+0%</span><span>+50%</span><span>+100%</span></small></label>
          <details className="tg-details"><summary>Reservoir release (extra, m³/s) · assumed scenario input</summary>
            {(Object.keys(release) as T.ReservoirKey[]).map((k) => <label key={k} className="tg-inline-field"><small>{k.charAt(0) + k.slice(1).toLowerCase()}</small><input className="tg-num" type="number" min={0} max={3000} step={50} value={release[k]} aria-label={`${k} release m3/s`} onChange={(e) => setRelease({ ...release, [k]: Math.max(0, Math.min(3000, Number(e.target.value))) })} /></label>)}</details>
          <label className="tg-field"><span>Tide level offset</span><select aria-label="Tide offset metres" value={tide} onChange={(e) => setTide(Number(e.target.value))}>{[-0.5, 0, 0.3, 0.5, 1].map((t) => <option key={t} value={t}>{t >= 0 ? '+' : ''}{t.toFixed(1)} m{t === 0 ? ' (normal)' : ''}</option>)}</select></label>
          <div className="tg-field-row">
            <label className="tg-field"><span>Duration</span><select aria-label="What-if duration" value={duration} onChange={(e) => setDuration(Number(e.target.value))}>{[24, 48, 72].map((h) => <option key={h} value={h}>{h} hours</option>)}</select></label>
            <label className="tg-field"><span>Grid size</span><select aria-label="What-if grid size" value={cell} onChange={(e) => setCell(e.target.value === 'base' ? 'base' : Number(e.target.value))}><option value="base">As baseline</option>{[30, 60, 120].map((m) => <option key={m} value={m}>{m} m</option>)}</select></label>
          </div>
          <button type="button" className="tg-btn tg-btn--primary tg-btn--wide" onClick={() => run()} disabled={busy || !data.api}><Icon name="play" />Run What-if</button>
          {status && <p className="tg-status" role="status">{status}</p>}
        </Panel>
        <Panel title="Saved Scenarios" icon="layers">
          <div className="tg-runpick">{saved.map((r) => <label key={r.run_id} className={r.run_id === scenarioId ? 'is-active' : ''}><input type="radio" name="whatif-saved" checked={r.run_id === scenarioId} onChange={() => setScenarioId(r.run_id)} />
            <span><b>{r.request?.what_if?.rainfall_scale_pct != null ? `${r.request.what_if.rainfall_scale_pct - 100 >= 0 ? '+' : ''}${r.request.what_if.rainfall_scale_pct - 100}% rain` : 'What-if'}{r.request?.what_if?.tide_offset_m ? ` · tide ${r.request.what_if.tide_offset_m} m` : ''}</b>{runTitle(r)}<small>{r.created_at?.slice(0, 16).replace('T', ' ')} UTC</small></span></label>)}
            {!saved.length && scen && <p className="tg-source">No scenario in the last 24 h; showing your latest earlier what-if ({scen.created_at?.slice(0, 10)}).</p>}
            {!saved.length && !scen && <div className="tg-cta"><strong>Run a scenario</strong><span className="tg-muted">Set the rainfall change and press Run What-if to compare it with the baseline.</span></div>}</div>
        </Panel>
      </div>
      <div className="tg-col tg-col--map">
        <Panel title="Scenario Comparison – Flood Extent (Chennai CMA)" icon="waves" className="tg-panel--map">
          {(stale.length > 0) && <div className="tg-note tg-note--stale" role="note">
            <p><Icon name="alert" /> {stale.join('; ')}; summary comparison below.</p>
            {scen && today && today !== scen.request?.what_if?.base_run_id && <button type="button" className="tg-btn" disabled={busy || !data.api} onClick={() => run({ base: today, what_if: { ...scen.request!.what_if! }, duration_hours: scen.request?.duration_hours })}><Icon name="play" />Run this scenario on today's forecast</button>}
          </div>}
          <div className="tg-tri">
            <figure><figcaption>Baseline<small>{base ? runTitle(base) : '—'}</small></figcaption>{extent(bd, 'Baseline')}<strong title="Cells ≥ 0.10 m in the peak frame shown (the run summary is in Impact Comparison)">{bd ? `${fmtN(frameArea(bd), 1)} km²` : gone(base)}</strong></figure>
            <figure><figcaption>What-if{mods?.rainfall_scale_pct != null ? `: ${mods.rainfall_scale_pct - 100 >= 0 ? '+' : ''}${mods.rainfall_scale_pct - 100}% rainfall` : ''}<small>{scen ? runTitle(scen) : 'run or pick a scenario'}</small></figcaption>{extent(sd, 'What-if')}<strong title="Cells ≥ 0.10 m in the peak frame shown (the run summary is in Impact Comparison)">{scen && sd ? `${fmtN(frameArea(sd), 1)} km²` : scen ? gone(scen) : '—'}</strong></figure>
            <figure><figcaption>Difference<small>newly flooded in red</small></figcaption>{extent(sd, 'Difference', diffColour)}<strong className={newly != null ? 'is-bad' : 'tg-muted'}>{newly != null ? `+${fmtN(newly, 1)} km²` : stale.length ? 'needs both runs’ frames' : '—'}</strong></figure>
          </div>
          <p className="tg-source">Peak frame of each run, cells ≥ 0.10 m{(sd?.display_stride ?? bd?.display_stride ?? 1) > 1 ? ` (30 m runs read as a 1-in-${sd?.display_stride ?? bd?.display_stride} cell sample; areas are estimates)` : ''} · SIMULATED · the what-if keeps the baseline's terrain and inputs except the listed modifiers.</p>
        </Panel>
      </div>
      <div className="tg-col">
        <Panel title="Impact Comparison" icon="gauge" sub={mods?.rainfall_scale_pct != null ? `(Baseline vs ${mods.rainfall_scale_pct - 100 >= 0 ? '+' : ''}${mods.rainfall_scale_pct - 100}% Rain)` : undefined}>
          <table className="tg-table"><thead><tr><th>Metric</th><th>Baseline</th><th>What-if</th><th>Δ</th></tr></thead>
            <tbody>{rows.map(([label, get, f]) => { const a = get(bs); const b = get(ss); return <tr key={label}><th>{label}</th><td>{f(a)}</td><td>{scen ? f(b) : '—'}</td><td className={a != null && b != null && b > a ? 'is-up' : ''}>{scen ? pct(a, b) : '—'}</td></tr>; })}</tbody></table>
        </Panel>
        <Panel title="Insight" icon="alert" className="tg-panel--insight">
          {scen && bs && ss ? <p>{mods?.rainfall_scale_pct != null ? `${mods.rainfall_scale_pct - 100 >= 0 ? '+' : ''}${mods.rainfall_scale_pct - 100}% rainfall` : 'This scenario'} changes the flooded area by <b>{fmtN((ss.flooded_area_km2 ?? 0) - (bs.flooded_area_km2 ?? 0), 0)} km² ({pct(bs.flooded_area_km2, ss.flooded_area_km2)})</b>{ss.population_exposed != null && bs.population_exposed != null ? <> and people exposed by <b>{lakh(ss.population_exposed - bs.population_exposed)}</b></> : null}.{cmp?.ward_changes?.length ? ` ${cmp.ward_changes.filter((w) => w.risk_level_before !== w.risk_level_after).length} wards change risk level.` : ''}</p>
            : <p className="tg-muted">Run or pick a what-if scenario to compare.</p>}
          <p className="tg-source">Derived from the two runs' summaries (SIMULATED), not a forecast.</p>
        </Panel>
      </div>
    </div>
  );
}

/* ───────── 8 · Reservoirs & rivers ───────── */

const RES_POS: { key: string; name: string; lon: number; lat: number; match: RegExp }[] = [
  { key: 'POONDI', name: 'Poondi', lon: 79.86, lat: 13.19, match: /poondi/i },
  { key: 'CHOLAVARAM', name: 'Cholavaram', lon: 80.155, lat: 13.23, match: /cholavaram/i },
  { key: 'PUZHAL', name: 'Puzhal (Red Hills)', lon: 80.165, lat: 13.165, match: /puzhal|red ?hills/i },
  { key: 'CHEMBARAMBAKKAM', name: 'Chembarambakkam', lon: 80.053, lat: 13.007, match: /chembarambakkam/i },
  { key: 'KANNANKOTTAI', name: 'Kannankottai-Thervoy Kandigai', lon: 79.99, lat: 13.37, match: /kandigai|kannankottai|thervoy/i },
];
let historySnapshot: ReservoirSnapshot | null = null;

export function ReservoirTab({ data }: TabProps) {
  const [set, setSet] = useState<T.ReservoirSet | null>(null);
  const [setMsg, setSetMsg] = useState<string | null>(null);
  const [rivers, setRivers] = useState<T.StaticFeatureCollection | null>(null);
  const [boundary, setBoundary] = useState<T.StaticFeatureCollection | null>(null);
  const [hist, setHist] = useState<ReservoirSnapshot | null>(historySnapshot);
  const [histMsg, setHistMsg] = useState<string | null>(null);
  const [sel, setSel] = useState('CHEMBARAMBAKKAM');
  useEffect(() => { data.api?.reservoirs().then((x) => { setSet(x); setSetMsg(null); }).catch((e) => setSetMsg(errText(e))); }, [data.api]);
  useEffect(() => { data.api?.staticLayer('rivers').then(setRivers).catch(() => setRivers(null)); loadBoundary().then((b) => setBoundary(b ?? null)); }, [data.api]);
  // the published history is a cached daily read: load it once when the tab opens (no polling); the button refreshes
  useEffect(() => { if (!historySnapshot && data.apiKind === 'api') fetchHist(); }, [data.apiKind]);
  const fetchHist = () => { setHistMsg('Fetching the public CFM-DSS dashboard…'); fetchReservoirHistory('daily').then((x) => { historySnapshot = x; setHist(x); setHistMsg(null); }).catch((e) => setHistMsg(`Unavailable: ${errText(e)}`)); };
  const rowFor = (k: string) => set?.reservoirs.find((r) => r.name.toUpperCase().includes(k.slice(0, 6))) ?? null;
  const alert = (set?.reservoirs ?? []).filter((r) => (r.storage_pct ?? 0) >= 90).sort((a, b) => (b.storage_pct ?? 0) - (a.storage_pct ?? 0))[0] ?? null;
  const cur = RES_POS.find((r) => r.key === sel)!;
  const series = hist?.series.find((s) => cur.match.test(s.reservoirName)) ?? null;
  const days = Array.from(new Set(TRACKB_REPLAY.map((r) => r[1]))).sort();
  const lookup = new Map(TRACKB_REPLAY.map((r) => [`${r[0]}|${r[1]}`, r]));
  const RES_NAME: Record<string, string> = { CHEMBARAMBAKKAM: 'Chembarambakkam', REDHILLS: 'Puzhal (Red Hills)', POONDI: 'Poondi', CHOLAVARAM: 'Cholavaram' };
  const bbox: BBox = [79.8, 12.82, 80.37, 13.42];
  return (
    <div className="tg-layout tg-layout--wards">
      <div className="tg-col tg-col--map">
        <Panel title="Reservoirs, Rivers & Canals – Chennai CMA" icon="dam" className="tg-panel--map">
          <FlatMap label="Schematic map of the reservoirs, rivers and canals of the Chennai Metropolitan Area" bbox={bbox} minHeight={520} deps={[rivers, boundary, set, sel]}
            pills={RES_POS.map((r) => { const row = rowFor(r.key); return { lon: r.lon, lat: r.lat + 0.022, text: `${r.name}${row?.storage_pct != null ? ` · ${Math.round(row.storage_pct)}%` : ''}`, tone: (row?.storage_pct ?? 0) >= 90 ? 'red' as const : r.key === sel ? 'amber' as const : 'cyan' as const }; })}
            onPick={(lon, lat) => { const r = RES_POS.reduce((b, x) => ((x.lon - lon) ** 2 + (x.lat - lat) ** 2 < (b.lon - lon) ** 2 + (b.lat - lat) ** 2 ? x : b)); setSel(r.key); }}
            draw={(ctx, p) => {
              for (const f of boundary?.features ?? []) fillGeom(ctx, p, f.geometry, 'rgba(34,211,255,.05)', 'rgba(34,211,255,.55)', 1.4);
              for (const f of rivers?.features ?? []) { const canal = f.properties.waterway === 'canal'; strokeGeom(ctx, p, f.geometry, canal ? '#9b7bff' : '#2fa8ff', canal ? 2 : 2.6, canal ? [6, 4] : undefined); }
              for (const r of RES_POS) { const row = rowFor(r.key); dot(ctx, p, r.lon, r.lat, r.key === sel ? 11 : 9, (row?.storage_pct ?? 0) >= 90 ? '#ff3b5c' : '#22d3ff', '#ffffff'); }
            }}
            overlay={<FlatLegend className="tg-flatlegend--br" title="Legend" items={[{ label: 'Reservoir', color: '#22d3ff', kind: 'dot' }, { label: 'River', color: '#2fa8ff', kind: 'line' }, { label: 'Canal', color: '#9b7bff', kind: 'line' }, { label: 'Chennai CMA', color: '#22d3ff', kind: 'box' }]} />} />
          {alert && <p className="tg-alertstrip" role="note"><Icon name="alert" /> {alert.name.charAt(0) + alert.name.slice(1).toLowerCase()} at {Math.round(alert.storage_pct ?? 0)}% of assumed capacity – monitor release. <small>(derived from the published storage)</small></p>}
          <p className="tg-source"><b className="tg-assume">ASSUMPTION</b> Reservoir-coupling: live forecast runs derive reservoir outlet inflows from the published storage (A28 method); they are model assumptions, not observed releases. Rivers: {rivers?.attribution ?? '© OpenStreetMap contributors (ODbL)'}.</p>
        </Panel>
      </div>
      <div className="tg-col">
        <Panel title="Reservoir Status (CFM-DSS)" icon="dam" sub={set ? `· ${set.source_mode}` : undefined}>
          {set ? <div className="tg-rescards">{RES_POS.map((r) => { const row = rowFor(r.key); if (!row) return (
            <button type="button" key={r.key} className={r.key === sel ? 'is-active' : ''} onClick={() => setSel(r.key)} title="Not in the CFM-DSS snapshot served by /v3/reservoirs">
              <span className="tg-rescards__name"><Icon name="dam" />{r.name}</span><small>Level — · Storage — (not in the published snapshot)</small><b className="tg-respct">—</b>
            </button>); const p = row.storage_pct; return (
            <button type="button" key={r.key} className={r.key === sel ? 'is-active' : ''} onClick={() => setSel(r.key)}>
              <span className="tg-rescards__name"><Icon name="dam" />{r.name}</span>
              <small>Level {fmtN(row.water_level_m, 2)} / {row.frl_m != null ? fmtN(row.frl_m, 2) : <NA why={row.frl_note ?? 'full reservoir level not published'} />} m · Storage {fmtN(row.storage_mcm, 1)} / {fmtN(row.capacity_mcm, 1)} MCM</small>
              <b className={`tg-respct${(p ?? 0) >= 90 ? ' is-bad' : (p ?? 0) >= 70 ? ' is-warn' : ''}`}>{p != null ? `${Math.round(p)}%` : '—'}</b>
            </button>); })}</div>
            : <p className="tg-muted" title={setMsg ?? undefined}><span className="tg-na">—</span> {setMsg ?? 'Loading the reservoir snapshot…'}</p>}
          <p className="tg-source">PUBLISHED_SNAPSHOT · freshness unknown · source date {set?.reservoirs[0]?.source_date ?? '—'} · capacity {set?.reservoirs[0]?.capacity_basis ?? 'assumption'} · <a href={CFM_DASHBOARD_URL} target="_blank" rel="noreferrer">CFM-DSS dashboard</a></p>
        </Panel>
        <Panel title={`Reservoir Level / Storage Trend – ${cur.name}`} icon="waves" actions={<button type="button" className="tg-btn tg-btn--small" onClick={fetchHist}>{hist ? 'Refresh' : 'Fetch published snapshot'}</button>}>
          {histMsg && <p className="tg-status" role="status">{histMsg}</p>}
          {series ? <>
            <LineChart title={`${cur.name} published level`} unit="m" height={130} xLabels={series.records.map((r) => r.sourceDate.slice(5))} series={[{ name: 'Level (m)', values: series.records.map((r) => r.waterLevelM), color: '#2fa8ff' }]} />
            <LineChart title={`${cur.name} published storage`} unit="MCM" height={130} xLabels={series.records.map((r) => r.sourceDate.slice(5))} series={[{ name: 'Storage (MCM)', values: series.records.map((r) => r.averageStorageMcm), color: '#9b8cff' }]} />
          </> : <p className="tg-muted">History: TwinGuard reads the public CFM-DSS dashboard only when you ask (no polling).</p>}
          <p className="tg-source">Published daily history, loaded once when the tab opens (no polling) · next 72 h: {rowFor(sel)?.projected_72h != null ? 'projected' : <NA why={rowFor(sel)?.projected_note ?? 'no projection is produced by the reservoir coupling'} />} {rowFor(sel)?.projected_note ? `(${rowFor(sel)!.projected_note})` : ''}</p>
        </Panel>
        <details className="tg-details tg-panel"><summary>Historical Alert Replay (2015)</summary>
          <div className="tg-replay" role="table" aria-label="2015 replay alert level by reservoir and date">
            <div className="tg-replay__row tg-replay__head" role="row"><span role="columnheader">Reservoir</span>{days.map((d) => <span role="columnheader" key={d}>{d.slice(8)}<small>{d.slice(5, 7) === '11' ? 'Nov' : 'Dec'}</small></span>)}</div>
            {Object.keys(RES_NAME).map((res) => <div className="tg-replay__row" role="row" key={res}><span role="rowheader">{RES_NAME[res]}</span>{days.map((d) => { const r = lookup.get(`${res}|${d}`); return <span role="cell" key={d} className={`tg-replay__cell is-${r ? r[2].toLowerCase() : 'none'}`} title={r ? `${r[2]} · storage ${r[3]}% · 3-day rain ${r[4]}` : 'no alert emitted'}>{r ? <><b>{r[2][0]}</b><small>{Math.round(r[3])}%</small></> : <small>—</small>}</span>; })}</div>)}
          </div>
          <p className="tg-source">2015 REPLAY alert sequence from historical daily storage (docs/trackb/replay_2015_alerts.jsonl). REPLAY of past data, not a live feed or flood warning.</p>
        </details>
      </div>
    </div>
  );
}

/* ───────── 9 · Digital twin studio & data ───────── */

type Light = 'day' | 'dusk' | 'night' | 'dawn';
export function TwinTab({ data }: TabProps) {
  const [layers, setLayers] = useState<TwinLayers>({ ...DEFAULT_LAYERS, wards: true });
  const [pick, setPick] = useState<PickInfo | null>(null);
  const [light, setLight] = useState<Light>('dusk');
  const [tour, setTour] = useState<number | null>(null);
  const [tourArea, setTourArea] = useState('all');
  const [sys, setSys] = useState<T.SystemInfo | null>(null);
  const [sysMsg, setSysMsg] = useState<string | null>(null);
  const [status, setStatus] = useState<T.EngineStatus | null>(null);
  const [tier, setTier] = useState<Quality>(() => (typeof window !== 'undefined' ? perfController().tier : 'medium'));
  useEffect(() => (typeof window !== 'undefined' ? perfController().subscribe(setTier) : undefined), []);
  useEffect(() => { data.api?.system().then((s) => { setSys(s); setSysMsg(null); }).catch((e) => setSysMsg(errText(e))); data.api?.status().then(setStatus).catch(() => setStatus(null)); }, [data.api]);
  const applyLight = (l: Light) => { setLight(l); void import('../twin/MapboxTwin').then((m) => m.setTwinLight(l)); };
  // camera tour: the four focus areas in turn, 7 s each
  const stops = tourArea === 'all' ? FOCUS_AREAS : FOCUS_AREAS.filter((a) => a.id === tourArea);
  useEffect(() => { if (tour == null) return; const t = window.setTimeout(() => setTour(tour + 1 >= stops.length ? null : tour + 1), 7000); return () => window.clearTimeout(t); }, [tour, stops.length]);
  const stop = tour != null ? stops[tour] : null;
  const heap = typeof performance !== 'undefined' ? (performance as Performance & { memory?: { usedJSHeapSize: number } }).memory?.usedJSHeapSize : undefined;
  const counts: Partial<Record<keyof TwinLayers, string>> = { buildings: '1.69 M', wards: String(data.wardShapes?.features.length ?? 200), shelters: String(data.shelters?.shelters.length ?? '—'), incidents: data.incidents.length.toLocaleString('en-IN') };
  const facts = sys?.facts;
  const pickDepth = pick ? (() => { const [e, n] = lonLatToUtm(pick.location.lon, pick.location.lat); return { e, n }; })() : null;
  return (
    <div className="tg-layout tg-layout--three">
      <div className="tg-col">
        <Panel title="Twin Layers (Chennai CMA)" icon="layers">
          <div className="tg-toggles">{(['buildings', 'water', 'hqWater', 'roads', 'wards', 'shelters', 'incidents'] as (keyof TwinLayers)[]).map((k) => <label key={k} className="tg-toggle"><span>{k === 'hqWater' ? 'Flow particles & animated water' : LAYER_LABELS[k]}{counts[k] && <small> {counts[k]}</small>}</span><input type="checkbox" role="switch" checked={layers[k]} onChange={(e) => setLayers({ ...layers, [k]: e.target.checked })} /></label>)}</div>
          <p className="tg-source">River / lake water is drawn from the A31/A32 display mask with the flood layer. Satellite 3D basemap: the map's "Satellite 3D" view (CesiumJS).</p>
        </Panel>
        <Panel title="Time & Animation" icon="clock">
          <RunSelect data={data} />
          <Timeline data={data} compact />
          <p className="tg-source">Animation steps through saved frames; nothing is interpolated.</p>
        </Panel>
      </div>
      <div className="tg-col tg-col--map">
        <MapStage data={data} title={`Digital Twin Studio – Chennai${data.run?.grid ? ` · ${data.run.grid.cell_size_m} m grid` : ''}`} height="fill" layers={layers} onLayers={setLayers} onPick={setPick}
          center={stop ? { lon: stop.centre.lon, lat: stop.centre.lat, range: 3500 } : null} flyKey={stop ? `tour-${tour}` : undefined} />
        <div className="tg-studiobar" role="group" aria-label="Studio controls">
          <span>Lighting:</span>{(['day', 'dusk', 'night', 'dawn'] as Light[]).map((l) => <button type="button" key={l} aria-pressed={light === l} onClick={() => applyLight(l)}>{l[0].toUpperCase() + l.slice(1)}</button>)}
          <span>Water style:</span><button type="button" aria-pressed={layers.hqWater} onClick={() => setLayers({ ...layers, hqWater: true })}>Realistic</button><button type="button" aria-pressed={!layers.hqWater} onClick={() => setLayers({ ...layers, hqWater: false })}>Analysis</button>
          <span>Camera tour:</span><select aria-label="Camera tour" value={tourArea} onChange={(e) => setTourArea(e.target.value)}><option value="all">Chennai CMA (key areas)</option>{FOCUS_AREAS.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}</select>
          <button type="button" className="tg-btn tg-btn--small tg-btn--primary" onClick={() => setTour(tour == null ? 0 : null)}>{tour == null ? 'Play Tour ▶' : `Stop (${stop?.label})`}</button>
        </div>
      </div>
      <div className="tg-col">
        <Panel title="Data, Models & System" icon="shield">
          <ul className="tg-fresh tg-fresh--tight">
            {(sys?.sources ?? []).map((s) => <li key={s.source}><span>{s.source}</span><b className={s.state === 'ok' ? 'is-ok' : s.state === 'error' ? 'is-bad' : ''}>{s.state.toUpperCase()}</b><small>{s.last_success_at ? `last ${s.last_success_at.slice(0, 16).replace('T', ' ')} UTC` : ''}{s.data_time ? ` · data ${s.data_time}` : ''}{s.version ? ` · ${s.version}` : ''}</small></li>)}
            {!sys && <li><span>Sources</span><b><NA why={sysMsg ?? 'loading /v3/system'} /></b><small>{sysMsg}</small></li>}
            <li><span>Model confidence</span><b>{facts?.forecast_agreement ? `models ${facts.forecast_agreement}` : '—'}</b><small>{facts?.live_grid_version ? `grid ${facts.live_cell_size_m ?? ''} m ${facts.live_grid_version} · ` : ''}{facts?.validation_status ?? 'not validated against observed depths'}</small></li>
            <li><span>GPU / CPU</span><b>{status?.device?.resolved?.toUpperCase() ?? '—'}</b><small>{status?.device?.name ?? ''}</small></li>
            <li><span>Engine</span><b>{status?.engine_version?.split(' ')[0] ?? '—'}</b></li>
            <li><span>Quality tier</span><b>{tier === 'high' ? 'High' : tier === 'medium' ? 'Medium' : 'Low'}</b><small>{`${LOD[tier].waterTiles} water tiles · buildings from zoom ${LOD[tier].buildingsMinZoom}`}</small></li>
            <li><span>Memory (JS heap)</span><b>{heap != null ? `${Math.round(heap / 1048576)} MB` : '—'}</b></li>
            <li><span>Weather calls</span><b>{sys?.weather_budget?.calls_today != null ? `${sys.weather_budget.calls_today} / ${sys.weather_budget.daily_cap ?? '—'}` : '—'}</b><small>today / daily cap</small></li>
          </ul>
          {sys?.licences?.length ? <details className="tg-details"><summary>Licences ({sys.licences.length})</summary><ul className="tg-fresh tg-fresh--tight">{sys.licences.map((l) => <li key={`${l.source}-${l.licence}`}><span>{l.source}</span><b>{l.licence}</b><small>{l.attribution ?? l.use ?? ''}</small></li>)}</ul></details> : null}
        </Panel>
        <Panel title="Selected Object" icon="search">
          <PickCard pick={pick} />
          {pickDepth && <small className="tg-source">UTM 44N {Math.round(pickDepth.e)} E, {Math.round(pickDepth.n)} N</small>}
        </Panel>
      </div>
    </div>
  );
}

export { CMA_BBOX, depthRgba };
