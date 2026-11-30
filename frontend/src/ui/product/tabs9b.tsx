/**
 * B72 tabs 5 and 6 with their own 2D views (no 3D twin): Road Network & Routing (three-state road map with the safe
 * vs normal route) and Emergency & Shelters (shelters, incidents and access on a 2D map, demand, resources and the
 * B74 evacuation plan). All values come from the C4 v3 API; incidents are generated, resources are SCENARIO_INPUT.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { FOCUS_AREAS } from '../api/fixtures';
import { haversineM } from '../api/geo';
import type * as T from '../api/v3types';
import { EDGE_STYLE } from '../twin/constants';
import { FlatLegend, FlatMap, GCC_BBOX, dot, drawCityRoads, pin, strokeGeom, useCityRoads, type BBox, type Proj } from './flatmap';
import { decodeRoadTile, tilesFor, type RoadTile } from './mvt';
import { V3_BASE } from '../api/client';
import { Icon, useGazetteer } from './ProductExperience';
import { IncidentRow, Panel, RoadDonut, SEV_RANK, Stat, errText, fmtN, fmtTime, incidentTitle, localityFinder, roadShares, sevTone, type TabProps } from './tabs';
import { PLACE_PILLS } from './tabs9';

const SEV_COLOR: Record<T.Severity, string> = { critical: '#ff3b5c', warning: '#ffb020', watch: '#22d3ff', info: '#3ddc84' };
const km = (m?: number | null) => (m == null ? '—' : m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(1)} km`);
/** B82: the routing map opens on the city (road states are citywide); the old corridor box is the zoomed-in default. */
const ROUTE_BBOX: BBox = [80.1, 12.88, 80.33, 13.2];
const mins = (s?: number | null) => (s == null ? '—' : `${Math.round(s / 60)} min`);

/* ───────── 5 · Road network & routing ───────── */

// B82: routes work across the city: cross-city quick picks next to the corridor ones
const QUICK: [string, string][] = [['Adyar', 'Anna Nagar'], ['Ambattur', 'Tambaram'], ['Tiruvottiyur', 'Velachery'], ['Velachery', 'T. Nagar'], ['Guindy', 'Royapuram'], ['Porur', 'Tambaram']];
/** route end points beyond the map pills: approximate locality centres (used only as the route's start or end) */
const ROUTE_PLACES = [...PLACE_PILLS, { text: 'Ambattur', lon: 80.1548, lat: 13.1143 }, { text: 'Tiruvottiyur', lon: 80.3001, lat: 13.16 }];
type Place = { label: string; lon: number; lat: number };
const placeOf = (name: string): Place => { const p = ROUTE_PLACES.find((x) => x.text === name)!; return { label: name, lon: p.lon, lat: p.lat }; };

