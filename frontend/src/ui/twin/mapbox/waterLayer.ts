/**
 * B60 · 3D flood water for the Mapbox twin: a three.js custom layer that streams the run's B59 depth tiles
 * (/v3/simulations/{id}/tiles index + depth-tiles/{level}/{ty}/{tx}, TGV3 uint16 mm) for the tiles in view, at a level
 * matched to the zoom (level 0 = the run's own cells, each level doubles the cell size). Each tile is a 256 x 256
 * lattice of cell centres; only quads that touch wet cells are drawn. The water sits on the flat basemap at
 * depth + 0.3 m with animated ripples; colour runs shallow cyan -> deep blue, capped at 3 m (A31; the tooltip keeps the
 * true value). A31 display mask (pipelines/a25_hires/A31_DEEP_CELLS.md item 1): water bodies and channels (classes 1, 2)
 * are drawn as river / tank water "level above normal" in a muted teal, not as flood depth; quarries (3) are hidden;
 * DEM artefacts (4) are drawn only from 1 m, hatched ("DEM pit - uncertain").
 */
import * as THREE from 'three';
import mapboxgl from 'mapbox-gl';
import { lonLatToUtm, utmToLonLat } from '../../api/geo';
import { parseTgv3, tgvDepthMetres, type TgvGrid } from './tgv3';

export interface TileLevel { level: number; stride: number; tiles_y: number; tiles_x: number; wet_tiles: [number, number][] }
export interface TileIndex { grid: TgvGrid & { bbox_wgs84?: number[] }; tile_size: number; levels: TileLevel[] }
export interface DisplayMask { grid: TgvGrid; classes: Uint8Array; hide: Set<number> }
export type Quality = 'high' | 'standard' | 'low';

const TILE = 256;
const WET_M = 0.04;
const COLOUR_CAP_M = 3;

/** Per-cell A31 class on a tile (0 = plausible land / no mask). */
interface TileMesh { key: string; level: number; rows: number; cols: number; mesh: THREE.Mesh; geo: THREE.BufferGeometry; depth: Float32Array; kind: Float32Array; cls: Uint8Array; frame: number; used: number }

export class FloodWaterLayer implements mapboxgl.CustomLayerInterface {
  readonly id = 'tg-water';
  readonly type = 'custom' as const;
  readonly renderingMode = '3d' as const;
  private map: mapboxgl.Map | null = null;
  private renderer: THREE.WebGLRenderer | null = null;
  private camera = new THREE.Camera();
  private scene = new THREE.Scene();
  private material: THREE.ShaderMaterial;
  private modelT = new THREE.Matrix4();
  private origin: mapboxgl.MercatorCoordinate | null = null;
  private scale = 1;
  private run: string | null = null;
  private frame = 0;
  private indexes = new Map<number, Promise<TileIndex | null>>();
  private tiles = new Map<string, Promise<Float32Array | null>>();
  private meshes = new Map<string, TileMesh>();
  private mask: DisplayMask | null = null;
  private seq = 0;
  private visible = true;
  private animate: boolean;
  private quality: Quality;
  private api: string;
  /** Called after the tiles for a frame are on screen (e2e / status). */
  onDrawn: ((info: { frame: number; level: number; tiles: number; wetCells: number }) => void) | null = null;

