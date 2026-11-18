/**
 * B72 tabs that have their own dominant view instead of the shared 3D twin: 2 Live Forecast & Weather (rainfall
 * charts), 4 Ward Impact (2D ward choropleth). Every value comes from the C4 v3 API; anything the API does not provide
 * yet shows "—" with a tooltip saying why.
 */
import { useEffect, useMemo, useState } from 'react';
import type * as T from '../api/v3types';
import { LineChart } from './Charts';
import { CMA_BBOX, FlatLegend, FlatMap, GCC_BBOX, drawRaster, fillGeom, inGeom, strokeGeom, type BBox, type Pill } from './flatmap';
import { ForecastSpreadBanner, modelShort } from './ForecastSpread';
import { Icon } from './ProductExperience';
import { istTime } from './runs';
import { Panel, Stat, errText, fmtN, istStamp, lakh, type TabProps } from './tabs';

/** Well-known localities shown as place pills on the 2D maps (positions are geographic facts, not data). */
export const PLACE_PILLS: Pill[] = [
  { name: 'Royapuram', lon: 80.2936, lat: 13.1137 }, { name: 'Anna Nagar', lon: 80.2101, lat: 13.085 }, { name: 'T. Nagar', lon: 80.2341, lat: 13.0418 },
  { name: 'Porur', lon: 80.1565, lat: 13.0382 }, { name: 'Guindy', lon: 80.2206, lat: 13.0067 }, { name: 'Adyar', lon: 80.2565, lat: 13.0012 },
  { name: 'Velachery', lon: 80.2209, lat: 12.9815 }, { name: 'Tambaram', lon: 80.127, lat: 12.9249 },
].map((p) => ({ lon: p.lon, lat: p.lat, text: p.name }));

const NA = ({ why }: { why: string }) => <span className="tg-na" title={why}>—</span>;
export const RISK_COLOR: Record<T.RiskLevel, string> = { severe: '#ff3b5c', high: '#ff9f43', moderate: '#ffd84d', low: '#3ddc84' };

/* ───────── 2 · Live forecast & weather ───────── */

/** Hourly bars plus a cumulative line (SVG, no chart library). */
function RainChart({ hourly, start, height = 230 }: { hourly: (number | null)[]; start: string; height?: number }) {
  const W = 760; const H = height; const L = 44; const R = 48; const B = 26; const Tp = 10;
  const vals = hourly.map((v) => v ?? 0);
  const cum: number[] = []; vals.reduce((a, v, i) => (cum[i] = a + v), 0);
  const maxBar = Math.max(1, ...vals) * 1.15; const maxCum = Math.max(1, cum[cum.length - 1] ?? 1) * 1.1;
  const bw = (W - L - R) / Math.max(1, vals.length);
  const x = (i: number) => L + i * bw;
  const yb = (v: number) => H - B - ((H - B - Tp) * v) / maxBar;
  const yc = (v: number) => H - B - ((H - B - Tp) * v) / maxCum;
  const t0 = new Date(start).getTime();
  return (
    <svg className="tg-rainchart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Hourly rainfall and cumulative rainfall, next 72 hours">
      {[0, 0.25, 0.5, 0.75, 1].map((f) => <g key={f}><line x1={L} x2={W - R} y1={yb(maxBar * f)} y2={yb(maxBar * f)} className="tg-rainchart__grid" /><text x={L - 6} y={yb(maxBar * f) + 4} textAnchor="end">{(maxBar * f).toFixed(maxBar < 5 ? 1 : 0)}</text><text x={W - R + 6} y={yc(maxCum * f) + 4}>{(maxCum * f).toFixed(0)}</text></g>)}
      {vals.map((v, i) => <rect key={i} x={x(i) + 0.5} y={yb(v)} width={Math.max(1, bw - 1)} height={H - B - yb(v)} className="tg-rainchart__bar"><title>{`${istStamp(new Date(t0 + i * 3600_000).toISOString())}: ${v.toFixed(1)} mm/h`}</title></rect>)}
      <polyline className="tg-rainchart__cum" points={cum.map((c, i) => `${x(i) + bw / 2},${yc(c)}`).join(' ')} />
      {vals.map((_, i) => (i % 6 === 0 ? <text key={`t${i}`} x={x(i)} y={H - 8}>{i === 0 ? '0h' : `${i}h`}</text> : null))}
      <text x={L} y={Tp + 2} className="tg-rainchart__axis">mm/h</text><text x={W - R + 6} y={Tp + 2} className="tg-rainchart__axis">cum. mm</text>
    </svg>
  );
}