/* B82: citywide road tiles for the 2D map (decoded once, small LRU), coloured by the run frame's roads.bin states */
const ROAD_TILE_CACHE = new Map<string, Promise<RoadTile | null>>();
function roadTile(z: number, x: number, y: number): Promise<RoadTile | null> {
  const k = `${z}/${x}/${y}`;
  let t = ROAD_TILE_CACHE.get(k);
  if (!t) {
    t = fetch(`${V3_BASE}/static/road-tiles/${k}.pbf`).then(async (r) => (r.status === 200 ? decodeRoadTile(await r.arrayBuffer(), z, x, y) : null)).catch(() => { ROAD_TILE_CACHE.delete(k); return null; });
    ROAD_TILE_CACHE.set(k, t);
    while (ROAD_TILE_CACHE.size > 40) ROAD_TILE_CACHE.delete(ROAD_TILE_CACHE.keys().next().value as string);
  } else { ROAD_TILE_CACHE.delete(k); ROAD_TILE_CACHE.set(k, t); }
  return t;
}
/** tile zoom for a view width (degrees): about 2-3 tiles across, z11 citywide .. z14 street level */
const tileZoom = (w: number) => Math.max(11, Math.min(14, Math.floor(Math.log2(360 / w)) + 1));
function useRoadTiles(view: BBox, on: boolean) {
  const [tiles, setTiles] = useState<RoadTile[]>([]);
  const want = useRef('');
  const have = useRef('');
  useEffect(() => {
    if (!on) { have.current = ''; setTiles([]); return; }
    const z = tileZoom(view[2] - view[0]);
    const list = tilesFor(view, z);
    const key = list.map((t) => t.join('/')).join(',');
    want.current = key;
    // same covering tiles: keep the array (and the cached road paths) - a pan then only re-strokes
    if (key === have.current) return;
    const t = window.setTimeout(() => {
      Promise.all(list.map(([a, b, c]) => roadTile(a, b, c))).then((r) => { if (want.current === key) { have.current = key; setTiles(r.filter((x): x is RoadTile => !!x)); } });
    }, 120);
    return () => window.clearTimeout(t);
  }, [on, view[0], view[1], view[2], view[3]]);
  return tiles;
}
const ROAD_STYLE: [string, number, number[] | undefined][] = [
  [EDGE_STYLE.ASSESSED_PASSABLE.color, 1, undefined], [EDGE_STYLE.ASSESSED_BLOCKED.color, 2.2, undefined], [EDGE_STYLE.UNKNOWN.color, 1.2, [3, 3]], ['#5c6e80', 0.8, undefined],
];
const KX_R = Math.cos((13 * Math.PI) / 180);
/** road paths in projected units (lon * cos 13°, -lat), rebuilt only when the tiles, the states or the class mode change */
let ROAD_PATHS: { tiles: RoadTile[]; states: Uint8Array | null; all: boolean; paths: Path2D[]; minor: Path2D } | null = null;
function roadPaths(tiles: RoadTile[], states: Uint8Array | null, all: boolean) {
  if (ROAD_PATHS && ROAD_PATHS.tiles === tiles && ROAD_PATHS.states === states && ROAD_PATHS.all === all) return ROAD_PATHS;
  const paths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
  const minor = new Path2D();
  for (const t of tiles) {
    const n = t.partEdge.length;
    for (let i = 0; i < n; i += 1) {
      const e = t.partEdge[i];
      const s = states && e >= 0 && e < states.length ? states[e] : 3;
      const major = t.partCls[i] <= 9;
      if (!major && !all && s !== 1) continue;
      const path = s === 0 && !major ? minor : paths[s] ?? paths[3];
      const a = t.partStart[i]; const b = t.partStart[i + 1];
      for (let k = a; k < b; k += 1) { const u = t.coords[2 * k] * KX_R; const v = -t.coords[2 * k + 1]; if (k === a) path.moveTo(u, v); else path.lineTo(u, v); }
    }
  }
  ROAD_PATHS = { tiles, states, all, paths, minor };
  return ROAD_PATHS;
}
/** draw the decoded road tiles: one path per state; at city zoom only major classes, blocked minor roads always.
 *  The FlatMap projection is a uniform scale k plus an offset in (lon * cos 13°, -lat), so panning only re-strokes. */
function drawRoadTiles(ctx: CanvasRenderingContext2D, p: Proj, tiles: RoadTile[], states: Uint8Array | null, w: number) {
  const { paths, minor } = roadPaths(tiles, states, w < 0.07);
  const [x0, y0] = p(0, 0);
  const k = p.k;
  ctx.save();
  ctx.transform(k, 0, 0, k, x0, y0);
  ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  ctx.globalAlpha = 0.45; ctx.strokeStyle = EDGE_STYLE.ASSESSED_PASSABLE.color; ctx.lineWidth = 0.6 / k; ctx.stroke(minor);
  for (const s of [3, 0, 2, 1]) { const [c, lw, dash] = ROAD_STYLE[s]; ctx.globalAlpha = s === 0 ? 0.7 : s === 3 ? 0.5 : 1; ctx.strokeStyle = c; ctx.lineWidth = lw / k; ctx.setLineDash((dash ?? []).map((d) => d / k)); ctx.stroke(paths[s]); }
  ctx.restore();
}

