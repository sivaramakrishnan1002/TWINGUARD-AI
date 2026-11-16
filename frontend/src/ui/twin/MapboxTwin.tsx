/**
 * B60 · Mapbox 3D city twin (owner decision OD-2026-11-14/15): Mapbox Standard basemap (dusk light, Mapbox 3D objects
 * off), our building extrusions with real heights (Google Open Buildings 2.5D, vector tiles under /tiles/buildings),
 * the simulated flood as streamed 3D water (FloodWaterLayer, B59 depth tiles, A31 display mask) and the run's
 * overlays (3-state roads, wards, shelters, generated incidents, routes, focus box). Same props as Twin3D so the map
 * stage can swap them; Cesium stays as the optional "Satellite 3D" mode.
 * One Mapbox map (one WebGL context) is shared by every tab and re-parented into the visible host.
 * Token: VITE_MAPBOX_TOKEN in frontend/.env.local (git-ignored); without it the stage keeps Cesium.
 */
import { useEffect, useRef, useState } from 'react';
import mapboxgl from 'mapbox-gl';
import 'mapbox-gl/dist/mapbox-gl.css';
import { lonLatToUtm } from '../api/geo';
import type { DepthFrame, FlowFrame, Incident, LonLat, RoadFeatureCollection, RouteOption, Shelter, StaticFeatureCollection } from '../api/v3types';
import type { FocusFile } from '../api/fixtures';
import type { CameraInfo, PickInfo, TwinCommand, TwinLayers, ViewMode } from './Twin3D';
import { EDGE_STYLE } from './constants';
import { FloodWaterLayer, loadDisplayMask, type Quality } from './mapbox/waterLayer';

const TOKEN = ((import.meta.env.VITE_MAPBOX_TOKEN as string | undefined) ?? '').trim();
export const mapboxConfigured = () => TOKEN.length > 0;
/** CMA study area (pre-2022 bbox with margin); the camera stays near it. */
const CMA_BOUNDS: [number, number, number, number] = [79.9, 12.78, 80.45, 13.36];
const HOME = { center: [80.225, 13.035] as [number, number], zoom: 11.3, bearing: -15, pitch: 55 };
const SEV_COLOR: Record<string, string> = { critical: '#ff3b5c', warning: '#ffb020', watch: '#22d3ff', info: '#3ddc84' };

function detectQuality(): Quality {
  try {
    const gl = document.createElement('canvas').getContext('webgl2');
    const d = gl?.getExtension('WEBGL_debug_renderer_info');
    const r = String(d ? gl!.getParameter(d.UNMASKED_RENDERER_WEBGL) : '').toLowerCase();
    return /swiftshader|llvmpipe|software|basic render/.test(r) ? 'low' : /nvidia|geforce|rtx|gtx|radeon rx|radeon pro|quadro|arc a/.test(r) ? 'high' : 'standard';
  } catch { return 'standard'; }
}
const zoomForRange = (range: number) => Math.max(9.5, Math.min(17.5, 16.3 - Math.log2(Math.max(200, range) / 1000)));
const fc = (features: GeoJSON.Feature[]): GeoJSON.FeatureCollection => ({ type: 'FeatureCollection', features });

interface Shared { map: mapboxgl.Map; el: HTMLDivElement; water: FloodWaterLayer; quality: Quality; ready: Promise<void> }
let SHARED: Shared | null = null;

function createShared(): Shared {
  mapboxgl.accessToken = TOKEN;
  const el = document.createElement('div');
  el.className = 'tg-mapbox';
  el.style.cssText = 'position:absolute;inset:0';
  const quality = detectQuality();
  const map = new mapboxgl.Map({
    container: el, style: 'mapbox://styles/mapbox/standard', ...HOME, antialias: quality === 'high',
    maxBounds: [[CMA_BOUNDS[0] - 0.35, CMA_BOUNDS[1] - 0.3], [CMA_BOUNDS[2] + 0.35, CMA_BOUNDS[3] + 0.3]],
    attributionControl: false, config: { basemap: { lightPreset: 'dusk', show3dObjects: false, showPointOfInterestLabels: false, showTransitLabels: false } },
  } as mapboxgl.MapOptions);
  map.addControl(new mapboxgl.AttributionControl({ compact: true, customAttribution: 'Buildings: Google Open Buildings 2.5D (CC BY 4.0) · Flood: TwinGuard simulation (SIMULATED)' }), 'bottom-right');
  const water = new FloodWaterLayer({ quality });
  const ready = new Promise<void>((resolve) => map.on('style.load', () => { addLayers(map, water, quality); resolve(); }));
  if (import.meta.env.DEV) {
    (window as unknown as { __tgMap?: mapboxgl.Map }).__tgMap = map;
    water.onDrawn = (info) => { (window as unknown as { __tgWater?: unknown }).__tgWater = { ...info, at: Date.now() }; };
  }
  return { map, el, water, quality, ready };
}

