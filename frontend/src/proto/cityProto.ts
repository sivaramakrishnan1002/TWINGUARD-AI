/* Prototype only: Mapbox Standard 3D city of Chennai with the TwinGuard flood simulation draped on it
 * (depth as glowing water + animated flow particles from the modelled velocities).
 * Token: VITE_MAPBOX_TOKEN in frontend/.env.local (git-ignored). Mapbox GL JS from the Mapbox CDN (window.mapboxgl).
 * Data: same-origin /api/ai/v3 (Vite proxy to the AI service on :8000). */
import { utmToLonLat } from '../ui/api/geo';
declare const mapboxgl: any;

mapboxgl.accessToken = (import.meta.env.VITE_MAPBOX_TOKEN as string | undefined)?.trim();
const API = '/api/ai/v3';
const params = new URLSearchParams(location.search);
const RUN = params.get('run') ?? 'evt-20261108T152128Z-59eba744'; // Dec 2015 citywide 120 m replay

const PLACES: Record<string, { center: [number, number]; zoom: number; bearing: number }> = {
  'T. Nagar': { center: [80.2337, 13.0405], zoom: 15.6, bearing: -25 },
  'Marina / Chepauk': { center: [80.2806, 13.0607], zoom: 15, bearing: 30 },
  'Central Station': { center: [80.2750, 13.0827], zoom: 15.6, bearing: 10 },
  'Guindy / IT corridor': { center: [80.2209, 13.0102], zoom: 14.8, bearing: -40 },
  'Velachery': { center: [80.2207, 12.9790], zoom: 14.8, bearing: 20 },
  'Anna Nagar': { center: [80.2101, 13.0850], zoom: 15.2, bearing: -15 },
  'Adyar': { center: [80.2565, 13.0012], zoom: 15, bearing: 35 },
  'Citywide': { center: [80.225, 13.04], zoom: 11.3, bearing: -20 },
};
const startPlace = PLACES[params.get('place') ?? ''] ?? PLACES['Velachery'];
const startPreset = params.get('light') ?? 'night';

const map = new mapboxgl.Map({
  container: 'map', style: 'mapbox://styles/mapbox/standard',
  center: startPlace.center, zoom: startPlace.zoom, pitch: 62, bearing: startPlace.bearing,
  antialias: true, preserveDrawingBuffer: params.has('shot'),
  config: { basemap: { lightPreset: startPreset, show3dObjects: true, showPointOfInterestLabels: true, showTransitLabels: false } },
});
map.addControl(new mapboxgl.NavigationControl({ visualizePitch: true }), 'top-right');
(window as any).__cityMap = map;

const mk = (parent: string, label: string, on: boolean, fn: () => void) => {
  const b = document.createElement('button'); b.textContent = label; if (on) b.classList.add('on');
  b.onclick = () => { document.querySelectorAll(`#${parent} button`).forEach((x) => x.classList.remove('on')); b.classList.add('on'); fn(); };
  document.getElementById(parent)!.appendChild(b);
};
for (const p of ['day', 'dusk', 'night', 'dawn']) mk('presets', p[0].toUpperCase() + p.slice(1), p === startPreset, () => map.setConfigProperty('basemap', 'lightPreset', p));
for (const [name, v] of Object.entries(PLACES)) mk('places', name, v === startPlace, () => map.flyTo({ ...v, pitch: 62, duration: 3500, essential: true }));

/* ---------------- flood layer ---------------- */
type Grid = { origin_x_m: number; origin_y_m: number; cell_size_m: number; rows: number; cols: number };
const SCALE = 3; // canvas pixels per 120 m model cell
const get = (p: string) => fetch(API + p).then((r) => { if (!r.ok) throw new Error(`${r.status} ${p}`); return r.json(); });

const depthCache = new Map<number, Float32Array>();
const flowCache = new Map<number, { u: Float32Array; v: Float32Array; g: Grid }>();
let grid: Grid; let frames: { valid_time_utc: string }[] = [];
let frame = Number(params.get('frame') ?? -1);
let playing = !params.has('shot');