export function RoutingTab({ data }: TabProps) {
  const area = FOCUS_AREAS.find((a) => a.id === data.focusArea)!;
  const city = useCityRoads();
  const gaz = useGazetteer();
  const near = useMemo(() => localityFinder(gaz?.places ?? []), [gaz]);
  const [from, setFrom] = useState<Place>(placeOf('Adyar'));
  const [to, setTo] = useState<Place>(placeOf('Anna Nagar'));
  const [pickFor, setPickFor] = useState<'from' | 'to' | null>(null);
  const [policy, setPolicy] = useState<T.RoutePolicy>('avoid_blocked');
  const [profile, setProfile] = useState<T.RouteProfile>('emergency_vehicle');
  const [threshold, setThreshold] = useState(0.3);
  const [result, setResult] = useState<T.RouteResponse | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [view, setView] = useState<BBox>(ROUTE_BBOX);
  // B82: map colours are citywide (road tiles + roads.bin); the per-edge JSON (/roads) is read only for the
  // blocked-roads list and the in-view shares, for the box in view when zoomed in
  useEffect(() => { const w = view[2] - view[0]; data.setRoadView(w < 0.2 ? view : null); }, [view, data.setRoadView]);
  const tiled = data.apiKind === 'api' && !!data.roadNet;
  const roadTiles = useRoadTiles(view, tiled);
  const states = data.roadStates && data.roadStates.header.run_id === data.runId ? data.roadStates.state : null;
  const find = async (a = from, b = to) => {
    if (!data.api) return;
    setStatus('Searching…');
    try {
      const r = await data.api.route({ run_id: data.runId, frame_index: data.frameIndex, origin: { lon: a.lon, lat: a.lat }, destination: { lon: b.lon, lat: b.lat }, policy, profile, blocked_depth_threshold_m: threshold });
      setResult(r);
      setStatus(r.status === 'found' ? null : r.status.replace(/_/g, ' '));
    } catch (e) { setStatus(errText(e)); }
  };
  // the first quick pick is computed once the run is known, so the map opens with a real route on it
  const [auto, setAuto] = useState(false);
  useEffect(() => { if (!auto && data.api && data.run) { setAuto(true); void find(); } }, [data.api, data.run, auto]);
  const safe = result?.routes[0] ?? null;
  const normal = result?.dry_baseline ?? null;
  const shares = roadShares(data.roads);
  const total = shares.ASSESSED_PASSABLE + shares.ASSESSED_BLOCKED + shares.UNKNOWN;
  const blocked = useMemo(() => (data.roads?.features ?? []).filter((f) => f.properties.state === 'ASSESSED_BLOCKED')
    .map((f) => { const c = f.geometry.coordinates; let m = 0; for (let i = 1; i < c.length; i += 1) m += haversineM(c[i - 1], c[i]); const mid = c[Math.floor(c.length / 2)]; return { f, m, mid }; })
    .sort((a, b) => (b.f.properties.depth_m ?? 0) - (a.f.properties.depth_m ?? 0) || b.m - a.m).slice(0, 5), [data.roads]);
  return (
    <div className="tg-layout tg-layout--three">
      <div className="tg-col">
        <Panel title="Route Planner" icon="route">
          <div className="tg-field"><span>From</span><div className="tg-inline"><span className="tg-place"><Icon name="pin" />{from.label}</span><button type="button" className={`tg-btn tg-btn--small${pickFor === 'from' ? ' is-on' : ''}`} onClick={() => setPickFor(pickFor === 'from' ? null : 'from')}>Pick on map</button></div></div>
          <div className="tg-field"><span>To</span><div className="tg-inline"><span className="tg-place is-to"><Icon name="pin" />{to.label}</span><button type="button" className={`tg-btn tg-btn--small${pickFor === 'to' ? ' is-on' : ''}`} onClick={() => setPickFor(pickFor === 'to' ? null : 'to')}>Pick on map</button></div></div>
          <label className="tg-field"><span>Routing policy</span><select aria-label="Routing policy" value={policy} onChange={(e) => setPolicy(e.target.value as T.RoutePolicy)}>
            <option value="avoid_blocked">Avoid blocked roads</option><option value="avoid_blocked_and_unknown">Avoid blocked and unknown roads</option><option value="shortest_dry">Shortest (ignore flooding)</option></select></label>
          <div className="tg-field-row">
            <label className="tg-field"><span>Vehicle</span><select aria-label="Profile" value={profile} onChange={(e) => setProfile(e.target.value as T.RouteProfile)}><option value="emergency_vehicle">Emergency</option><option value="car">Car</option><option value="walk">Walk</option></select></label>
            <label className="tg-field"><span>Blocked at</span><select aria-label="Blocked depth threshold" value={threshold} onChange={(e) => setThreshold(Number(e.target.value))}>{[0.15, 0.3, 0.5].map((t) => <option key={t} value={t}>≥ {t.toFixed(2)} m</option>)}</select></label>
          </div>
          <button type="button" className="tg-btn tg-btn--primary tg-btn--wide" onClick={() => find()} disabled={!data.api}><Icon name="search" />Find Route</button>
          {status && <p className="tg-status" role="status">{status}</p>}
        </Panel>
        <Panel title="Quick Picks" icon="pin">
          <div className="tg-quick">{QUICK.map(([a, b]) => <button type="button" key={a} onClick={() => { const pa = placeOf(a); const pb = placeOf(b); setFrom(pa); setTo(pb); void find(pa, pb); }}><Icon name="route" />{a} → {b}</button>)}</div>
        </Panel>
      </div>
      <div className="tg-col tg-col--map">
        <Panel title="Road Network (Live Forecast)" icon="route" sub="· three-state roads: passable / blocked / unknown" className="tg-panel--map">
          <FlatMap label="Road network with three-state road status and the computed routes" bbox={ROUTE_BBOX} minHeight={560} onView={setView}
            deps={[city, roadTiles, states, result, from, to]} pills={[{ ...from, text: from.label, tone: 'green' }, { ...to, text: to.label, tone: 'red' }]}
            onPick={(lon, lat) => { if (!pickFor) return; const p = { label: near(lon, lat) || `${lat.toFixed(4)}, ${lon.toFixed(4)}`, lon, lat }; if (pickFor === 'from') setFrom(p); else setTo(p); setPickFor(null); }}
            draw={(ctx, p) => {
              if (tiled) drawRoadTiles(ctx, p, roadTiles, states, view[2] - view[0]);
              else { drawCityRoads(ctx, p, city); for (const f of data.roads?.features ?? []) strokeGeom(ctx, p, f.geometry, EDGE_STYLE[f.properties.state].color, f.properties.state === 'UNKNOWN' ? 1 : 1.6, f.properties.state === 'UNKNOWN' ? [3, 3] : undefined); }
              if (normal?.geometry) strokeGeom(ctx, p, normal.geometry, '#ffb020', 4, [8, 5]);
              if (safe?.geometry) { strokeGeom(ctx, p, safe.geometry, '#3ddc8455', 10); strokeGeom(ctx, p, safe.geometry, '#3ddc84', 4.5); }
              pin(ctx, p, from.lon, from.lat, '#3ddc84'); pin(ctx, p, to.lon, to.lat, '#ff3b5c');
            }}
            overlay={<FlatLegend className="tg-flatlegend--br" title="Road State" items={[...(Object.keys(EDGE_STYLE) as T.EdgeState[]).map((k) => ({ label: k === 'ASSESSED_PASSABLE' ? 'Passable' : k === 'ASSESSED_BLOCKED' ? 'Blocked' : 'Unknown', color: EDGE_STYLE[k].color, kind: 'line' as const })),
              { label: `Safe route${safe?.distance_m != null ? ` (${km(safe.distance_m)})` : ''}`, color: '#3ddc84', kind: 'line' as const }, { label: `Normal route${normal?.distance_m != null ? ` (${km(normal.distance_m)})` : ''}`, color: '#ffb020', kind: 'line' as const }]} />} />
          <p className="tg-source">{pickFor ? `Click the map to set ${pickFor === 'from' ? 'the start' : 'the destination'}.` : tiled ? `Roads: OSM (ODbL), cma_drive_v1. States citywide for this run frame (roads.bin, SIMULATED; ${states ? 'grey = not in the run’s model domain' : 'no road states for this run'}). ${view[2] - view[0] < 0.07 ? 'All road classes.' : 'Major roads; zoom in for all streets (blocked streets always shown).'}` : `Major roads: OSM (ODbL). Three-state colours for ${view[2] - view[0] < 0.2 ? 'the roads in view' : `the default box (${area.label}); zoom in to colour other areas`}.`}</p>
        </Panel>
      </div>
      <div className="tg-col">
        <Panel title="Route Comparison" icon="route">
          {result ? <div className="tg-routecmp">
            <div className="tg-routecmp__card is-safe"><strong><Icon name="shield" /> Safe Route (Recommended)</strong>
              <span>{km(safe?.distance_m)} · {mins(safe?.travel_time_s)}</span>
              <small>Max depth {safe?.max_depth_on_route_m != null ? `${safe.max_depth_on_route_m.toFixed(2)} m` : 'unknown'} · blocked {km(safe?.length_by_state_m?.ASSESSED_BLOCKED ?? 0)} · unknown {km(safe?.length_by_state_m?.UNKNOWN ?? 0)}</small>
              <span className={`tg-pill ${safe?.route_status === 'ASSESSED_PASSABLE' ? 'is-ok' : safe?.route_status === 'CONDITIONAL' ? 'is-warn' : 'is-bad'}`}>{safe?.route_status === 'CONDITIONAL' ? 'Conditional · verify' : safe?.route_status === 'ASSESSED_PASSABLE' ? 'Assessed passable' : 'No route'}</span></div>
            <div className="tg-routecmp__card is-normal"><strong><Icon name="clock" /> Normal Route</strong>
              <span>{km(normal?.distance_m)} · {mins(normal?.travel_time_s)}</span>
              <small>Shortest path ignoring flooding · max depth {normal?.max_depth_on_route_m != null ? `${normal.max_depth_on_route_m.toFixed(2)} m` : 'unknown'} · blocked {km(normal?.length_by_state_m?.ASSESSED_BLOCKED ?? null)}</small></div>
          </div> : <p className="tg-muted">Pick a start and destination (or a quick pick), then Find Route.</p>}
          <p className="tg-source">Conditional routes use unknown roads and need on-ground verification.</p>
        </Panel>
        <Panel title="Blocked Roads (Top)" icon="alert">
          <ul className="tg-mini tg-mini--plain">{blocked.map(({ f, m, mid }) => <li key={f.properties.edge_id}><i style={{ background: '#ff3b5c' }} /><span>{(f.properties.road_class ?? 'road').replace(/_/g, ' ')} · {near(mid[0], mid[1]) || 'unnamed area'}<small> {f.properties.depth_m != null ? `${f.properties.depth_m.toFixed(2)} m deep` : ''}</small></span><b>{km(m)}</b></li>)}
            {!blocked.length && <li className="tg-muted">No blocked roads in view.</li>}</ul>
        </Panel>
        <Panel title="Road Network (in view)" icon="layers">
          <div className="tg-roadmini"><RoadDonut roads={data.roads} size={110} compact />
            <ul className="tg-mini tg-mini--plain">{(Object.keys(EDGE_STYLE) as T.EdgeState[]).map((k) => <li key={k}><i style={{ background: EDGE_STYLE[k].color }} /><span>{k === 'ASSESSED_PASSABLE' ? 'Passable' : k === 'ASSESSED_BLOCKED' ? 'Blocked' : 'Unknown'}</span><b>{total ? `${((shares[k] / total) * 100).toFixed(1)}%` : '—'}</b></li>)}</ul></div>
          <p className="tg-source">{fmtN(total, 0)} km of road assessed in the current box · SIMULATED</p>
        </Panel>
      </div>
    </div>
  );
}