function addLayers(map: mapboxgl.Map, water: FloodWaterLayer, quality: Quality) {
  map.addSource('tg-buildings', { type: 'vector', tiles: [`${location.origin}/tiles/buildings/{z}/{x}/{y}.pbf`], minzoom: 12, maxzoom: 15, bounds: CMA_BOUNDS });
  map.addLayer({
    id: 'tg-buildings', type: 'fill-extrusion', source: 'tg-buildings', 'source-layer': 'buildings', slot: 'middle', minzoom: quality === 'high' ? 12 : 13,
    paint: {
      'fill-extrusion-height': ['get', 'h'], 'fill-extrusion-base': 0,
      'fill-extrusion-color': ['interpolate', ['linear'], ['get', 'h'], 3, '#b9c3cf', 8, '#cdd5df', 20, '#dfe6ee', 45, '#eef3f9'],
      'fill-extrusion-opacity': 1, 'fill-extrusion-ambient-occlusion-intensity': 0.35, 'fill-extrusion-emissive-strength': 0.12, 'fill-extrusion-vertical-gradient': true,
    },
  } as mapboxgl.AnyLayer);
  map.addLayer(water as unknown as mapboxgl.AnyLayer);
  const empty = fc([]);
  for (const id of ['tg-roads', 'tg-wards', 'tg-shelters', 'tg-incidents', 'tg-route', 'tg-focus']) map.addSource(id, { type: 'geojson', data: empty });
  map.addLayer({ id: 'tg-wards-line', type: 'line', source: 'tg-wards', slot: 'middle', paint: { 'line-color': '#7fd8ff', 'line-width': 1, 'line-opacity': 0.55 } } as mapboxgl.AnyLayer);
  map.addLayer({ id: 'tg-wards-hl', type: 'line', source: 'tg-wards', slot: 'middle', filter: ['==', ['get', 'hl'], 1], paint: { 'line-color': '#ffe066', 'line-width': 3.2, 'line-emissive-strength': 1 } } as mapboxgl.AnyLayer);
  map.addLayer({
    id: 'tg-roads', type: 'line', source: 'tg-roads', slot: 'middle', layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': ['match', ['get', 'state'], 'ASSESSED_BLOCKED', EDGE_STYLE.ASSESSED_BLOCKED.color, 'UNKNOWN', EDGE_STYLE.UNKNOWN.color, EDGE_STYLE.ASSESSED_PASSABLE.color], 'line-width': ['interpolate', ['linear'], ['zoom'], 11, ['match', ['get', 'state'], 'ASSESSED_BLOCKED', 2, 0.7], 15, ['match', ['get', 'state'], 'ASSESSED_BLOCKED', 4.2, 'UNKNOWN', 2.4, 1.6]],
      // passable roads are quiet context; blocked (and unknown) roads carry the message
      'line-opacity': ['match', ['get', 'state'], 'ASSESSED_BLOCKED', 0.95, 'UNKNOWN', 0.75, 0.38], 'line-emissive-strength': 1 },
  } as mapboxgl.AnyLayer);
  map.addLayer({ id: 'tg-route-casing', type: 'line', source: 'tg-route', slot: 'top', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': '#04101c', 'line-width': 9, 'line-opacity': 0.8 } } as mapboxgl.AnyLayer);
  map.addLayer({
    id: 'tg-route', type: 'line', source: 'tg-route', slot: 'top', layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': ['case', ['==', ['get', 'rank'], 0], '#3ddc84', '#b36bff'], 'line-width': 5.5, 'line-dasharray': ['case', ['==', ['get', 'rank'], 0], ['literal', [1, 0]], ['literal', [2, 1.2]]], 'line-emissive-strength': 1 },
  } as mapboxgl.AnyLayer);
  map.addLayer({ id: 'tg-focus', type: 'line', source: 'tg-focus', slot: 'top', paint: { 'line-color': '#5fe8ff', 'line-width': 3, 'line-blur': 1.5, 'line-emissive-strength': 1 } } as mapboxgl.AnyLayer);
  map.addLayer({
    id: 'tg-shelters', type: 'circle', source: 'tg-shelters', slot: 'top', minzoom: 12,
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 11, 3, 15, 7], 'circle-color': ['case', ['get', 'reachable'], '#3ddc84', '#ff3b5c'], 'circle-stroke-color': '#04101c', 'circle-stroke-width': 1.5, 'circle-emissive-strength': 1, 'circle-pitch-alignment': 'map' },
  } as mapboxgl.AnyLayer);
  map.addLayer({
    id: 'tg-incidents', type: 'circle', source: 'tg-incidents', slot: 'top',
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 11, 4, 15, 9], 'circle-color': ['match', ['get', 'severity'], 'critical', SEV_COLOR.critical, 'warning', SEV_COLOR.warning, 'watch', SEV_COLOR.watch, SEV_COLOR.info], 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 1.2, 'circle-opacity': 0.92, 'circle-emissive-strength': 1 },
  } as mapboxgl.AnyLayer);
}