export function ForecastTab({ data }: TabProps) {
  const latest = data.live?.latest ?? null;
  const spread = latest?.forecast_spread ?? null;
  const members = latest?.members ?? [];
  const [run, setRun] = useState<T.SimulationRun | null>(null);
  const [status, setStatus] = useState<T.EngineStatus | null>(null);
  const [preview, setPreview] = useState<T.DepthFrame | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => {
    if (!data.api || !latest) { setRun(null); return; }
    let on = true;
    data.api.getSimulation(latest.run_id).then((r) => on && setRun(r)).catch(() => on && setRun(null));
    return () => { on = false; };
  }, [data.api, latest?.run_id]);
  useEffect(() => { data.api?.status().then(setStatus).catch(() => setStatus(null)); }, [data.api]);
  useEffect(() => {
    if (!data.api || !run) { setPreview(null); return; }
    // flood preview: the frame nearest the run's peak time
    const peak = run.summary?.peak_time_utc;
    const idx = peak ? run.frames.reduce((b, f, i) => (Math.abs(Date.parse(f.valid_time_utc) - Date.parse(peak)) < Math.abs(Date.parse(run.frames[b].valid_time_utc) - Date.parse(peak)) ? i : b), 0) : run.frames.length - 1;
    let on = true;
    data.api.depth(run.run_id, run.frames[idx]?.index ?? null).then((d) => on && setPreview(d)).catch(() => on && setPreview(null));
    return () => { on = false; };
  }, [data.api, run]);
  const models = spread ? [...spread.models].sort((a, b) => (b.domain_mean_total_mm ?? -1) - (a.domain_mean_total_mm ?? -1)) : [];
  const driving = spread?.models.find((m) => m.used_by_run) ?? spread?.models.find((m) => m.model === spread.driving_model) ?? null;
  const okTotals = models.filter((m) => m.status === 'ok' && m.domain_mean_total_mm != null);
  const wettestDiffers = okTotals.length > 1 && (okTotals[0].domain_mean_total_mm as number) - (okTotals[okTotals.length - 1].domain_mean_total_mm as number) >= 0.5;
  const stats = run?.provenance.stats ?? null;
  const cycleMin = stats?.wall_s != null ? stats.wall_s / 60 : latest?.completed_at ? (Date.parse(latest.completed_at) - Date.parse(latest.issued_at)) / 60000 : null;
  const grid = run?.grid;
  const refresh = async () => setMsg(await data.refreshLive());
  const hourly = driving?.hourly_mm ?? null;
  return (
    <div className="tg-layout tg-layout--fc">
      <div className="tg-col tg-fc-main">
        <ForecastSpreadBanner data={{ ...data, run: run ?? data.run, runId: latest?.run_id ?? data.runId }} />
        <Panel title="72-hour Rainfall Forecast (Chennai CMA)" icon="cloud" actions={spread && <span className={`tg-chip tg-chip--${spread.agreement === 'disagree' ? 'red' : 'green'}`}>{spread.agreement === 'disagree' ? 'FORECAST MODELS DISAGREE' : 'MODELS AGREE'}</span>}>
          {spread ? <div className="tg-modelcards">{models.map((m, i) => (
            <div key={m.model} className={`tg-modelcard${m.used_by_run ? ' is-driving' : ''}`}>
              <span className="tg-modelcard__name"><Icon name="cloud" />{modelShort(m)}{wettestDiffers && i === 0 && m.status === 'ok' ? <small> (wettest)</small> : null}</span>
              <strong>{m.status === 'ok' && m.domain_mean_total_mm != null ? <>{m.domain_mean_total_mm < 10 ? m.domain_mean_total_mm.toFixed(1) : Math.round(m.domain_mean_total_mm)}<small> mm</small></> : <NA why={m.reason ?? 'model unavailable this cycle'} />}</strong>
              <small>(72 hours){m.used_by_run ? ' · drives the 30 m run' : ''}</small>
              <dl><div><dt>Peak (1 h)</dt><dd>{m.domain_max_hourly_mm != null ? `${m.domain_max_hourly_mm.toFixed(1)} mm` : <NA why="not reported for this model" />}</dd></div>
                <div><dt>Next 24 h</dt><dd>{m.next24_mm != null ? `${m.next24_mm.toFixed(1)} mm` : <NA why="next-24 h total arrives with the first live cycle after B74" />}</dd></div></dl>
            </div>))}</div>
            : <p className="tg-muted">{data.apiKind === 'api' ? 'No live forecast cycle yet.' : 'Live forecasts need the C4 v3 API.'}</p>}
          <p className="tg-source">Domain-mean totals over the CMA · MODEL_FORECAST · {spread?.disclaimer ?? 'Model forecast — not an official warning'}</p>
        </Panel>
        <Panel title={`Hourly Rainfall & Cumulative${driving ? ` (${modelShort(driving)})` : ''}`} icon="waves" className="tg-fc-chart">
          {hourly && spread ? <RainChart hourly={hourly} start={spread.window_utc[0]} />
            : <div className="tg-empty"><p><NA why="the hourly series per model (B74) arrives with the first live cycle after the API restart" /> The hourly series of the driving model appears with the next live cycle.</p></div>}
          <p className="tg-source">Bars: hourly domain-mean rainfall (mm/h) · line: cumulative (mm) · window {spread ? `${istStamp(spread.window_utc[0])} – ${istStamp(spread.window_utc[1])}` : '—'}</p>
        </Panel>
      </div>
      <div className="tg-col">
        <Panel title="Live Cycle Status" icon="clock">
          <ul className="tg-fresh tg-fresh--tight">
            <li><span>Updated</span><b>{latest ? `${istTime(latest.completed_at ?? latest.issued_at)} IST` : '—'}</b></li>
            <li><span>Next</span><b>{data.live?.next_scheduled_at ? `${istTime(data.live.next_scheduled_at)} IST` : '—'}</b></li>
            <li><span>Cycle time</span><b>{cycleMin != null ? `${cycleMin.toFixed(1)} min` : '—'}</b><small>{latest?.horizon_hours ?? 72} h forecast</small></li>
            <li><span>State</span><b>{data.live?.state ?? '—'}</b></li>
          </ul>
          {data.live?.enabled && <button type="button" className="tg-btn tg-btn--small" onClick={refresh} disabled={data.live.state === 'running'}>Refresh (≤ 1 per 10 min)</button>}
          {msg && <p className="tg-status" role="status">{msg}</p>}
        </Panel>
        <Panel title="Ensemble Runs" icon="layers">
          <ul className="tg-mini tg-mini--plain">
            {latest && <li><span>{driving ? modelShort(driving) : 'ECMWF'} ({grid?.cell_size_m ?? 30} m)</span><b className="tg-chip tg-chip--cyan">Headline</b></li>}
            {members.map((m) => <li key={m.role}><span>{m.role === 'driest' ? 'Driest' : 'Median'}: {modelShort(m)} ({m.cell_size_m} m)</span><b title={m.skipped_reason ?? undefined}>{m.state === 'completed' ? `${fmtN(m.summary?.flooded_area_km2, 1)} km²` : m.state}</b></li>)}
            {!latest && <li className="tg-muted">No live cycle yet.</li>}
          </ul>
        </Panel>
        <Panel title="Flood Preview (72 h)" icon="waves">
          <FlatMap label="Flood preview of the live run at its peak" minHeight={150} controls={false} deps={[preview]} pills={[]}
            draw={(ctx, p) => { if (preview) drawRaster(ctx, p, preview, undefined, preview); }} />
          <p className="tg-source">{run ? `Peak frame of ${run.run_id} · SIMULATED` : '—'}</p>
        </Panel>
        <Panel title="Point Weather (Chennai)" icon="cloud">
          <ul className="tg-fresh tg-fresh--tight">
            <li><span>Temperature</span><b>{data.weather?.current?.temperature_c ?? '—'} °C</b></li>
            <li><span>Humidity</span><b>{data.weather?.current?.relative_humidity_pct ?? '—'} %</b></li>
            <li><span>Wind</span><b>{data.weather?.current?.wind_speed_kmh != null ? `${Math.round(data.weather.current.wind_speed_kmh)} km/h` : '—'}</b></li>
          </ul>
          <p className="tg-source">{data.weather?.attribution ?? 'Weather data by Open-Meteo.com (CC BY 4.0)'} · MODEL_FORECAST</p>
        </Panel>
      </div>
      <div className="tg-span-all tg-sysstrip" role="group" aria-label="Live cycle facts">
        <span><Icon name="clock" />Cycle: {cycleMin != null ? `${cycleMin.toFixed(1)} min` : '—'}</span>
        <span><Icon name="layers" />Grid: {grid ? `${grid.cell_size_m} m${grid.grid_version ? ` (${grid.grid_version})` : ''}` : '—'}</span>
        <span><Icon name="cube" />Active cells: {stats?.active_cells != null ? `${(stats.active_cells / 1e6).toFixed(2)} M` : <NA why="run statistics (B74) arrive with the first live cycle after the API restart" />}</span>
        <span><Icon name="gauge" />GPU: {status?.device?.name ? status.device.name.replace(/NVIDIA GeForce |Laptop GPU/g, '').trim() : status?.device?.resolved?.toUpperCase() ?? '—'}</span>
      </div>
    </div>
  );
}