  constructor(opts: { api?: string; quality?: Quality } = {}) {
    this.api = opts.api ?? '/api/ai/v3';
    this.quality = opts.quality ?? 'high';
    this.animate = this.quality === 'high';
    this.material = new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, side: THREE.DoubleSide,
      uniforms: { t: { value: 0 }, cap: { value: COLOUR_CAP_M } },
      vertexShader: `attribute float depth; attribute float kind; uniform float t; varying float vD; varying float vK; varying vec2 vP;
        void main() { vD = depth; vK = kind; vP = position.xy; vec3 p = position;
          float wave = 0.05 * sin(p.x * 0.08 + t * 1.7) * sin(p.y * 0.07 - t * 1.3);
          p.z = depth > ${WET_M.toFixed(2)} ? depth + wave + 0.3 : -0.5;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0); }`,
      fragmentShader: `uniform float t; uniform float cap; varying float vD; varying float vK; varying vec2 vP;
        void main() { if (vD < ${WET_M.toFixed(2)}) discard;
          float k = clamp(vD / cap, 0.0, 1.0);
          vec3 shallow = vec3(0.32, 0.80, 0.96), deep = vec3(0.03, 0.20, 0.58);
          vec3 col = mix(shallow, deep, sqrt(k));
          // A31: river / tank water (level above normal) in a muted teal; DEM pits hatched
          if (vK > 0.5 && vK < 1.5) col = mix(vec3(0.20, 0.42, 0.46), vec3(0.10, 0.28, 0.34), k);
          if (vK > 1.5) col = mix(col, vec3(0.95, 0.75, 0.30), 0.55 * step(0.5, fract((vP.x + vP.y) * 0.035)));
          float r1 = sin(vP.x * 0.21 + t * 2.1) * sin(vP.y * 0.19 - t * 1.6);
          float r2 = sin((vP.x + vP.y) * 0.11 - t * 1.1);
          col += vec3(0.55, 0.75, 0.85) * smoothstep(0.75, 1.0, r1 * 0.6 + r2 * 0.5) * 0.3;
          float edge = smoothstep(${WET_M.toFixed(2)}, 0.18, vD);
          gl_FragColor = vec4(col, edge * (0.62 + 0.3 * k)); }`,
    });
  }

  /* ---------- Mapbox custom layer ---------- */
  onAdd(map: mapboxgl.Map, gl: WebGL2RenderingContext) {
    this.map = map;
    this.renderer = new THREE.WebGLRenderer({ canvas: map.getCanvas(), context: gl, antialias: true });
    this.renderer.autoClear = false;
    map.on('moveend', this.refresh);
  }
  onRemove() { this.map?.off('moveend', this.refresh); this.renderer?.dispose(); this.renderer = null; this.map = null; }
  render(_gl: WebGL2RenderingContext, matrix: number[]) {
    if (!this.renderer || !this.map || !this.origin || !this.visible) return;
    this.material.uniforms.t.value = performance.now() / 1000;
    // far views: depth precision cannot separate centimetres of water from the ground, so draw the water on top
    const near = this.map.getZoom() > 13.5;
    if (this.material.depthTest !== near) { this.material.depthTest = near; this.material.needsUpdate = true; }
    this.camera.projectionMatrix = new THREE.Matrix4().fromArray(matrix).multiply(this.modelT);
    this.renderer.resetState();
    this.renderer.render(this.scene, this.camera);
    if (this.animate) this.map.triggerRepaint();
  }

  /* ---------- state ---------- */
  setVisible(v: boolean) { this.visible = v; this.map?.triggerRepaint(); }
  /** Mask for the current run (ignored when `forRun` is no longer the run on screen). */
  setMask(m: DisplayMask | null, forRun?: string) {
    if (forRun && forRun !== this.run) return;
    if (m === this.mask) return;
    this.mask = m;
    for (const t of this.meshes.values()) { t.cls = this.classesFor(t.key); t.frame = -1; }
    this.refresh();
  }
  setRun(runId: string | null, grid: TgvGrid | null) {
    if (runId === this.run) return;
    this.run = runId;
    this.mask = null; // each run gets its own grid's mask (set by the caller)
    this.indexes.clear(); this.tiles.clear();
    for (const t of this.meshes.values()) { this.scene.remove(t.mesh); t.geo.dispose(); }
    this.meshes.clear();
    this.origin = null;
    if (!runId || !grid) { this.map?.triggerRepaint(); return; }
    const centre = utmToLonLat(grid.origin_x_m + (grid.cols * grid.cell_size_m) / 2, grid.origin_y_m - (grid.rows * grid.cell_size_m) / 2);
    this.origin = mapboxgl.MercatorCoordinate.fromLngLat(centre, 0);
    this.scale = this.origin.meterInMercatorCoordinateUnits();
    this.modelT = new THREE.Matrix4().makeTranslation(this.origin.x, this.origin.y, this.origin.z).scale(new THREE.Vector3(this.scale, -this.scale, this.scale));
    this.refresh();
  }
  setFrame(i: number) { if (i === this.frame) return; this.frame = i; this.refresh(); }
  /** Prefetch a frame's tiles for the current view (playback). */
  prefetch(i: number) { void this.plan(i).then((p) => p && p.keys.forEach(([l, ty, tx]) => void this.tile(l, ty, tx, i))); }

  /* ---------- streaming ---------- */
  private index(i: number): Promise<TileIndex | null> {
    const run = this.run;
    let p = this.indexes.get(i);
    if (!p) {
      p = fetch(`${this.api}/simulations/${run}/tiles?frame_index=${i}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
      this.indexes.set(i, p);
      if (this.indexes.size > 24) this.indexes.delete(this.indexes.keys().next().value as number);
    }
    return p;
  }
  private tile(level: number, ty: number, tx: number, i: number): Promise<Float32Array | null> {
    const key = `${level}/${ty}/${tx}@${i}`;
    let p = this.tiles.get(key);
    if (!p) {
      p = fetch(`${this.api}/simulations/${this.run}/depth-tiles/${level}/${ty}/${tx}?frame_index=${i}`)
        .then(async (r) => { if (r.status === 204 || !r.ok) return null; const f = parseTgv3(await r.arrayBuffer()); this.ensureMesh(level, ty, tx, f.header.grid); return tgvDepthMetres(f); })
        .catch(() => null);
      this.tiles.set(key, p);
      if (this.tiles.size > 220) this.tiles.delete(this.tiles.keys().next().value as string);
    }
    return p;
  }
  /** Level and visible wet tiles for the current camera. */
  private async plan(i: number): Promise<{ level: number; keys: [number, number, number][] } | null> {
    const map = this.map;
    if (!map || !this.run) return null;
    const idx = await this.index(i);
    if (!idx || !idx.levels.length) return null;
    const g = idx.grid;
    const lat = map.getCenter().lat;
    const mpp = (78271.517 * Math.cos((lat * Math.PI) / 180)) / 2 ** map.getZoom();
    const target = mpp * (this.quality === 'high' ? 2 : this.quality === 'standard' ? 3 : 4);
    const maxL = Math.max(...idx.levels.map((l) => l.level));
    let level = Math.min(maxL, Math.max(0, Math.ceil(Math.log2(Math.max(1, target / g.cell_size_m)))));
    const b = map.getBounds();
    if (!b) return null;
    const corners = [[b.getWest(), b.getSouth()], [b.getWest(), b.getNorth()], [b.getEast(), b.getSouth()], [b.getEast(), b.getNorth()]].map(([x, y]) => lonLatToUtm(x, y));
    const minE = Math.min(...corners.map((c) => c[0])); const maxE = Math.max(...corners.map((c) => c[0]));
    const minN = Math.min(...corners.map((c) => c[1])); const maxN = Math.max(...corners.map((c) => c[1]));
    const cap = this.quality === 'high' ? 12 : 8;
    for (;;) {
      const lv = idx.levels.find((l) => l.level === level);
      if (!lv) return null;
      const span = TILE * lv.stride * g.cell_size_m;
      const tx0 = Math.floor((minE - g.origin_x_m) / span); const tx1 = Math.floor((maxE - g.origin_x_m) / span);
      const ty0 = Math.floor((g.origin_y_m - maxN) / span); const ty1 = Math.floor((g.origin_y_m - minN) / span);
      const keys = lv.wet_tiles.filter(([ty, tx]) => ty >= ty0 && ty <= ty1 && tx >= tx0 && tx <= tx1).map(([ty, tx]) => [level, ty, tx] as [number, number, number]);
      if (keys.length <= cap || level >= maxL) return { level, keys };
      level += 1;
    }
  }
  private refresh = () => {
    const my = ++this.seq;
    const i = this.frame;
    void this.plan(i).then(async (p) => {
      if (!p || my !== this.seq) return;
      const data = await Promise.all(p.keys.map(([l, ty, tx]) => this.tile(l, ty, tx, i)));
      if (my !== this.seq) return;
      const want = new Set(p.keys.map(([l, ty, tx]) => `${l}/${ty}/${tx}`));
      let wetCells = 0;
      p.keys.forEach(([l, ty, tx], k) => {
        const t = this.meshes.get(`${l}/${ty}/${tx}`);
        const d = data[k];
        if (!t) return;
        if (t.frame !== i) { this.apply(t, d); t.frame = i; }
        t.used = performance.now();
        for (let q = 0; q < t.depth.length; q += 1) if (t.depth[q] > 0.1 && t.kind[q] === 0) wetCells += 1;
      });
      for (const t of this.meshes.values()) t.mesh.visible = want.has(t.key) && t.frame === i;
      this.evict(want);
      this.map?.triggerRepaint();
      this.onDrawn?.({ frame: i, level: p.level, tiles: p.keys.length, wetCells });
    });
  };
  private evict(keep: Set<string>) {
    if (this.meshes.size <= 40) return;
    const old = [...this.meshes.values()].filter((t) => !keep.has(t.key)).sort((a, b) => a.used - b.used);
    for (const t of old.slice(0, this.meshes.size - 40)) { this.scene.remove(t.mesh); t.geo.dispose(); this.meshes.delete(t.key); }
  }

  /* ---------- meshes ---------- */
  private ensureMesh(level: number, ty: number, tx: number, g: TgvGrid) {
    const key = `${level}/${ty}/${tx}`;
    if (this.meshes.has(key) || !this.origin) return;
    const R = g.rows; const C = g.cols; const cs = g.cell_size_m;
    // cell-centre lattice: bilinear between the four corner centres in mercator metres (UTM -> mercator is near-affine over a tile)
    const corner = (c: number, r: number) => {
      const m = mapboxgl.MercatorCoordinate.fromLngLat(utmToLonLat(g.origin_x_m + (c + 0.5) * cs, g.origin_y_m - (r + 0.5) * cs), 0);
      return [(m.x - this.origin!.x) / this.scale, -(m.y - this.origin!.y) / this.scale];
    };
    const p00 = corner(0, 0); const p10 = corner(C - 1, 0); const p01 = corner(0, R - 1); const p11 = corner(C - 1, R - 1);
    const pos = new Float32Array(R * C * 3);
    for (let r = 0; r < R; r += 1) {
      const v = R > 1 ? r / (R - 1) : 0;
      for (let c = 0; c < C; c += 1) {
        const u = C > 1 ? c / (C - 1) : 0; const i = (r * C + c) * 3;
        pos[i] = (1 - u) * (1 - v) * p00[0] + u * (1 - v) * p10[0] + (1 - u) * v * p01[0] + u * v * p11[0];
        pos[i + 1] = (1 - u) * (1 - v) * p00[1] + u * (1 - v) * p10[1] + (1 - u) * v * p01[1] + u * v * p11[1];
      }
    }
    const depth = new Float32Array(R * C);
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    geo.setAttribute('depth', new THREE.BufferAttribute(depth, 1));
    const kind = new Float32Array(R * C);
    geo.setAttribute('kind', new THREE.BufferAttribute(kind, 1));
    geo.setIndex(new THREE.BufferAttribute(new Uint16Array(0), 1));
    geo.boundingSphere = new THREE.Sphere(new THREE.Vector3((p00[0] + p11[0]) / 2, (p00[1] + p11[1]) / 2, 0), Math.hypot(p11[0] - p00[0], p11[1] - p00[1]));
    const mesh = new THREE.Mesh(geo, this.material);
    mesh.frustumCulled = false;
    mesh.visible = false;
    this.scene.add(mesh);
    const t: TileMesh = { key, level, rows: R, cols: C, mesh, geo, depth, kind, cls: new Uint8Array(0), frame: -1, used: performance.now() };
    (t as TileMesh & { grid: TgvGrid }).grid = g;
    t.cls = this.classesFor(key, g);
    this.meshes.set(key, t);
  }
  /** Per tile cell: the A31 display-mask class at the cell centre (0 when unmasked or no mask). */
  private classesFor(key: string, grid?: TgvGrid): Uint8Array {
    const g = grid ?? (this.meshes.get(key) as (TileMesh & { grid?: TgvGrid }) | undefined)?.grid;
    const m = this.mask;
    if (!g || !m) return new Uint8Array(0);
    const out = new Uint8Array(g.rows * g.cols);
    const mg = m.grid;
    for (let r = 0; r < g.rows; r += 1) {
      const y = g.origin_y_m - (r + 0.5) * g.cell_size_m;
      const mr = Math.floor((mg.origin_y_m - y) / mg.cell_size_m);
      if (mr < 0 || mr >= mg.rows) continue;
      for (let c = 0; c < g.cols; c += 1) {
        const x = g.origin_x_m + (c + 0.5) * g.cell_size_m;
        const mc = Math.floor((x - mg.origin_x_m) / mg.cell_size_m);
        if (mc < 0 || mc >= mg.cols) continue;
        const k = m.classes[mr * mg.cols + mc];
        if (k !== 255) out[r * g.cols + c] = k;
      }
    }
    return out;
  }
  private apply(t: TileMesh, d: Float32Array | null) {
    // edge tiles are narrower / shorter than TILE: index with the tile's own lattice
    const n = t.depth.length;
    const C = t.cols; const R = t.rows;
    if (!d) { t.depth.fill(0); t.kind.fill(0); }
    else for (let i = 0; i < n; i += 1) {
      const k = t.cls.length ? t.cls[i] : 0;
      let v = d[i];
      if (k === 3) v = 0; // quarry: hidden
      else if (k === 4 && v < 1) v = 0; // DEM artefact: only from 1 m, hatched
      t.depth[i] = v;
      t.kind[i] = k === 1 || k === 2 ? 1 : k === 4 ? 2 : 0;
    }
    (t.geo.attributes.kind as THREE.BufferAttribute).needsUpdate = true;
    const idx: number[] = [];
    if (d) for (let r = 0; r < R - 1; r += 1) for (let c = 0; c < C - 1; c += 1) {
      const a = r * C + c; const b = a + 1; const e = a + C; const f = e + 1;
      if (t.depth[a] > WET_M || t.depth[b] > WET_M || t.depth[e] > WET_M || t.depth[f] > WET_M) idx.push(a, e, b, b, e, f);
    }
    t.geo.setIndex(new THREE.BufferAttribute(new Uint16Array(idx), 1));
    (t.geo.attributes.depth as THREE.BufferAttribute).needsUpdate = true;
  }
}

/**
 * Load the display mask of a 30 m grid version (contract 3c57c2f): B61's /v3/static/display-mask.bin?cell_m=30&grid_version=
 * (v1 = A31, v2 = A32); for v1 the static A31 export (tools/ui/export_display_mask.py) is the fallback until B61 is
 * mounted. A v2 run never borrows the v1 mask (different, pit-filled grid).
 */
export async function loadDisplayMask(version: 'v1' | 'v2' = 'v1', api = '/api/ai/v3'): Promise<DisplayMask | null> {
  const urls = [`${api}/static/display-mask.bin?cell_m=30&grid_version=${version}`, ...(version === 'v1' ? ['/tiles/a31_display_mask.bin'] : [])];
  for (const url of urls) {
    try {
      const r = await fetch(url);
      if (!r.ok) continue;
      const buf = await r.arrayBuffer();
      const f = parseTgv3(buf);
      if (f.kind !== 3) continue;
      const hv = (f.header as { grid_version?: string }).grid_version;
      if (hv && hv !== version) continue; // an endpoint that ignores grid_version must not hand v1 classes to a v2 grid
      const g = f.header.grid;
      return { grid: g, classes: new Uint8Array(buf, f.offset, g.rows * g.cols), hide: new Set(f.header.hide_classes ?? [1, 2, 3, 4]) };
    } catch { /* try the next source */ }
  }
  return null;
}
