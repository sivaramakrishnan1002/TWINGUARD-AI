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
import { loadBoundary, loadGazetteer } from '../api/fixtures';
import { PLACES } from './constants';
import type { DepthFrame, FlowFrame, Incident, LonLat, RoadFeatureCollection, RouteOption, Shelter, StaticFeatureCollection } from '../api/v3types';
import type { FocusFile } from '../api/fixtures';
import type { CameraInfo, PickInfo, TwinCommand, TwinLayers, ViewMode } from './Twin3D';
import { EDGE_STYLE } from './constants';
import type { RoadStates } from '../api/tgr1';
import { FloodWaterLayer, loadDisplayMask } from './mapbox/waterLayer';
import { LOD, perfController, type Quality } from './mapbox/quality';

const TOKEN = ((import.meta.env.VITE_MAPBOX_TOKEN as string | undefined) ?? '').trim();
export const mapboxConfigured = () => TOKEN.length > 0;
/** CMA study area: the model grid bbox (79.984, 12.832 -> 80.366, 13.311); the camera may not leave it (plus a margin). */
const CMA_BOUNDS: [number, number, number, number] = [79.984, 12.832, 80.366, 13.311];
const CAMERA_MARGIN = 0.06;
/** App background (product.css --tg-canvas): everything outside the study boundary is painted in it. */
const OUTSIDE_COLOR = '#040d16';
const HOME = { center: [80.225, 13.035] as [number, number], zoom: 11.3, bearing: -15, pitch: 55 };
const SEV_COLOR: Record<string, string> = { critical: '#ff3b5c', warning: '#ffb020', watch: '#22d3ff', info: '#3ddc84' };

const zoomForRange = (range: number) => Math.max(9.5, Math.min(17.5, 16.3 - Math.log2(Math.max(200, range) / 1000)));
const fc = (features: GeoJSON.Feature[]): GeoJSON.FeatureCollection => ({ type: 'FeatureCollection', features });

interface Shared { map: mapboxgl.Map; el: HTMLDivElement; water: FloodWaterLayer; quality: Quality; ready: Promise<void> }
let SHARED: Shared | null = null;

/* ───────── B82: citywide road states (vector tiles + roads.bin feature-state) ───────── */
const ROAD_TILES = '/api/ai/v3/static/road-tiles/{z}/{x}/{y}.pbf';
/** contract class order (road_class_index) */
export const ROAD_CLASSES = ['motorway', 'motorway_link', 'trunk', 'trunk_link', 'primary', 'primary_link', 'secondary', 'secondary_link', 'tertiary', 'tertiary_link', 'residential', 'living_street', 'unclassified', 'road', 'service'];
const NEUTRAL = '#6b7d8f';
/** the effective state of an edge: its feature-state, else the frame's majority state (base); -1 = no states loaded */
const roadState = (base: number) => ['coalesce', ['feature-state', 's'], base];
function roadPaint(base: number): Record<string, unknown> {
  const st = roadState(base);
  const major = ['<=', ['get', 'road_class_index'], 9];
  return {
    'line-color': ['match', st, 0, EDGE_STYLE.ASSESSED_PASSABLE.color, 1, EDGE_STYLE.ASSESSED_BLOCKED.color, 2, EDGE_STYLE.UNKNOWN.color, NEUTRAL],
    // major roads read at city zoom; blocked roads always carry the message
    'line-width': ['interpolate', ['linear'], ['zoom'],
      10, ['case', ['==', st, 1], 1.6, major, 0.7, 0.25],
      13, ['case', ['==', st, 1], 2.6, major, 1.4, 0.6],
      16, ['case', ['==', st, 1], 4.4, major, 3.0, 1.8]],
    'line-opacity': ['match', st, 1, 0.95, 2, 0.8, 0, ['case', major, 0.5, 0.32], 0.22],
    'line-emissive-strength': 1,
  };
}
/** what the map currently shows: the states, the default (majority) state and the per-edge state applied */
const ROADS: { st: RoadStates | null; base: number; applied: Uint8Array | null; job: number; key: string } = { st: null, base: -1, applied: null, job: 0, key: '' };
/**
 * Apply a frame's states as feature-state. The majority state is the layer default (paint), so only the other edges
 * get a feature-state (~15-30k of 493k on a citywide run); between frames only edges whose state changed are touched.
 * Work is chunked so a frame never blocks the main thread.
 */