const PICK_LAYERS = ['tg-incidents', 'tg-shelters', 'tg-route', 'tg-roads', 'tg-buildings', 'tg-wards-line'];

const MASKS = new Map<string, Promise<Awaited<ReturnType<typeof loadDisplayMask>>>>();
const maskFor = (v: 'v1' | 'v2') => { let p = MASKS.get(v); if (!p) { p = loadDisplayMask(v).catch(() => null); MASKS.set(v, p); } return p; };

export function MapboxTwin({ mode, layers, frame, gridVersion = null, focusBox = null, roads, wards, highlightWard, shelters, incidents, route, flyTo, command, onCamera, onPick, onMapClick, className = '' }: {
  mode: ViewMode;
  layers: TwinLayers;
  terrain?: unknown;
  frame: DepthFrame | null;
  /** 30 m citywide grid version of the run (v1 / v2) to pick its display mask; other runs use the v1 (A31) mask. */
  gridVersion?: 'v1' | 'v2' | null;
  flow?: FlowFrame | null;
  contextFrame?: DepthFrame | null;
  focusBox?: { bbox: [number, number, number, number]; label: string } | null;
  focus?: FocusFile | null;
  roads?: RoadFeatureCollection | null;
  wards?: StaticFeatureCollection | null;
  wardShapes?: StaticFeatureCollection | null;
  highlightWard?: number | null;
  shelters?: Shelter[] | null;
  incidents?: Incident[] | null;
  route?: RouteOption[] | null;
  flyTo?: { lon: number; lat: number; range?: number; key: string } | null;
  command?: TwinCommand | null;
  onCamera?: (c: CameraInfo) => void;
  onPick?: (info: PickInfo | null) => void;
  onMapClick?: (p: LonLat) => void;
  className?: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const [ok, setOk] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cb = useRef({ onCamera, onPick, onMapClick, frame });
  cb.current = { onCamera, onPick, onMapClick, frame };
  const shared = () => SHARED;

  /* attach the shared map to this host */
  useEffect(() => {
    const h = host.current;
    if (!h) return;
    if (!TOKEN) { setError('Mapbox token missing (VITE_MAPBOX_TOKEN)'); return; }
    try { SHARED ??= createShared(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); return; }
    const s = SHARED;
    h.appendChild(s.el);
    s.map.resize();
    let live = true;
    s.ready.then(() => { if (live) setOk(true); });
    const report = () => {
      const m = s.map;
      const c = m.getCenter(); const b = m.getBounds();
      const mpp = (78271.517 * Math.cos((c.lat * Math.PI) / 180)) / 2 ** m.getZoom();
      const cam = m.getFreeCameraOptions().position;
      cb.current.onCamera?.({ headingDeg: m.getBearing(), metersPer100px: mpp * 100, heightM: cam ? cam.toAltitude() : mpp * 800, viewBbox: b ? [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()] : null, center: { lon: c.lng, lat: c.lat } });
    };
    const click = (e: mapboxgl.MapMouseEvent) => {
      const p = { lon: e.lngLat.lng, lat: e.lngLat.lat };
      cb.current.onMapClick?.(p);
      const f = s.map.queryRenderedFeatures(e.point, { layers: PICK_LAYERS.filter((id) => s.map.getLayer(id)) })[0];
      if (f) { cb.current.onPick?.(pickFrom(f, p)); return; }
      const fr = cb.current.frame;
      let d: number | null = null;
      if (fr) { const [x, y] = lonLatToUtm(p.lon, p.lat); const c = Math.floor((x - fr.grid.origin_x_m) / fr.grid.cell_size_m); const r = Math.floor((fr.grid.origin_y_m - y) / fr.grid.cell_size_m); d = r >= 0 && c >= 0 && r < fr.rows && c < fr.cols ? fr.values[r][c] : null; }
      cb.current.onPick?.({ kind: 'ground', title: 'Model cell', location: p, lines: [['Simulated depth', d === null ? 'Outside model (unknown)' : `${d.toFixed(2)} m`], ['Model grid', fr ? `${fr.grid.cell_size_m} m cells` : '—']] });
    };
    s.map.on('moveend', report);
    s.map.on('rotate', report);
    s.map.on('click', click);
    window.setTimeout(report, 300);
    return () => {
      live = false;
      s.map.off('moveend', report); s.map.off('rotate', report); s.map.off('click', click);
      if (s.el.parentElement === h) h.removeChild(s.el);
    };
  }, []);

  /* view mode: 3D city (tilted, buildings) or 2D map (top-down) */
  useEffect(() => {
    const s = shared();
    if (!s || !ok) return;
    const m = s.map;
    const flat = mode === '2d';
    if (m.getLayer('tg-buildings')) m.setLayoutProperty('tg-buildings', 'visibility', !flat && layers.buildings ? 'visible' : 'none');
    m.setMaxPitch(flat ? 0 : 85);
    if (flat) { m.dragRotate.disable(); m.touchPitch.disable(); m.easeTo({ pitch: 0, bearing: 0, duration: 600 }); }
    else { m.dragRotate.enable(); m.touchPitch.enable(); if (m.getPitch() < 20) m.easeTo({ pitch: 55, duration: 800 }); }
  }, [mode, ok, layers.buildings]);

  /* water: the run and frame on screen, streamed from depth tiles */
  useEffect(() => {
    const s = shared();
    if (!s || !ok) return;
    s.water.setVisible(!!frame && layers.water);
    if (!frame) return;
    const runId = frame.run_id;
    s.water.setRun(runId, frame.grid);
    void maskFor(gridVersion ?? 'v1').then((m) => { if (SHARED?.water === s.water) s.water.setMask(m, runId); });
    if (frame.frame_index != null) { s.water.setFrame(frame.frame_index); s.water.prefetch(frame.frame_index + 1); }
  }, [frame, ok, layers.water]);

  /* overlays */
  const setData = (id: string, data: GeoJSON.FeatureCollection) => { const src = shared()?.map.getSource(id) as mapboxgl.GeoJSONSource | undefined; src?.setData(data); };
  const vis = (id: string, on: boolean) => { const m = shared()?.map; if (m?.getLayer(id)) m.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none'); };
  useEffect(() => { if (!ok) return; setData('tg-roads', fc((roads?.features ?? []) as unknown as GeoJSON.Feature[])); vis('tg-roads', layers.roads); }, [roads, ok, layers.roads]);
  useEffect(() => {
    if (!ok) return;
    setData('tg-wards', fc((wards?.features ?? []).map((f) => ({ type: 'Feature', geometry: f.geometry as GeoJSON.Geometry, properties: { ...f.properties, hl: Number(f.properties.ward_id) === highlightWard ? 1 : 0 } }))));
    vis('tg-wards-line', layers.wards);
  }, [wards, highlightWard, ok, layers.wards]);
  useEffect(() => { if (!ok) return; setData('tg-shelters', fc((shelters ?? []).map((x) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [x.location.lon, x.location.lat] }, properties: { id: x.shelter_id, name: x.name, reachable: x.reachable, capacity: x.capacity_people, source: x.capacity_source, depth: x.site_max_depth_m ?? null } })))); vis('tg-shelters', layers.shelters); }, [shelters, ok, layers.shelters]);
  useEffect(() => { if (!ok) return; setData('tg-incidents', fc((incidents ?? []).map((x) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [x.location.lon, x.location.lat] }, properties: { id: x.incident_id, title: x.title ?? x.type, severity: x.severity, type: x.type, time: x.valid_time_utc } })))); vis('tg-incidents', layers.incidents); }, [incidents, ok, layers.incidents]);
  useEffect(() => { if (!ok) return; setData('tg-route', fc((route ?? []).filter((r) => r.geometry).map((r, i) => ({ type: 'Feature', geometry: r.geometry as GeoJSON.Geometry, properties: { rank: i, policy: r.policy, status: r.route_status, km: r.distance_m != null ? r.distance_m / 1000 : null } })))); }, [route, ok]);
  useEffect(() => {
    if (!ok) return;
    const b = focusBox?.bbox;
    setData('tg-focus', fc(b ? [{ type: 'Feature', geometry: { type: 'LineString', coordinates: [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]], [b[0], b[1]]] }, properties: { label: focusBox!.label } }] : []));
  }, [focusBox?.bbox.join(','), ok]);

  /* camera */
  useEffect(() => {
    const s = shared();
    if (!s || !flyTo) return;
    const go = () => {
      const home = flyTo.key.startsWith('home');
      s.map.flyTo(home ? { ...HOME, pitch: mode === '2d' ? 0 : HOME.pitch, bearing: mode === '2d' ? 0 : HOME.bearing, duration: 1800, essential: true }
        : { center: [flyTo.lon, flyTo.lat], zoom: zoomForRange(flyTo.range ?? 2800), pitch: mode === '2d' ? 0 : (flyTo.range ?? 2800) > 20000 ? 50 : 62, duration: 1800, essential: true });
    };
    if (s.map.isStyleLoaded()) go(); else s.ready.then(go);
  }, [flyTo?.key]);
  useEffect(() => {
    const s = shared();
    if (!s || !command) return;
    const m = s.map;
    if (command.type === 'zoomIn') m.zoomIn();
    else if (command.type === 'zoomOut') m.zoomOut();
    else if (command.type === 'north') m.easeTo({ bearing: 0, duration: 500 });
    else if (command.type === 'tilt' && mode !== '2d') m.easeTo({ pitch: m.getPitch() > 30 ? 0 : 60, duration: 600 });
    else if (command.type === 'home') m.flyTo({ ...HOME, duration: 1500, essential: true });
  }, [command?.key]);

  return (
    <div className={`tg-twin ${className}`}>
      <div ref={host} className="tg-twin__canvas" aria-label="3D city map" role="application" />
      {error && <div className="tg-twin__error" role="alert"><strong>3D city map unavailable</strong><span>{error}</span></div>}
      {!ok && !error && <div className="tg-twin__progress" role="status"><i /><span>Loading 3D city…</span></div>}
    </div>
  );
}