async function loadDepth(i: number) {
  if (depthCache.has(i)) return depthCache.get(i)!;
  const d = await get(`/simulations/${RUN}/depth?frame_index=${i}&layer=depth_mean`);
  const a = new Float32Array(d.rows * d.cols);
  d.values.forEach((row: (number | null)[], r: number) => row.forEach((x, c) => { a[r * d.cols + c] = x ?? 0; }));
  depthCache.set(i, a); return a;
}
async function loadFlow(i: number) {
  if (flowCache.has(i)) return flowCache.get(i)!;
  const f = await get(`/simulations/${RUN}/flow?frame_index=${i}&stride=2`);
  const n = f.rows * f.cols, u = new Float32Array(n), v = new Float32Array(n);
  for (let r = 0; r < f.rows; r++) for (let c = 0; c < f.cols; c++) { u[r * f.cols + c] = f.u[r][c] ?? 0; v[r * f.cols + c] = f.v[r][c] ?? 0; }
  const o = { u, v, g: f.grid as Grid }; flowCache.set(i, o); return o;
}

const canvas = document.createElement('canvas');
const small = document.createElement('canvas');
const trail = document.createElement('canvas');
let depthNow: Float32Array | null = null; let flowNow: { u: Float32Array; v: Float32Array; g: Grid } | null = null;

function colour(d: number): [number, number, number, number] {
  if (d < 0.05) return [0, 0, 0, 0];
  const t = Math.min(1, d / 2);
  return [Math.round(90 - 70 * t), Math.round(215 - 140 * t), 255, Math.round(110 + 120 * Math.min(1, d / 0.8))];
}
function paintDepth() {
  if (!depthNow) return;
  const ctx = small.getContext('2d')!; const img = ctx.createImageData(grid.cols, grid.rows);
  for (let i = 0; i < depthNow.length; i++) { const [r, g, b, a] = colour(depthNow[i]); img.data.set([r, g, b, a], i * 4); }
  ctx.putImageData(img, 0, 0);
}

/* particles live in depth-grid cell coordinates */
const N = 7000; const px = new Float32Array(N), py = new Float32Array(N), age = new Float32Array(N);
function respawn(k: number) {
  for (let t = 0; t < 30; t++) {
    const x = Math.random() * grid.cols, y = Math.random() * grid.rows;
    if (depthNow && depthNow[(y | 0) * grid.cols + (x | 0)] > 0.1) { px[k] = x; py[k] = y; age[k] = Math.random() * 60; return; }
  }
  px[k] = -1; age[k] = 0;
}
function velAt(x: number, y: number): [number, number] {
  if (!flowNow) return [0, 0];
  const g = flowNow.g; const e = grid.origin_x_m + (x + 0.5) * grid.cell_size_m, n = grid.origin_y_m - (y + 0.5) * grid.cell_size_m;
  const c = Math.floor((e - g.origin_x_m) / g.cell_size_m), r = Math.floor((g.origin_y_m - n) / g.cell_size_m);
  if (c < 0 || r < 0 || c >= g.cols || r >= g.rows) return [0, 0];
  const i = r * g.cols + c; return [flowNow.u[i], flowNow.v[i]];
}
function step() {
  const tc = trail.getContext('2d')!;
  tc.globalCompositeOperation = 'destination-out'; tc.fillStyle = 'rgba(0,0,0,0.10)'; tc.fillRect(0, 0, trail.width, trail.height);
  tc.globalCompositeOperation = 'lighter'; tc.strokeStyle = 'rgba(210,250,255,0.85)'; tc.lineWidth = 1.4; tc.beginPath();
  const K = 4.0; // cells per animation frame per m/s (visual speed-up)
  for (let k = 0; k < N; k++) {
    if (px[k] < 0 || age[k] > 90) { respawn(k); continue; }
    const [u, v] = velAt(px[k], py[k]); const sp = Math.hypot(u, v);
    if (sp < 0.01 || !depthNow || depthNow[(py[k] | 0) * grid.cols + (px[k] | 0)] < 0.05) { age[k] = 999; continue; }
    const nx = px[k] + u * K, ny = py[k] - v * K;
    tc.moveTo(px[k] * SCALE, py[k] * SCALE); tc.lineTo(nx * SCALE, ny * SCALE);
    px[k] = nx; py[k] = ny; age[k]++;
  }
  tc.stroke();
  const ctx = canvas.getContext('2d')!;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(small, 0, 0, canvas.width, canvas.height);
  ctx.drawImage(trail, 0, 0);
}

