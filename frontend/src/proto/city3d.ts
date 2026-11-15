/* Prototype only: Velachery in 3D with real building heights (Google Open Buildings 2.5D, extracted by
 * tools/ui/export_open_buildings_heights.py) and the TwinGuard 30 m flood as a 3D water surface
 * (three.js custom layer inside Mapbox GL). Token: VITE_MAPBOX_TOKEN in frontend/.env.local (git-ignored). */
import { utmToLonLat } from '../ui/api/geo';
declare const mapboxgl: any;

mapboxgl.accessToken = (import.meta.env.VITE_MAPBOX_TOKEN as string | undefined)?.trim();
const API = '/api/ai/v3';
const params = new URLSearchParams(location.search);
const CMA = params.get('area') !== 'velachery'; // default: whole CMA (building vector tiles + citywide run)
const RUN = params.get('run') ?? (CMA ? 'evt-20261108T152128Z-59eba744' : 'evt-20261110T042654Z-52149f5f'); // Dec 2015: citywide 120 m | Velachery 30 m
const Q = params.get('q') ?? (CMA ? '' : '&resolution=focus&focus_area=VELACHERY');
const EXAG = Number(params.get('exag') ?? 1);
const light = params.get('light') ?? 'dusk';
let playing = !params.has('shot');

const VIEWS: Record<string, { center: [number, number]; zoom: number; bearing: number; pitch: number }> = CMA ? {
  'Chennai overview': { center: [80.225, 13.035], zoom: 11.6, bearing: -15, pitch: 55 },
  'T. Nagar': { center: [80.2337, 13.0405], zoom: 15.6, bearing: -25, pitch: 70 },
  'Mylapore / Adyar river': { center: [80.2600, 13.0150], zoom: 14.8, bearing: 30, pitch: 68 },
  'Velachery': { center: [80.2196, 12.9786], zoom: 15.4, bearing: 28, pitch: 70 },
  'Anna Nagar': { center: [80.2101, 13.0850], zoom: 15.2, bearing: -15, pitch: 68 },
  'North Chennai / Royapuram': { center: [80.2950, 13.1150], zoom: 14.6, bearing: 20, pitch: 66 },
  'Tambaram': { center: [80.1200, 12.9250], zoom: 14.6, bearing: -30, pitch: 66 },
  'Porur': { center: [80.1570, 13.0380], zoom: 14.8, bearing: 15, pitch: 66 },
} : {
  'Velachery junction': { center: [80.2196, 12.9786], zoom: 16.4, bearing: 28, pitch: 72 },
  'Velachery lake': { center: [80.2240, 12.9905], zoom: 16, bearing: -35, pitch: 70 },
  'Taramani / Phoenix': { center: [80.2290, 12.9905], zoom: 15.6, bearing: 150, pitch: 68 },
  'Area overview': { center: [80.2185, 12.9790], zoom: 14.6, bearing: 20, pitch: 60 },
};
const start = VIEWS[params.get('view') ?? ''] ?? VIEWS['Velachery junction'];

const map = new mapboxgl.Map({
  container: 'map', style: 'mapbox://styles/mapbox/standard', ...start, antialias: true,
  preserveDrawingBuffer: params.has('shot'),
  config: { basemap: { lightPreset: light, show3dObjects: false, showPointOfInterestLabels: true, showTransitLabels: false } },
});
map.addControl(new mapboxgl.NavigationControl({ visualizePitch: true }), 'top-right');
(window as any).__map = map;

const mk = (parent: string, label: string, on: boolean, fn: () => void) => {
  const b = document.createElement('button'); b.textContent = label; if (on) b.classList.add('on');
  b.onclick = () => { document.querySelectorAll(`#${parent} button`).forEach((x) => x.classList.remove('on')); b.classList.add('on'); fn(); };
  document.getElementById(parent)!.appendChild(b);
};
for (const p of ['day', 'dusk', 'night', 'dawn']) mk('presets', p[0].toUpperCase() + p.slice(1), p === light, () => map.setConfigProperty('basemap', 'lightPreset', p));
for (const [n, v] of Object.entries(VIEWS)) mk('views', n, v === start, () => map.flyTo({ ...v, duration: 3000, essential: true }));

const get = (p: string) => fetch(API + p).then((r) => { if (!r.ok) throw new Error(`${r.status} ${p}`); return r.json(); });