function pickFrom(f: mapboxgl.MapboxGeoJSONFeature, at: LonLat): PickInfo {
  const p = (f.properties ?? {}) as Record<string, unknown>;
  const id = f.layer?.id ?? '';
  if (id === 'tg-incidents') return { kind: 'incident', title: String(p.title), location: at, lines: [['Severity', String(p.severity).toUpperCase()], ['Type', String(p.type).replace(/_/g, ' ')], ['Source', 'generated from the simulation']] };
  if (id === 'tg-shelters') return { kind: 'shelter', title: String(p.name), location: at, lines: [['Status', p.reachable ? 'Reachable (site dry)' : 'Not reachable'], ['Capacity', `${p.capacity} (${p.source})`], ['Site depth', p.depth == null ? 'Unknown' : `${Number(p.depth).toFixed(2)} m`]] };
  if (id === 'tg-roads') return { kind: 'road', title: String(p.road_class ?? 'Road segment'), location: at, lines: [['State', EDGE_STYLE[(p.state as keyof typeof EDGE_STYLE)]?.label ?? String(p.state)], ['Depth', p.depth_m == null ? 'Unknown' : `${Number(p.depth_m).toFixed(2)} m`], ...(p.unknown_reason ? [['Reason', String(p.unknown_reason)] as [string, string]] : [])] };
  if (id === 'tg-route') return { kind: 'road', title: `Route (${String(p.policy).replace(/_/g, ' ')})`, location: at, lines: [['Status', String(p.status)], ['Distance', p.km != null ? `${Number(p.km).toFixed(1)} km` : '—']] };
  if (id === 'tg-buildings') return { kind: 'building', title: 'Building', location: at, lines: [['Height', `${Number(p.h).toFixed(1)} m (Open Buildings 2.5D)`]] };
  return { kind: 'ward', title: String(p.ward_name ?? `Ward ${p.ward_id}`), location: at, lines: [['Zone', String(p.zone ?? '—')]] };
}