function applyRoadStates(map: mapboxgl.Map, st: RoadStates | null) {
  const key = st ? `${st.header.run_id}/${st.header.frame_index}` : '';
  if (key === ROADS.key) return;
  ROADS.key = key;
  const my = ++ROADS.job;
  const src = { source: 'tg-roads', sourceLayer: 'roads' };
  if (!st) {
    ROADS.st = null; ROADS.applied = null;
    if (map.getSource('tg-roads')) map.removeFeatureState(src);
    if (ROADS.base !== -1 && map.getLayer('tg-roads')) for (const [k, v] of Object.entries(roadPaint(-1))) map.setPaintProperty('tg-roads', k as 'line-color', v as never);
    ROADS.base = -1;
    publishRoads();
    return;
  }
  const n = st.state.length;
  const c = [0, 0, 0, 0];
  for (let i = 0; i < n; i += 1) c[st.state[i] & 3] += 1;
  const base = c.indexOf(Math.max(...c));
  const fresh = base !== ROADS.base || !ROADS.applied || ROADS.applied.length !== n;
  if (fresh) {
    map.removeFeatureState(src);
    for (const [k, v] of Object.entries(roadPaint(base))) map.setPaintProperty('tg-roads', k as 'line-color', v as never);
    ROADS.applied = new Uint8Array(n).fill(base);
    ROADS.base = base;
  }
  ROADS.st = st;
  const applied = ROADS.applied!;
  let i = 0;
  const step = () => {
    if (my !== ROADS.job) return;
    const end = Math.min(n, i + 20000);
    for (; i < end; i += 1) {
      const v = st.state[i];
      if (v === applied[i]) continue;
      if (v === base) map.removeFeatureState({ ...src, id: i }, 's'); else map.setFeatureState({ ...src, id: i }, { s: v });
      applied[i] = v;
    }
    if (i < n) { window.setTimeout(step, 0); return; }
    publishRoads();
  };
  step();
}
function publishRoads() {
  if (!import.meta.env.DEV) return;
  const st = ROADS.st;
  (window as unknown as { __tgRoads?: unknown }).__tgRoads = { key: ROADS.key, base: ROADS.base, done: ROADS.key !== '' || !st, counts: st?.header.counts ?? null, stateOf: (id: number) => (st ? st.state[id] : null), at: Date.now() };
}
/** B72 Studio: Mapbox Standard light preset (Day / Dusk / Night / Dawn); dusk is the default look. */
export type LightPreset = 'day' | 'dusk' | 'night' | 'dawn';
let LIGHT: LightPreset = 'dusk';
export function setTwinLight(p: LightPreset) {
  LIGHT = p;
  const m = SHARED?.map;
  if (m && m.isStyleLoaded()) m.setConfigProperty('basemap', 'lightPreset', p);
}
export const twinLight = () => LIGHT;