/* ───────── 4 · Ward impact (2D choropleth dominant) ───────── */

function bboxOf(g: { type: string; coordinates: unknown }): BBox {
  let a = Infinity; let b = Infinity; let c = -Infinity; let d = -Infinity;
  const walk = (x: unknown) => { if (Array.isArray(x) && typeof x[0] === 'number') { a = Math.min(a, x[0] as number); c = Math.max(c, x[0] as number); b = Math.min(b, x[1] as number); d = Math.max(d, x[1] as number); } else if (Array.isArray(x)) x.forEach(walk); };
  walk(g.coordinates);
  const px = (c - a) * 0.15; const py = (d - b) * 0.15;
  return [a - px, b - py, c + px, d + py];
}

export function WardsTab({ data }: TabProps) {
  const [zone, setZone] = useState('all');
  const [sel, setSel] = useState<number | null>(null);
  const [series, setSeries] = useState<T.WardSeries | null>(null);
  const [seriesMsg, setSeriesMsg] = useState<string | null>(null);
  const byId = useMemo(() => new Map(data.wards.map((w) => [w.ward_id, w])), [data.wards]);
  const zones = useMemo(() => [...new Set(data.wards.map((w) => w.zone).filter(Boolean) as string[])].sort((a, b) => parseInt(roman(a), 10) - parseInt(roman(b), 10)), [data.wards]);
  const ranked = useMemo(() => [...data.wards].filter((w) => zone === 'all' || w.zone === zone).sort((a, b) => (b.max_depth_m ?? -1) - (a.max_depth_m ?? -1)), [data.wards, zone]);
  const cur = (sel != null ? byId.get(sel) : null) ?? ranked[0] ?? null;
  const shape = cur ? data.wardShapes?.features.find((f) => f.properties.ward_id === cur.ward_id) ?? null : null;
  const counts = { severe: 0, high: 0, moderate: 0, low: 0 } as Record<T.RiskLevel, number>;
  for (const w of data.wards) counts[w.risk_level] += 1;
  useEffect(() => {
    if (!data.api || !data.run || !cur) { setSeries(null); return; }
    let on = true;
    setSeries(null); setSeriesMsg('Loading depth series…');
    data.api.wardSeries(data.runId, cur.ward_id).then((s) => { if (on) { setSeries(s); setSeriesMsg(null); } }).catch((e) => on && setSeriesMsg(errText(e)));
    return () => { on = false; };
  }, [data.api, data.run, data.runId, cur?.ward_id]);
  const s = data.run?.summary;
  return (
    <div className="tg-layout tg-layout--wards">
      <div className="tg-col tg-col--map">
        <Panel title="Chennai – Ward Risk (200 Wards)" icon="building" className="tg-panel--map">
          <FlatMap label="Ward risk choropleth of the 200 Greater Chennai wards" bbox={GCC_BBOX} minHeight={560} deps={[data.wardShapes, byId, cur?.ward_id]} pills={PLACE_PILLS}
            onPick={(lon, lat) => { const f = data.wardShapes?.features.find((x) => inGeom(lon, lat, x.geometry)); if (f) setSel(Number(f.properties.ward_id)); }}
            draw={(ctx, p) => {
              for (const f of data.wardShapes?.features ?? []) { const w = byId.get(Number(f.properties.ward_id)); fillGeom(ctx, p, f.geometry, w ? `${RISK_COLOR[w.risk_level]}c8` : 'rgba(80,100,120,.35)', 'rgba(10,20,30,.85)', 0.8); }
              const hit = data.wardShapes?.features.find((f) => f.properties.ward_id === cur?.ward_id);
              if (hit) strokeGeom(ctx, p, hit.geometry, '#ffffff', 2.5);
            }}
            overlay={<FlatLegend className="tg-flatlegend--br" title="Ward Risk" items={(['severe', 'high', 'moderate', 'low'] as T.RiskLevel[]).map((r) => ({ label: <>{r[0].toUpperCase() + r.slice(1)} <b>({counts[r]})</b></>, color: RISK_COLOR[r] }))} />} />
          <p className="tg-source">{data.wardShapes?.attribution ?? 'Greater Chennai Corporation ward boundaries'} · risk per ward from the simulation (SIMULATED) · click a ward</p>
        </Panel>
      </div>
      <div className="tg-col">
        <Panel title="Ward Ranking (Top Affected)" icon="gauge" actions={<select aria-label="Zone filter" value={zone} onChange={(e) => setZone(e.target.value)}><option value="all">All {zones.length} Zones</option>{zones.map((z) => <option key={z} value={z}>{z}</option>)}</select>}>
          <div className="tg-table-wrap tg-table-wrap--scroll"><table className="tg-table tg-table--rank"><thead><tr><th>#</th><th>Ward</th><th>Zone</th><th>Risk</th><th>Max D (m)</th><th>People</th><th>Buildings</th><th>Roads (km)</th></tr></thead>
            <tbody>{ranked.slice(0, 25).map((w, i) => <tr key={w.ward_id} className={cur?.ward_id === w.ward_id ? 'is-active' : ''} onClick={() => setSel(w.ward_id)}><td>{i + 1}</td><th>{w.ward_name}</th><td>{w.zone?.split(' ').slice(1).join(' ') || '—'}</td><td><span className={`tg-riskpill is-${w.risk_level}`}>{w.risk_level}</span></td><td>{fmtN(w.max_depth_m, 2)}</td><td>{fmtN(w.population_exposed, 0)}</td><td>{fmtN(w.buildings_affected, 0)}</td><td>{fmtN(w.roads_blocked_km, 1)}</td></tr>)}</tbody></table></div>
        </Panel>
        <Panel title={cur ? `Selected Ward: ${cur.ward_name}${cur.zone ? ` (${cur.zone})` : ''}` : 'Selected Ward'} icon="pin">
          {cur ? <div className="tg-wardsel">
            <div className="tg-wardsel__shape">{shape && <FlatMap label={`${cur.ward_name} boundary`} bbox={bboxOf(shape.geometry)} minHeight={120} controls={false} deps={[shape, cur.risk_level]} draw={(ctx, p) => fillGeom(ctx, p, shape.geometry, `${RISK_COLOR[cur.risk_level]}aa`, '#ffffff', 1.5)} />}</div>
            <ul className="tg-fresh tg-fresh--tight">
              <li><span>Risk</span><b><span className={`tg-riskpill is-${cur.risk_level}`}>{cur.risk_level}</span></b></li>
              <li><span>Max depth</span><b>{fmtN(cur.max_depth_m, 2)} m</b></li>
              <li><span>Mean flooded depth</span><b>{fmtN(cur.mean_flooded_depth_m, 2)} m</b></li>
              <li><span>Flooded area</span><b>{fmtN(cur.flooded_area_km2, 2)} km²</b></li>
            </ul>
            <div className="tg-wardsel__chart">
              {series ? <LineChart title={`${cur.ward_name} depth over time`} unit="m" height={140} xLabels={series.valid_time_utc.map((t) => `${Math.round((Date.parse(t) - Date.parse(series.valid_time_utc[0])) / 360000) / 10}h`)}
                series={[{ name: 'Max depth', values: series.max_depth_m.map((v) => v ?? 0), color: '#ff6b8a' }, { name: 'Mean flooded depth', values: series.mean_flooded_depth_m.map((v) => v ?? 0), color: '#2fa8ff' }]} />
                : <p className="tg-muted" title={seriesMsg ?? undefined}>Depth over time: <NA why={seriesMsg ?? 'needs the C4 v3 API (B74 ward series)'} /> {seriesMsg && <small>{seriesMsg}</small>}</p>}
            </div>
          </div> : <p className="tg-muted">Click a ward on the map or in the ranking.</p>}
        </Panel>
      </div>
      <div className="tg-span-all tg-kpis tg-kpis--strip">
        <Stat icon="pin" label="Flooded Area" value={fmtN(s?.flooded_area_km2, 1)} unit="km²" tone="cyan" />
        <Stat icon="building" label="Buildings Affected" value={fmtN(s?.buildings_affected, 0)} tone="violet" />
        <Stat icon="people" label="People Exposed" value={lakh(s?.population_exposed)} tone="red" />
        <Stat icon="route" label="Roads Blocked" value={fmtN(s?.roads_blocked_km, 1)} unit="km" tone="amber" />
        <Stat icon="layers" label="Wards Affected" value={<>{fmtN(s?.wards_affected, 0)}<small> / {data.wards.length || 200}</small></>} tone="green" />
      </div>
    </div>
  );
}
/** "XIII Adyar" -> "13" for sorting zones. */
function roman(z: string): string {
  const r = z.split(' ')[0]; const v: Record<string, number> = { I: 1, V: 5, X: 10, L: 50 };
  let n = 0; for (let i = 0; i < r.length; i += 1) { const a = v[r[i]] ?? 0; const b = v[r[i + 1]] ?? 0; n += a < b ? -a : a; }
  return String(n || 99);
}
export { CMA_BBOX };