/* ───────── 6 · Emergency & shelters ───────── */

const QUEUE_LIMIT = 150;
export function EmergencyTab({ data }: TabProps) {
  const city = useCityRoads();
  const gaz = useGazetteer();
  const locality = useMemo(() => localityFinder(gaz?.places ?? []), [gaz]);
  const [selected, setSelected] = useState<string | null>(null);
  const [plan, setPlan] = useState<T.EmergencyPlan | null>(null);
  const [resources, setResources] = useState<T.ResourceSet | null>(null);
  const [draft, setDraft] = useState<Record<string, number>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [evac, setEvac] = useState<T.Evacuation | null>(null);
  const [evacMsg, setEvacMsg] = useState<string | null>(null);
  const [showPlan, setShowPlan] = useState(false);
  useEffect(() => { data.api?.getResources().then((r) => { setResources(r); setDraft(Object.fromEntries(r.resources.map((x) => [x.resource_id, x.count]))); }).catch(() => setResources(null)); }, [data.api]);
  useEffect(() => { if (!data.run) return; data.api?.emergencyPlan(data.runId, data.frameIndex).then(setPlan).catch(() => setPlan(null)); }, [data.api, data.runId, data.run, data.frameIndex, resources?.version]);
  useEffect(() => {
    if (!data.run || !data.api) return;
    let on = true;
    data.api.evacuation(data.runId, data.frameIndex).then((e) => { if (on) { setEvac(e); setEvacMsg(null); } }).catch((e) => { if (on) { setEvac(null); setEvacMsg(errText(e)); } });
    return () => { on = false; };
  }, [data.api, data.runId, data.run, data.frameIndex]);
  const queue = useMemo(() => [...data.incidents].sort((a, b) => SEV_RANK[b.severity] - SEV_RANK[a.severity] || (b.metrics?.depth_m ?? 0) - (a.metrics?.depth_m ?? 0)).slice(0, QUEUE_LIMIT), [data.incidents]);
  const inc = data.incidents.find((i) => i.incident_id === selected) ?? queue[0] ?? null;
  const sev = (k: T.Severity) => data.incidents.filter((i) => i.severity === k).length;
  const shelters = data.shelters?.shelters ?? [];
  const reachable = shelters.filter((s) => s.reachable);
  const totals = data.shelters?.totals;
  const used = new Map<string, number>();
  for (const a of plan?.assignments ?? []) used.set(a.resource_id, (used.get(a.resource_id) ?? 0) + a.units);
  const byType = (t: T.ResourceType) => { const rs = (resources?.resources ?? []).filter((r) => r.type === t); return { total: rs.reduce((a, r) => a + r.count, 0), used: rs.reduce((a, r) => a + (used.get(r.resource_id) ?? 0), 0) }; };
  const save = async () => {
    if (!data.api || !resources) return;
    try {
      const next = await data.api.putResources({ ...resources, resources: resources.resources.map((r) => ({ ...r, count: draft[r.resource_id] ?? r.count })) });
      setResources(next); setMsg(`Saved scenario resources (version ${next.version}).`);
    } catch (e) { setMsg(errText(e)); }
  };
  const mapInc = useMemo(() => queue.slice(0, 400), [queue]);
  const nearShelters = inc ? reachable.map((s) => ({ s, d: haversineM([s.location.lon, s.location.lat], [inc.location.lon, inc.location.lat]) })).sort((a, b) => a.d - b.d).slice(0, 3) : [];
  const topEvac = evac?.wards[0] ?? null;
  return (
    <div className="tg-layout tg-layout--three">
      <div className="tg-col">
        <Panel title="Incident Queue (live)" icon="alert">
          <div className="tg-sevcounts"><span className="is-critical"><b>{sev('critical')}</b>Critical</span><span className="is-warning"><b>{sev('warning')}</b>Warning</span><span className="is-watch"><b>{sev('watch')}</b>Watch</span></div>
          <div className="tg-alerts tg-alerts--scroll tg-alerts--short">{queue.map((i) => <IncidentRow key={i.incident_id} i={i} area={locality(i.location.lon, i.location.lat)} active={inc?.incident_id === i.incident_id} onClick={() => setSelected(i.incident_id)} />)}{!data.incidents.length && <p className="tg-muted">No generated incidents for this frame.</p>}</div>
          <p className="tg-source">Generated from the simulation (generated: true). Not real reports.{data.incidents.length > QUEUE_LIMIT ? ` Showing the ${QUEUE_LIMIT} most severe of ${data.incidents.length.toLocaleString('en-IN')}.` : ''}</p>
        </Panel>
        <Panel title="Selected Incident" icon="siren">
          {inc ? <>
            <div className={`tg-incident tg-incident--${sevTone(inc.severity)}`}><strong>{incidentTitle(inc, locality(inc.location.lon, inc.location.lat))}</strong><small>Severity: {inc.severity.toUpperCase()} · {fmtTime(inc.valid_time_utc)}</small></div>
            <ul className="tg-actions">{(plan?.assignments ?? []).filter((a) => a.incident_id === inc.incident_id).map((a) => <li key={a.resource_id}><b>{a.units} × {resources?.resources.find((r) => r.resource_id === a.resource_id)?.type.replace('_', ' ') ?? a.resource_id}</b> from {resources?.resources.find((r) => r.resource_id === a.resource_id)?.base.name}{a.eta_s != null && <> · ETA ≈ {Math.round(a.eta_s / 60)} min</>}</li>)}
              {plan && !plan.assignments.some((a) => a.incident_id === inc.incident_id) && <li className="tg-muted">No resource assigned (watch-level or resources exhausted).</li>}
              {nearShelters.map(({ s, d }) => <li key={s.shelter_id}>Shelter <b>{s.name}</b> · {(d / 1000).toFixed(1)} km · cap. {s.capacity_people} ({s.capacity_source})</li>)}</ul>
          </> : <p className="tg-muted">Select an incident.</p>}
        </Panel>
      </div>
      <div className="tg-col tg-col--map">
        <Panel title="Shelters, Incidents & Access" icon="shelter" className="tg-panel--map">
          <FlatMap label="Relief shelters, generated incidents and access" bbox={GCC_BBOX} minHeight={560} deps={[city, data.wardShapes, shelters, mapInc, inc?.incident_id]} pills={PLACE_PILLS}
            onPick={(lon, lat, p) => { const [x, y] = p(lon, lat); let best: T.Incident | null = null; let bd = 144; for (const i of mapInc) { const [ix, iy] = p(i.location.lon, i.location.lat); const d = (ix - x) ** 2 + (iy - y) ** 2; if (d < bd) { bd = d; best = i; } } if (best) setSelected(best.incident_id); }}
            draw={(ctx, p) => {
              for (const f of data.wardShapes?.features ?? []) strokeGeom(ctx, p, f.geometry, 'rgba(34,211,255,.18)', 0.7);
              drawCityRoads(ctx, p, city, 'rgba(120,160,190,.28)');
              for (const s of shelters) dot(ctx, p, s.location.lon, s.location.lat, 2.6, s.reachable ? '#3ddc84' : '#ff3b5c', 'rgba(0,0,0,.4)');
              for (const i of [...mapInc].reverse()) dot(ctx, p, i.location.lon, i.location.lat, i.severity === 'critical' ? 5 : 4, SEV_COLOR[i.severity]);
              if (inc) { const [x, y] = p(inc.location.lon, inc.location.lat); ctx.beginPath(); ctx.arc(x, y, 11, 0, Math.PI * 2); ctx.strokeStyle = '#fff'; ctx.lineWidth = 2; ctx.stroke(); }
            }}
            overlay={<FlatLegend className="tg-flatlegend--br" title="Legend" items={[{ label: 'Shelter (reachable)', color: '#3ddc84', kind: 'dot' }, { label: 'Shelter (cut off)', color: '#ff3b5c', kind: 'dot' }, { label: 'Incident (critical)', color: SEV_COLOR.critical, kind: 'dot' }, { label: 'Incident (warning)', color: SEV_COLOR.warning, kind: 'dot' }, { label: 'Incident (watch)', color: SEV_COLOR.watch, kind: 'dot' }]} />} />
          <p className="tg-source">{shelters.length} candidate relief sites (OSM, capacities assumed) · {mapInc.length} most severe generated incidents · click an incident</p>
        </Panel>
      </div>
      <div className="tg-col">
        <Panel title="Shelter & Response Summary" icon="shelter">
          <div className="tg-stats tg-stats--2">
            <Stat label="Shelters reachable" value={<>{reachable.length.toLocaleString('en-IN')}<small> / {shelters.length || '—'}</small></>} tone="green" />
            <Stat label="Total capacity" value={fmtN(reachable.reduce((a, s) => a + (s.capacity_people ?? 0), 0), 0)} note="reachable, assumed" tone="cyan" />
          </div>
        </Panel>
        <Panel title="Shelter Demand" icon="people">
          <ul className="tg-fresh tg-fresh--tight">
            <li><span>People needing shelter</span><b>{fmtN(totals?.demand_people, 0)}</b></li>
            <li><span>Served</span><b className="is-ok">{fmtN(totals?.served_people, 0)}</b></li>
            <li><span>Unserved</span><b className="is-bad">{fmtN(totals?.unserved_people, 0)}</b></li>
            <li><span>Unreachable</span><b className="is-bad">{fmtN(totals?.unreachable_people, 0)}</b></li>
          </ul>
        </Panel>
        <Panel title="Resources Deployed" icon="boat" sub="(SCENARIO_INPUT)">
          <ul className="tg-mini tg-mini--plain">{(['boat', 'rescue_team', 'ambulance', 'vehicle', 'pump'] as T.ResourceType[]).map((t) => { const r = byType(t); return r.total ? <li key={t}><Icon name={t === 'boat' ? 'boat' : 'people'} /><span>{t.replace('_', ' ')}s</span><b>{r.used} / {r.total}</b></li> : null; })}</ul>
          <details className="tg-details"><summary>Edit scenario inputs</summary>
            <table className="tg-table"><tbody>{(resources?.resources ?? []).map((r) => <tr key={r.resource_id}><th>{r.type.replace('_', ' ')}<small> {r.base.name}</small></th><td><input className="tg-num" type="number" min={0} max={500} aria-label={`${r.type} count`} value={draft[r.resource_id] ?? r.count} onChange={(e) => setDraft({ ...draft, [r.resource_id]: Number(e.target.value) })} /></td></tr>)}</tbody></table>
            <div className="tg-row-actions"><button type="button" className="tg-btn" onClick={save}>Save scenario inputs</button>{msg && <small role="status">{msg}</small>}</div>
          </details>
        </Panel>
        <Panel title={`Evacuation Plan${topEvac ? ` (${topEvac.ward_name})` : ''}`} icon="route" actions={evac && <button type="button" className="tg-btn tg-btn--small tg-btn--primary" onClick={() => setShowPlan(!showPlan)}>{showPlan ? 'Hide plan' : 'View Plan'}</button>}>
          {evac ? <>
            <ul className="tg-fresh tg-fresh--tight">
              <li><span>People to move</span><b>{fmtN(evac.totals.people_to_move, 0)}</b></li>
              <li><span>Placed in shelters</span><b className="is-ok">{fmtN(evac.totals.placed, 0)}</b></li>
              <li><span>Unplaced</span><b className="is-bad tg-big">{fmtN(evac.totals.unplaced, 0)}</b><small>{evac.totals.people_to_move ? `${Math.round((evac.totals.unplaced / evac.totals.people_to_move) * 100)}% have no shelter place` : ''}</small></li>
            </ul>
            {topEvac && <p className="tg-outcome">{topEvac.ward_name}: move ~{fmtN(topEvac.people_to_move, 0)} people to {topEvac.targets.length} shelter{topEvac.targets.length === 1 ? '' : 's'}{topEvac.targets.length ? `; est. ${Math.max(...topEvac.targets.map((t) => t.travel_min ?? 0)).toFixed(0)} min travel` : ''}.</p>}
            {showPlan && <div className="tg-table-wrap tg-table-wrap--scroll"><table className="tg-table"><thead><tr><th>Ward</th><th>Move</th><th>To shelters</th><th>Unplaced</th></tr></thead>
              <tbody>{evac.wards.slice(0, 30).map((w) => <tr key={w.ward_id}><th>{w.ward_name}</th><td>{fmtN(w.people_to_move, 0)}</td><td>{w.targets.slice(0, 3).map((t) => `${t.name} (${t.people}${t.travel_min != null ? `, ${Math.round(t.travel_min)} min` : ''}${t.conditional ? ', conditional' : ''})`).join('; ') || '—'}</td><td className={w.unplaced_people ? 'is-up' : ''}>{fmtN(w.unplaced_people, 0)}</td></tr>)}</tbody></table></div>}
            <p className="tg-source">{evac.basis ?? 'ASSUMPTION · decision support, not an evacuation order'} · {evac.source_mode}</p>
          </> : <p className="tg-muted" title={evacMsg ?? undefined}><span className="tg-na">—</span> {evacMsg ?? 'Loading evacuation plan…'}</p>}
        </Panel>
      </div>
    </div>
  );
}