function createShared(): Shared {
  mapboxgl.accessToken = TOKEN;
  const el = document.createElement('div');
  el.className = 'tg-mapbox';
  el.style.cssText = 'position:absolute;inset:0';
  // B70: the starting tier fixes the map-creation settings (pixel ratio, antialias, tile cache); the rest follows the tier live
  const perf = perfController();
  const quality = perf.tier;
  const L = LOD[quality];
  const map = new mapboxgl.Map({
    container: el, style: 'mapbox://styles/mapbox/standard', ...HOME, antialias: L.antialias,
    pixelRatio: Math.min(window.devicePixelRatio || 1, L.pixelRatioCap), ...(L.maxTileCacheSize ? { maxTileCacheSize: L.maxTileCacheSize } : {}),
    maxBounds: [[CMA_BOUNDS[0] - CAMERA_MARGIN, CMA_BOUNDS[1] - CAMERA_MARGIN], [CMA_BOUNDS[2] + CAMERA_MARGIN, CMA_BOUNDS[3] + CAMERA_MARGIN]],
    attributionControl: false, config: { basemap: { lightPreset: LIGHT, show3dObjects: false, showPointOfInterestLabels: false, showTransitLabels: false, showPlaceLabels: false, showRoadLabels: false } },
  } as mapboxgl.MapOptions);
  // B64: attribution visible by default (Mapbox, OpenStreetMap, Google Open Buildings), not only behind the (i) toggle
  map.addControl(new mapboxgl.AttributionControl({ compact: false, customAttribution: 'Buildings © Google Open Buildings 2.5D (CC BY 4.0) · Flood: TwinGuard simulation (SIMULATED)' }), 'bottom-right');
  const water = new FloodWaterLayer({ quality });
  const ready = new Promise<void>((resolve) => map.on('style.load', () => { addLayers(map, water, quality); addBoundary(map); fitLimits(map); applyTier(map, water, perf.tier); resolve(); }));
  map.on('resize', () => fitLimits(map));
  const shared: Shared = { map, el, water, quality, ready };
  const colour = floodedBuildingColourer(shared);
  // isStyleLoaded() is false while any source is still loading tiles (a tier drop happens exactly then): apply once our
  // layers exist instead, so a change is never dropped (the latest tier wins)
  perf.subscribe((t) => { shared.quality = t; void ready.then(() => { if (shared.quality === t) { applyTier(map, water, t); colour(); } }); });
  water.onDrawn = (info) => {
    if (import.meta.env.DEV) (window as unknown as { __tgWater?: unknown }).__tgWater = { ...info, at: Date.now() };
    colour();
  };
  map.on('moveend', colour);
  if (import.meta.env.DEV) {
    (window as unknown as { __tgMap?: mapboxgl.Map }).__tgMap = map;
    (window as unknown as { __tgWaterProbe?: unknown }).__tgWaterProbe = { at: (lon: number, lat: number) => water.probe(lon, lat), cap: () => water.colourCap, particles: () => water.particleCount() };
  }
  return shared;
}

/**
 * B64: flooded buildings coloured by depth. At street zoom (>= 14) each rendered building is looked up at its centroid
 * (tile properties cx, cy; building tiles carry stable ids) in the drawn water, and feature-state d (m) is set for the
 * ones standing in >= 0.15 m; the extrusion colour follows the depth classes (blue 0.15-0.5, orange 0.5-1, red > 1 m).
 * Runs in small batches after each drawn frame / camera move so playback never stalls.
 */