const ui = document.createElement('div'); ui.className = 'player';
ui.innerHTML = `<button id="pp">${playing ? 'Pause' : 'Play'}</button><input id="tl" type="range" min="0" value="0" step="1"><span id="tt">loading flood…</span>
  <span class="lg"><i style="background:#5ad7ff"></i>0.05 m <i style="background:#2f8cff"></i>0.5 m <i style="background:#1449ff"></i>2 m+</span>`;
document.body.appendChild(ui);
const tl = ui.querySelector('#tl') as HTMLInputElement, tt = ui.querySelector('#tt')!, pp = ui.querySelector('#pp') as HTMLButtonElement;
pp.onclick = () => { playing = !playing; pp.textContent = playing ? 'Pause' : 'Play'; };
tl.oninput = () => setFrame(+tl.value);

let setting = 0;
async function setFrame(i: number) {
  const my = ++setting;
  const [d, f] = await Promise.all([loadDepth(i), loadFlow(i).catch(() => null)]);
  if (my !== setting) return;
  frame = i; depthNow = d; flowNow = f; paintDepth(); tl.value = String(i);
  tt.textContent = `Dec 2015 flood replay · ${frames[i]?.valid_time_utc?.slice(0, 16).replace('T', ' ')} UTC · frame ${i + 1}/${frames.length}`;
  if (i + 1 < frames.length) { loadDepth(i + 1); loadFlow(i + 1).catch(() => null); }
}

async function initFlood() {
  const run = await get(`/simulations/${RUN}`);
  grid = run.grid; frames = run.frames; tl.max = String(frames.length - 1);
  canvas.width = trail.width = grid.cols * SCALE; canvas.height = trail.height = grid.rows * SCALE;
  small.width = grid.cols; small.height = grid.rows;
  const W = grid.origin_x_m, N_ = grid.origin_y_m, E = W + grid.cols * grid.cell_size_m, S = N_ - grid.rows * grid.cell_size_m;
  const coords = [utmToLonLat(W, N_), utmToLonLat(E, N_), utmToLonLat(E, S), utmToLonLat(W, S)];
  map.addSource('flood', { type: 'canvas', canvas, coordinates: coords, animate: true });
  map.addLayer({ id: 'flood', type: 'raster', source: 'flood', slot: 'middle', paint: { 'raster-opacity': 0.92, 'raster-fade-duration': 0, 'raster-resampling': 'linear', 'raster-emissive-strength': 1 } });
  await setFrame(frame >= 0 ? Math.min(frame, frames.length - 1) : Math.round(frames.length * 0.75));
  for (let k = 0; k < N; k++) respawn(k);
  if (params.has('shot')) for (let s = 0; s < 70; s++) step();
  let last = performance.now();
  const loop = (t: number) => {
    step();
    if (playing && t - last > 900 && frame + 1 < frames.length && depthCache.has(frame + 1)) { last = t; setFrame(frame + 1); }
    requestAnimationFrame(loop);
  };
  requestAnimationFrame(loop);
  (window as any).__floodReady = true;
}

map.on('load', () => { initFlood().catch((e) => { tt.textContent = `flood layer failed: ${e.message}`; console.error(e); }); });
map.on('idle', () => { (window as any).__cityIdle = true; });