/* ---------- water surface (three.js custom layer) ---------- */
type Grid = { origin_x_m: number; origin_y_m: number; cell_size_m: number; rows: number; cols: number };
let grid: Grid; let frames: { valid_time_utc: string; index?: number }[] = [];
const cache = new Map<number, Float32Array>();
// STATIC: the 30 m citywide run exported by tools/ui/export_flood30_static.py (uint16 cm frames); otherwise the /v3 API
const STATIC = CMA && params.get('src') !== 'api';
const SBASE = '/src/proto/generated/flood30';
let wetMask: Uint8Array | null = null;
async function depth(i: number) {
  if (cache.has(i)) return cache.get(i)!;
  let a: Float32Array;
  if (STATIC) {
    const buf = await (await fetch(`${SBASE}/f_${String(frames[i].index).padStart(3, '0')}.bin`)).arrayBuffer();
    const u = new Uint16Array(buf); a = new Float32Array(u.length);
    for (let k = 0; k < u.length; k++) a[k] = u[k] === 65535 ? 0 : u[k] / 100; // 65535 = outside the domain
  } else {
    const d = await get(`/simulations/${RUN}/depth?frame_index=${i}&layer=depth_mean${Q}`);
    a = new Float32Array(d.rows * d.cols);
    d.values.forEach((row: (number | null)[], r: number) => row.forEach((x, c) => { a[r * d.cols + c] = x ?? 0; }));
  }
  if (cache.size > 12) cache.delete(cache.keys().next().value as number);
  cache.set(i, a); return a;
}

async function addWater(THREE: any) {
  if (STATIC) {
    const meta = await (await fetch(`${SBASE}/meta.json`)).json();
    grid = meta.grid; frames = meta.frames;
    wetMask = new Uint8Array(await (await fetch(`${SBASE}/wetmax.bin`)).arrayBuffer());
    (document.getElementById('tag') as HTMLElement).textContent = `Buildings: Google Open Buildings 2.5D heights (CC BY 4.0) · water: TwinGuard 30 m citywide Dec 2015 replay (${meta.run_id}), 3D surface at simulated depth`;
  } else {
    const run = await get(`/simulations/${RUN}`);
    grid = run.grid; frames = run.frames;
  }
  const R = grid.rows, C = grid.cols, cs = grid.cell_size_m;
  const centre = utmToLonLat(grid.origin_x_m + (C * cs) / 2, grid.origin_y_m - (R * cs) / 2);
  const origin = mapboxgl.MercatorCoordinate.fromLngLat(centre, 0);
  const s = origin.meterInMercatorCoordinateUnits();
  const pos = new Float32Array(R * C * 3), dep = new Float32Array(R * C);
  for (let r = 0; r < R; r++) for (let c = 0; c < C; c++) {
    const ll = utmToLonLat(grid.origin_x_m + (c + 0.5) * cs, grid.origin_y_m - (r + 0.5) * cs);
    const m = mapboxgl.MercatorCoordinate.fromLngLat(ll, 0); const i = r * C + c;
    pos[i * 3] = (m.x - origin.x) / s; pos[i * 3 + 1] = -(m.y - origin.y) / s; pos[i * 3 + 2] = 0;
  }
  const idx: number[] = [];
  for (let r = 0; r < R - 1; r++) for (let c = 0; c < C - 1; c++) {
    const a = r * C + c, b = a + 1, d = a + C, e = d + 1;
    if (wetMask && !(wetMask[a] | wetMask[b] | wetMask[d] | wetMask[e])) continue; // never-wet quads: no triangles
    idx.push(a, d, b, b, d, e);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('depth', new THREE.BufferAttribute(dep, 1));
  geo.setIndex(new THREE.BufferAttribute(new Uint32Array(idx), 1));
  const mat = new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, side: THREE.DoubleSide,
    uniforms: { t: { value: 0 }, exag: { value: EXAG } },
    vertexShader: `attribute float depth; uniform float t; uniform float exag; varying float vD; varying vec2 vP;
      void main(){ vD = depth; vP = position.xy; vec3 p = position;
        float wave = 0.06 * sin(p.x * 0.08 + t * 1.7) * sin(p.y * 0.07 - t * 1.3);
        p.z = depth > 0.04 ? depth * exag + wave + 0.3 : -0.5;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0); }`,
    fragmentShader: `uniform float t; varying float vD; varying vec2 vP;
      void main(){ if (vD < 0.04) discard;
        float k = clamp(vD / 1.8, 0.0, 1.0);
        vec3 shallow = vec3(0.30, 0.78, 0.95), deep = vec3(0.04, 0.22, 0.55);
        vec3 col = mix(shallow, deep, k);
        float r1 = sin(vP.x * 0.21 + t * 2.1) * sin(vP.y * 0.19 - t * 1.6);
        float r2 = sin((vP.x + vP.y) * 0.11 - t * 1.1);
        float glint = smoothstep(0.75, 1.0, r1 * 0.6 + r2 * 0.5);
        col += vec3(0.55, 0.75, 0.85) * glint * 0.35;
        float edge = smoothstep(0.04, 0.18, vD);
        gl_FragColor = vec4(col, edge * (0.62 + 0.28 * k)); }`,
  });
  const mesh = new THREE.Mesh(geo, mat);
  const modelT = new THREE.Matrix4().makeTranslation(origin.x, origin.y, origin.z).scale(new THREE.Vector3(s, -s, s));
  let renderer: any, camera: any, scene: any;
  map.addLayer({
    id: 'water3d', type: 'custom', renderingMode: '3d', slot: 'middle',
    onAdd(_m: any, gl: WebGLRenderingContext) {
      camera = new THREE.Camera(); scene = new THREE.Scene(); scene.add(mesh);
      renderer = new THREE.WebGLRenderer({ canvas: map.getCanvas(), context: gl, antialias: true }); renderer.autoClear = false;
    },
    render(_gl: WebGLRenderingContext, matrix: number[]) {
      mat.uniforms.t.value = performance.now() / 1000;
      // far views: depth precision can't separate centimetres of water from the ground -> draw water on top
      const near = map.getZoom() > 13.5;
      if (mat.depthTest !== near) { mat.depthTest = near; mat.needsUpdate = true; }
      camera.projectionMatrix = new THREE.Matrix4().fromArray(matrix).multiply(modelT);
      renderer.resetState(); renderer.render(scene, camera); map.triggerRepaint();
    },
  });
  return (d: Float32Array) => { dep.set(d); geo.attributes.depth.needsUpdate = true; map.triggerRepaint(); };
}