function floodedBuildingColourer(s: Shared) {
  let flooded = new Map<number, number>();
  let timer = 0;
  let job = 0;
  let lastRun = 0;
  // B70: the visible buildings (id, centroid) are queried once per camera position / building-tile load and reused for
  // every playback frame; queryRenderedFeatures was the main street-level playback cost
  let seen: { key: string; ids: Float64Array; cx: Float64Array; cy: Float64Array } | null = null;
  let tilesRev = 0;
  // building tiles that arrive after the water was drawn (static frame) must be coloured too: recolour on their load
  s.map.on('sourcedata', (e: mapboxgl.MapSourceDataEvent) => { if (e.sourceId === 'tg-buildings' && e.isSourceLoaded) { tilesRev += 1; schedule(); } });
  const visible = (m: mapboxgl.Map) => {
    const c = m.getCenter();
    const key = `${c.lng.toFixed(6)},${c.lat.toFixed(6)},${m.getZoom().toFixed(3)},${m.getBearing().toFixed(1)},${m.getPitch().toFixed(1)},${tilesRev},${s.quality}`;
    if (seen?.key === key) return seen;
    const feats = m.queryRenderedFeatures({ layers: ['tg-buildings'] });
    const ids: number[] = []; const xs: number[] = []; const ys: number[] = []; const dup = new Set<number>();
    for (const f of feats) {
      const id = typeof f.id === 'number' ? f.id : Number(f.id);
      const p = f.properties as { cx?: number; cy?: number } | null;
      if (!id || p?.cx == null || p.cy == null || dup.has(id)) continue;
      dup.add(id); ids.push(id); xs.push(p.cx); ys.push(p.cy);
    }
    seen = { key, ids: Float64Array.from(ids), cx: Float64Array.from(xs), cy: Float64Array.from(ys) };
    return seen;
  };
  const clearAll = () => { for (const id of flooded.keys()) s.map.removeFeatureState({ source: 'tg-buildings', sourceLayer: 'buildings', id }, 'd'); flooded = new Map(); };
  const run = () => {
    timer = 0;
    lastRun = performance.now();
    const my = ++job;
    const m = s.map;
    if (!m.getLayer('tg-buildings') || m.getZoom() < 14 || m.getLayoutProperty('tg-buildings', 'visibility') === 'none') { clearAll(); publish(0); return; }
    const v = visible(m);
    const n = v.ids.length;
    const next = new Map<number, number>();
    let i = 0;
    const step = () => {
      if (my !== job) return;
      const end = Math.min(n, i + 3000);
      for (; i < end; i += 1) {
        const id = v.ids[i];
        const d = s.water.depthAt(v.cx[i], v.cy[i]);
        // B70: store the depth class (one representative value per class), so playback only touches buildings whose class changed
        if (d != null && d >= 0.15) next.set(id, d > 1 ? 1.5 : d > 0.5 ? 0.75 : 0.3);
      }
      if (i < n) { window.setTimeout(step, 0); return; }
      for (const id of flooded.keys()) if (!next.has(id)) m.removeFeatureState({ source: 'tg-buildings', sourceLayer: 'buildings', id }, 'd');
      for (const [id, d] of next) if (flooded.get(id) !== d) m.setFeatureState({ source: 'tg-buildings', sourceLayer: 'buildings', id }, { d });
      flooded = next;
      publish(flooded.size);
    };
    step();
  };
  const publish = (n: number) => { if (import.meta.env.DEV) (window as unknown as { __tgFlooded?: number }).__tgFlooded = n; };
  // throttled per tier (Low: at most every 4 s), never more often than every 250 ms
  const schedule = () => {
    if (timer) return;
    const every = LOD[s.quality].floodColourEveryMs || 4000;
    timer = window.setTimeout(run, Math.max(250, every - (performance.now() - lastRun)));
  };
  return schedule;
}

/** Label filter with the tier's zoom shift (fewer gazetteer labels on lower tiers). */
const labelFilter = (shift: number) => ['<=', ['get', 'rank'], ['step', ['zoom'], 0, 10.6 + shift, 1, 11.8 + shift, 2, 13.4 + shift, 3, 14.6 + shift, 4]];

/** B70: apply a tier live (buildings level of detail and effects, labels, water / particles / animation). */
function applyTier(map: mapboxgl.Map, water: FloodWaterLayer, t: Quality) {
  const L = LOD[t];
  if (map.getLayer('tg-buildings')) {
    map.setLayerZoomRange('tg-buildings', L.buildingsMinZoom, 24);
    map.setFilter('tg-buildings', L.buildingsMinHeight > 0 ? ['>=', ['get', 'h'], L.buildingsMinHeight] : null);
    map.setPaintProperty('tg-buildings', 'fill-extrusion-ambient-occlusion-intensity', L.ambientOcclusion ? 0.5 : 0);
    map.setPaintProperty('tg-buildings', 'fill-extrusion-vertical-gradient', L.verticalGradient);
  }
  if (map.getLayer('tg-labels')) map.setFilter('tg-labels', labelFilter(L.labelZoomShift) as mapboxgl.FilterSpecification);
  water.setQuality(t);
  map.triggerRepaint();
}

/**
 * Owner request (B64): the map shows only the decided CMA study boundary. An inverted polygon (the world with the CMA as
 * a hole) is painted opaque in the app background in the top slot, so it also covers the basemap's roads, labels, POIs
 * and the sea outside; a glowing cyan line marks the edge (as the Cesium clip did). Satellite 3D (Cesium) clips itself.
 */