/* ---------- buildings with real heights ---------- */
function addBuildings() {
  if (CMA) map.addSource('ob', { type: 'vector', tiles: [`${location.origin}/src/proto/generated/btiles/{z}/{x}/{y}.pbf`], minzoom: 12, maxzoom: 15 });
  else map.addSource('ob', { type: 'geojson', data: '/src/proto/generated/velachery_buildings.json' });
  map.addLayer({
    id: 'ob-3d', type: 'fill-extrusion', source: 'ob', slot: 'middle', minzoom: 12, ...(CMA ? { 'source-layer': 'buildings' } : {}),
    paint: {
      'fill-extrusion-height': ['*', ['get', 'h'], EXAG],
      'fill-extrusion-base': 0,
      'fill-extrusion-color': ['interpolate', ['linear'], ['get', 'h'], 3, '#b9c3cf', 8, '#cdd5df', 20, '#dfe6ee', 45, '#eef3f9'],
      'fill-extrusion-opacity': 1,
      'fill-extrusion-ambient-occlusion-intensity': 0.35,
      'fill-extrusion-emissive-strength': 0.12,
      'fill-extrusion-vertical-gradient': true,
    },
  });
}

/* ---------- timeline ---------- */
const tl = document.getElementById('tl') as HTMLInputElement, tt = document.getElementById('tt')!, pp = document.getElementById('pp') as HTMLButtonElement;
pp.textContent = playing ? 'Pause' : 'Play';
pp.onclick = () => { playing = !playing; pp.textContent = playing ? 'Pause' : 'Play'; };
let setDepth: (d: Float32Array) => void = () => {};
let frame = 0, seq = 0;
async function setFrame(i: number) {
  const my = ++seq; const d = await depth(i); if (my !== seq) return;
  frame = i; setDepth(d); tl.value = String(i);
  let wet = 0, mx = 0; for (const x of d) { if (x > 0.1) wet++; if (x > mx) mx = x; }
  tt.textContent = `Dec 2015 flood · ${frames[i]?.valid_time_utc?.slice(0, 16).replace('T', ' ')} UTC · ${(wet * grid.cell_size_m ** 2 / 1e6).toFixed(2)} km² flooded · max ${mx.toFixed(2)} m · frame ${i + 1}/${frames.length}`;
  if (i + 1 < frames.length) depth(i + 1);
}
tl.oninput = () => setFrame(+tl.value);

map.on('load', async () => {
  try {
    const THREE = await import(/* @vite-ignore */ 'https://unpkg.com/three@0.160.0/build/three.module.js');
    addBuildings();
    setDepth = await addWater(THREE);
    tl.max = String(frames.length - 1);
    let f0 = Number(params.get('frame') ?? -1);
    if (f0 < 0) { // default: the frame with the largest flooded area
      let best = 0, bestA = -1;
      for (const i of [0, 8, 16, 24, 32, 40, frames.length - 1]) { const d = await depth(i); let a = 0; for (const x of d) if (x > 0.1) a++; if (a > bestA) { bestA = a; best = i; } }
      f0 = best;
    }
    await setFrame(f0);
    let last = performance.now();
    const loop = (t: number) => { if (playing && t - last > 700) { last = t; setFrame((frame + 1) % frames.length); } requestAnimationFrame(loop); };
    requestAnimationFrame(loop);
    (window as any).__ready = true;
  } catch (e: any) { tt.textContent = `failed: ${e.message}`; console.error(e); }
});
map.on('idle', () => { (window as any).__idle = true; });