function addBoundary(map: mapboxgl.Map) {
  map.addSource('tg-outside', { type: 'geojson', data: fc([]) });
  map.addSource('tg-boundary', { type: 'geojson', data: fc([]) });
  map.addLayer({ id: 'tg-outside', type: 'fill', source: 'tg-outside', slot: 'top', paint: { 'fill-color': OUTSIDE_COLOR, 'fill-opacity': 1, 'fill-emissive-strength': 1, 'fill-antialias': false } } as mapboxgl.AnyLayer);
  map.addLayer({ id: 'tg-boundary-glow', type: 'line', source: 'tg-boundary', slot: 'top', layout: { 'line-join': 'round' }, paint: { 'line-color': '#22d3ff', 'line-width': 9, 'line-blur': 7, 'line-opacity': 0.55, 'line-emissive-strength': 1 } } as mapboxgl.AnyLayer);
  map.addLayer({ id: 'tg-boundary', type: 'line', source: 'tg-boundary', slot: 'top', layout: { 'line-join': 'round' }, paint: { 'line-color': '#7fe8ff', 'line-width': 2, 'line-emissive-strength': 1 } } as mapboxgl.AnyLayer);
  // our own labels, inside the study area only (the basemap's place / road labels are off; they draw above every slot)
  map.addSource('tg-labels', { type: 'geojson', data: fc([]) });
  map.addLayer({
    id: 'tg-labels', type: 'symbol', source: 'tg-labels', slot: 'top',
    filter: labelFilter(0),
    layout: { 'text-field': ['get', 'name'], 'text-font': ['DIN Pro Medium', 'Arial Unicode MS Regular'], 'text-size': ['match', ['get', 'rank'], 0, 15, 1, 13.5, 2, 12.5, 11.5], 'text-letter-spacing': 0.04, 'text-max-width': 9, 'symbol-sort-key': ['get', 'rank'], 'text-padding': 3 },
    paint: { 'text-color': ['match', ['get', 'rank'], 0, '#f4fbff', 1, '#e3f1fb', '#c9dceb'], 'text-halo-color': '#04101c', 'text-halo-width': 1.6, 'text-emissive-strength': 1 },
  } as mapboxgl.AnyLayer);
  void loadGazetteer().then((g) => {
    const curated = new Set(PLACES.map((x) => x.name.toLowerCase()));
    const feats: GeoJSON.Feature[] = PLACES.map((x) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [x.lon, x.lat] }, properties: { name: x.name, rank: 0 } }));
    for (const x of g?.places ?? []) if (!curated.has(x.name.toLowerCase())) feats.push({ type: 'Feature', geometry: { type: 'Point', coordinates: [x.lon, x.lat] }, properties: { name: x.name, rank: x.rank } });
    (map.getSource('tg-labels') as mapboxgl.GeoJSONSource | undefined)?.setData(fc(feats));
  }).catch(() => undefined);
  void loadBoundary().then((b) => {
    if (!b) return;
    const rings = b.features.flatMap((f) => (f.geometry.type === 'Polygon' ? [(f.geometry.coordinates as number[][][])[0]] : f.geometry.type === 'MultiPolygon' ? (f.geometry.coordinates as number[][][][]).map((p) => p[0]) : []));
    const world = [[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]];
    (map.getSource('tg-outside') as mapboxgl.GeoJSONSource | undefined)?.setData(fc([{ type: 'Feature', geometry: { type: 'Polygon', coordinates: [world, ...rings.map((r) => [...r].reverse())] }, properties: {} }]));
    (map.getSource('tg-boundary') as mapboxgl.GeoJSONSource | undefined)?.setData(fc(rings.map((r) => ({ type: 'Feature', geometry: { type: 'LineString', coordinates: r }, properties: {} }))));
  }).catch(() => undefined);
}
/** Min zoom: the boundary may not shrink below the view (cannot zoom out past it filling the map). */
function fitLimits(map: mapboxgl.Map) {
  const c = map.getContainer();
  if (!c.clientWidth || !c.clientHeight) return; // detached between tabs; re-run on the next resize
  // top-down fit of the study bbox: zooming out further would only show masked background
  const cam = map.cameraForBounds([[CMA_BOUNDS[0], CMA_BOUNDS[1]], [CMA_BOUNDS[2], CMA_BOUNDS[3]]], { padding: 8, pitch: 0, bearing: 0 } as Parameters<mapboxgl.Map['cameraForBounds']>[1]);
  if (cam?.zoom != null) map.setMinZoom(Math.max(8, cam.zoom - 0.1));
}
/** Default / Home view: the whole boundary, tilted, looking north-north-west over the city. */
function homeView(map: mapboxgl.Map, flat: boolean) {
  const cam = map.cameraForBounds([[CMA_BOUNDS[0], CMA_BOUNDS[1]], [CMA_BOUNDS[2], CMA_BOUNDS[3]]], { padding: 12, bearing: flat ? 0 : -12, pitch: flat ? 0 : 45 } as Parameters<mapboxgl.Map["cameraForBounds"]>[1]);
  return { center: cam?.center ?? HOME.center, zoom: (cam?.zoom ?? HOME.zoom) + (flat ? 0 : 0.35), bearing: flat ? 0 : -12, pitch: flat ? 0 : 45 };
}

function addLayers(map: mapboxgl.Map, water: FloodWaterLayer, quality: Quality) {
  map.addSource('tg-buildings', { type: 'vector', tiles: [`${location.origin}/tiles/buildings/{z}/{x}/{y}.pbf`], minzoom: 12, maxzoom: 15, bounds: CMA_BOUNDS });
  map.addLayer({
    id: 'tg-buildings', type: 'fill-extrusion', source: 'tg-buildings', 'source-layer': 'buildings', slot: 'middle', minzoom: LOD[quality].buildingsMinZoom,
    paint: {
      'fill-extrusion-height': ['get', 'h'], 'fill-extrusion-base': 0,
      // dry: soft grey-white by height; flooded (feature-state d, m): depth classes of the twin legend
      'fill-extrusion-color': ['case', ['>=', ['coalesce', ['feature-state', 'd'], 0], 0.15],
        ['step', ['feature-state', 'd'], '#2f7cff', 0.5, '#ff9f43', 1.0, '#ff3b5c'],
        ['interpolate', ['linear'], ['get', 'h'], 3, '#c9d3de', 8, '#d9e1ea', 20, '#e8eef5', 45, '#f6f9fc']],
      // B64 brighter default: buildings carry their own light at dusk so the city reads as 3D; flooded ones glow
      'fill-extrusion-opacity': 1, 'fill-extrusion-ambient-occlusion-intensity': 0.5, 'fill-extrusion-ambient-occlusion-radius': 4,
      'fill-extrusion-emissive-strength': ['case', ['>=', ['coalesce', ['feature-state', 'd'], 0], 0.15], 0.8, 0.42], 'fill-extrusion-vertical-gradient': true,
    },
  } as mapboxgl.AnyLayer);
  map.addLayer(water as unknown as mapboxgl.AnyLayer);
  const empty = fc([]);
  for (const id of ['tg-wards', 'tg-shelters', 'tg-incidents', 'tg-route', 'tg-focus']) map.addSource(id, { type: 'geojson', data: empty });
  // B82: every drivable edge of the CMA (A37 / B81 vector tiles); its state per run frame comes from roads.bin as
  // feature-state "s" keyed by edge_index (promoteId), so colours cover the whole city without any bbox limit
  map.addSource('tg-roads', { type: 'vector', tiles: [`${location.origin}${ROAD_TILES}`], minzoom: 10, maxzoom: 16, promoteId: 'edge_index', bounds: CMA_BOUNDS } as mapboxgl.VectorSourceSpecification);
  map.addLayer({ id: 'tg-wards-line', type: 'line', source: 'tg-wards', slot: 'middle', paint: { 'line-color': '#7fd8ff', 'line-width': 1, 'line-opacity': 0.55 } } as mapboxgl.AnyLayer);
  map.addLayer({ id: 'tg-wards-hl', type: 'line', source: 'tg-wards', slot: 'middle', filter: ['==', ['get', 'hl'], 1], paint: { 'line-color': '#ffe066', 'line-width': 3.2, 'line-emissive-strength': 1 } } as mapboxgl.AnyLayer);
  map.addLayer({ id: 'tg-roads', type: 'line', source: 'tg-roads', 'source-layer': 'roads', slot: 'middle', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: roadPaint(-1) } as mapboxgl.AnyLayer);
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

export function MapboxTwin({ mode, layers, frame, gridVersion = null, focusBox = null, roadStates = null, wards, highlightWard, shelters, incidents, route, flyTo, command, onCamera, onPick, onMapClick, className = '' }: {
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
  /** B82: per-edge states of the current frame (roads.bin) for the citywide road tiles */
  roadStates?: RoadStates | null;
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
    s.water.setParticles(layers.hqWater);
    if (!frame) return;
    const runId = frame.run_id;
    s.water.setRun(runId, frame.grid);
    void maskFor(gridVersion ?? 'v1').then((m) => { if (SHARED?.water === s.water) s.water.setMask(m, runId); });
    if (frame.frame_index != null) { s.water.setFrame(frame.frame_index); s.water.prefetch(frame.frame_index + 1); }
  }, [frame, ok, layers.water, layers.hqWater, gridVersion]);

  /* overlays */
  const setData = (id: string, data: GeoJSON.FeatureCollection) => { const src = shared()?.map.getSource(id) as mapboxgl.GeoJSONSource | undefined; src?.setData(data); };
  const vis = (id: string, on: boolean) => { const m = shared()?.map; if (m?.getLayer(id)) m.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none'); };
  useEffect(() => { const m = shared()?.map; if (!ok || !m) return; applyRoadStates(m, roadStates); vis('tg-roads', layers.roads); }, [roadStates, ok, layers.roads]);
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
      s.map.flyTo(home ? { ...homeView(s.map, mode === '2d'), duration: 1800, essential: true }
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
    else if (command.type === 'home') m.flyTo({ ...homeView(m, mode === '2d'), duration: 1500, essential: true });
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
  if (id === 'tg-roads') {
    const e = Number(f.id ?? p.edge_index); const st = ROADS.st;
    const s = (f.state as { s?: number } | undefined)?.s ?? (st ? st.state[e] : ROADS.base);
    const name = (['ASSESSED_PASSABLE', 'ASSESSED_BLOCKED', 'UNKNOWN', 'NOT_IN_RUN_DOMAIN'] as const)[s] ?? null;
    const cm = st && e >= 0 && e < st.depthCm.length ? st.depthCm[e] : 65535;
    const label = name === 'NOT_IN_RUN_DOMAIN' ? 'Not in this run’s model domain' : name ? EDGE_STYLE[name].label : 'No road states for this run';
    return { kind: 'road', title: `${(ROAD_CLASSES[Number(p.road_class_index)] ?? 'road').replace(/_/g, ' ')} · edge ${e}`, location: at, lines: [['State', label], ['Depth', cm === 65535 ? 'Unknown' : `${(cm / 100).toFixed(2)} m`], ['Source', 'SIMULATED · roads.bin (same rule as /roads and /routes)']] };
  }
  if (id === 'tg-route') return { kind: 'road', title: `Route (${String(p.policy).replace(/_/g, ' ')})`, location: at, lines: [['Status', String(p.status)], ['Distance', p.km != null ? `${Number(p.km).toFixed(1)} km` : '—']] };
  if (id === 'tg-buildings') return { kind: 'building', title: 'Building', location: at, lines: [['Height', `${Number(p.h).toFixed(1)} m (Open Buildings 2.5D)`]] };
  return { kind: 'ward', title: String(p.ward_name ?? `Ward ${p.ward_id}`), location: at, lines: [['Zone', String(p.zone ?? '—')]] };
}
