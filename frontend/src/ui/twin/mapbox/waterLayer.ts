/**
 * B60 · 3D flood water for the Mapbox twin: a three.js custom layer that streams the run's B59 depth tiles
 * (/v3/simulations/{id}/tiles index + depth-tiles/{level}/{ty}/{tx}, TGV3 uint16 mm) for the tiles in view, at a level
 * matched to the zoom (level 0 = the run's own cells, each level doubles the cell size). Each tile is a 256 x 256
 * lattice of cell centres; only quads that touch wet cells are drawn. The water sits on the flat basemap at
 * depth + 0.3 m with animated ripples; colour runs shallow cyan -> deep blue, capped at 3 m (A31; the tooltip keeps the
 * true value). A31 display mask (pipelines/a25_hires/A31_DEEP_CELLS.md item 1): water bodies and channels (classes 1, 2)
 * are drawn as river / tank water "level above normal" in a muted teal, not as flood depth; quarries (3) are hidden;
 * DEM artefacts (4) are drawn only from 1 m, hatched ("DEM pit - uncertain").
 * B64: flow particles (short streaks advected through the modelled u, v of the B59 flow tiles) from zoom 12.5, and
 * depthAt() so the map can colour flooded buildings by the water around them.
 */
import * as THREE from 'three';
import mapboxgl from 'mapbox-gl';
import { lonLatToUtm, utmToLonLat } from '../../api/geo';
import { parseTgv3, tgvDepthMetres, tgvFlow, type TgvGrid } from './tgv3';
import { LOD, type Quality } from './quality';

export interface TileLevel { level: number; stride: number; tiles_y: number; tiles_x: number; wet_tiles: [number, number][] }
export interface TileIndex { grid: TgvGrid & { bbox_wgs84?: number[] }; tile_size: number; levels: TileLevel[] }
export interface DisplayMask { grid: TgvGrid; classes: Uint8Array; hide: Set<number> }
export type { Quality } from './quality';

const TILE = 256;
const WET_M = 0.04;
const COLOUR_CAP_M = 3;

/** Per-cell A31 class on a tile (0 = plausible land / no mask). */
interface TileMesh { key: string; level: number; rows: number; cols: number; grid: TgvGrid; corners: number[][]; u: Float32Array | null; v: Float32Array | null; flowFrame: number; seeds: Int32Array; mesh: THREE.Mesh; geo: THREE.BufferGeometry; depth: Float32Array; kind: Float32Array; cls: Uint8Array; frame: number; used: number }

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
  private quality: Quality;
  private api: string;
  /* flow particles */
  private particles: { n: number; tile: Int32Array; fr: Float32Array; fc: Float32Array; age: Uint16Array; pos: Float32Array; geo: THREE.BufferGeometry; lines: THREE.LineSegments; mat: THREE.LineBasicMaterial } | null = null;
  private particlesOn = true;
  private active: TileMesh[] = [];
  private flows = new Map<string, Promise<{ u: Float32Array; v: Float32Array } | null>>();
  private lastT = 0;
  /** Called after the tiles for a frame are on screen (e2e / status). */
  onDrawn: ((info: { frame: number; level: number; tiles: number; wetCells: number }) => void) | null = null;

  constructor(opts: { api?: string; quality?: Quality } = {}) {
    this.api = opts.api ?? '/api/ai/v3';
    this.quality = opts.quality ?? 'high';
    this.material = new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, side: THREE.DoubleSide,
      uniforms: { t: { value: 0 }, cap: { value: COLOUR_CAP_M }, hq: { value: 1 } },
      vertexShader: `attribute float depth; attribute float kind; uniform float t; uniform float hq; varying float vD; varying float vK; varying vec2 vP;
        void main() { vD = depth; vK = kind; vP = position.xy; vec3 p = position;
          float wave = hq > 0.5 ? 0.05 * sin(p.x * 0.08 + t * 1.7) * sin(p.y * 0.07 - t * 1.3) : 0.0;
          p.z = depth > ${WET_M.toFixed(2)} ? depth + wave + 0.3 : -0.5;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0); }`,
      fragmentShader: `uniform float t; uniform float cap; uniform float hq; varying float vD; varying float vK; varying vec2 vP;
        void main() { if (vD < ${WET_M.toFixed(2)}) discard;
          float k = clamp(vD / cap, 0.0, 1.0);
          vec3 shallow = vec3(0.38, 0.88, 1.00), deep = vec3(0.06, 0.32, 0.86);
          vec3 col = mix(shallow, deep, sqrt(k));
          // A31: river / tank water (level above normal) in a muted teal; DEM pits hatched
          if (vK > 0.5 && vK < 1.5) col = mix(vec3(0.20, 0.42, 0.46), vec3(0.10, 0.28, 0.34), k);
          if (vK > 1.5) col = mix(col, vec3(0.95, 0.75, 0.30), 0.55 * step(0.5, fract((vP.x + vP.y) * 0.035)));
          if (hq > 0.5) {
          float r1 = sin(vP.x * 0.21 + t * 2.1) * sin(vP.y * 0.19 - t * 1.6);
          float r2 = sin((vP.x + vP.y) * 0.11 - t * 1.1);
          col += vec3(0.55, 0.75, 0.85) * smoothstep(0.75, 1.0, r1 * 0.6 + r2 * 0.5) * 0.3;
          }
          float edge = smoothstep(${WET_M.toFixed(2)}, 0.18, vD);
          gl_FragColor = vec4(col * 1.08, edge * (0.8 + 0.18 * k)); }`,
    });
  }

  /** B70: apply a performance tier live (animation rate, ripples, particles, level of detail, cache sizes). */
  setQuality(q: Quality) {
    this.quality = q;
    const L = LOD[q];
    this.animateFps = L.animateFps;
    this.material.uniforms.hq.value = L.ripples ? 1 : 0;
    if (this.particles && this.particles.n !== L.particles) { this.scene.remove(this.particles.lines); this.particles.geo.dispose(); this.particles.mat.dispose(); this.particles = null; }
    if (!this.particles && L.particles > 0) {
      const n = L.particles;
      const pos = new Float32Array(n * 6);
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
      const mat = new THREE.LineBasicMaterial({ color: 0xe6fbff, transparent: true, opacity: 0.85, depthWrite: false });
      const lines = new THREE.LineSegments(geo, mat);
      lines.frustumCulled = false;
      lines.renderOrder = 2;
      this.scene.add(lines);
      this.particles = { n, tile: new Int32Array(n).fill(-1), fr: new Float32Array(n), fc: new Float32Array(n), age: new Uint16Array(n), pos, geo, lines, mat };
    }
    this.evict(new Set([...this.meshes.values()].filter((t) => t.mesh.visible).map((t) => t.key)));
    this.refresh();
  }
  private animateFps = 60;
  private repaintTimer = 0;
  /** Throttled animation: next repaint after 1/fps s (no continuous 144 Hz repaint; none on the Low tier or when hidden). */
  private scheduleRepaint() {
    if (!this.animateFps || this.repaintTimer || !this.map || document.visibilityState !== 'visible') return;
    this.repaintTimer = window.setTimeout(() => { this.repaintTimer = 0; this.map?.triggerRepaint(); }, 1000 / this.animateFps);
  }

  /* ---------- Mapbox custom layer ---------- */
  onAdd(map: mapboxgl.Map, gl: WebGL2RenderingContext) {
    this.map = map;
    this.setQuality(this.quality);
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
    const pt = this.particles;
    if (pt) {
      const on = this.particlesOn && this.map.getZoom() >= 12.5 && this.active.some((t) => t.u);
      pt.lines.visible = on;
      if (on) { if (pt.mat.depthTest !== near) { pt.mat.depthTest = near; pt.mat.needsUpdate = true; } this.stepParticles(); }
    }
    this.camera.projectionMatrix = new THREE.Matrix4().fromArray(matrix).multiply(this.modelT);
    this.renderer.resetState();
    this.renderer.render(this.scene, this.camera);
    this.scheduleRepaint();
  }

  /* ---------- state ---------- */
  setVisible(v: boolean) { this.visible = v; this.map?.triggerRepaint(); }
  /** Flow particles on/off (they also need zoom >= 12.5 and a run with flow output). */
  setParticles(on: boolean) { this.particlesOn = on; if (on) this.refresh(); this.map?.triggerRepaint(); }
  /** Test / inspector probe: drawn depth, draw kind (0 flood, 1 river / tank water, 2 hatched DEM pit) and mask class at a point. */
  probe(lon: number, lat: number): { depth: number; kind: number; cls: number; level: number } | null {
    const [x, y] = lonLatToUtm(lon, lat);
    let out: { depth: number; kind: number; cls: number; level: number } | null = null;
    for (const t of this.active) {
      const g = t.grid;
      const c = Math.floor((x - g.origin_x_m) / g.cell_size_m); const r = Math.floor((g.origin_y_m - y) / g.cell_size_m);
      if (r < 0 || c < 0 || r >= t.rows || c >= t.cols || (out && t.level >= out.level)) continue;
      const i = r * t.cols + c;
      out = { depth: t.depth[i], kind: t.kind[i], cls: t.cls.length ? t.cls[i] : 0, level: t.level };
    }
    return out;
  }
  /** Colour cap of the depth ramp (m). */
  get colourCap(): number { return this.material.uniforms.cap.value as number; }
  /** Particles currently placed on water (0 when hidden). */
  particleCount(): number { const pt = this.particles; if (!pt || !pt.lines.visible) return 0; let n = 0; for (let k = 0; k < pt.n; k += 1) if (pt.tile[k] >= 0) n += 1; return n; }
  /** Simulated depth (m) drawn at a point in the current frame, null outside the drawn tiles; A31 water bodies / channels excluded. */
  depthAt(lon: number, lat: number): number | null {
    if (!this.active.length) return null;
    const [x, y] = lonLatToUtm(lon, lat);
    let best: number | null = null; let bestLevel = Infinity;
    for (const t of this.active) {
      const g = t.grid;
      const c = Math.floor((x - g.origin_x_m) / g.cell_size_m); const r = Math.floor((g.origin_y_m - y) / g.cell_size_m);
      if (r < 0 || c < 0 || r >= t.rows || c >= t.cols || t.level >= bestLevel) continue;
      const i = r * t.cols + c;
      best = t.kind[i] === 0 ? t.depth[i] : 0; bestLevel = t.level;
    }
    return best;
  }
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
    this.indexes.clear(); this.tiles.clear(); this.flows.clear(); this.active = [];
    if (this.particles) this.particles.tile.fill(-1);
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
      // a failed request (network blip, 5xx) is not cached: the next refresh asks again
      p = fetch(`${this.api}/simulations/${run}/tiles?frame_index=${i}`).then((r) => { if (r.ok) return r.json(); if (r.status >= 500) throw new Error(String(r.status)); return null; })
        .catch(() => { this.indexes.delete(i); return null; });
      this.indexes.set(i, p);
      if (this.indexes.size > 24) this.indexes.delete(this.indexes.keys().next().value as number);
    }
    return p;
  }
  private tile(level: number, ty: number, tx: number, i: number): Promise<Float32Array | null> {
    const key = `${level}/${ty}/${tx}@${i}`;
    let p = this.tiles.get(key);
    if (!p) {
      p = decodeTile(`${this.api}/simulations/${this.run}/depth-tiles/${level}/${ty}/${tx}?frame_index=${i}`, 'depth')
        .then((r) => { if (r.status === 204 || (r.status !== 200 && r.status > 0 && r.status < 500)) return null; if (r.status !== 200 || !r.depth || !r.grid) throw new Error(String(r.status)); this.ensureMesh(level, ty, tx, r.grid); return r.depth; })
        .catch(() => { this.tiles.delete(key); return null; });
      this.tiles.set(key, p);
      if (this.tiles.size > LOD[this.quality].cacheTiles) this.tiles.delete(this.tiles.keys().next().value as string);
    }
    return p;
  }
  private flowTile(level: number, ty: number, tx: number, i: number): Promise<{ u: Float32Array; v: Float32Array } | null> {
    const key = `${level}/${ty}/${tx}@${i}`;
    let p = this.flows.get(key);
    if (!p) {
      p = decodeTile(`${this.api}/simulations/${this.run}/flow-tiles/${level}/${ty}/${tx}?frame_index=${i}`, 'flow')
        .then((r) => { if (r.status === 204 || (r.status !== 200 && r.status > 0 && r.status < 500)) return null; if (r.status !== 200 || !r.u || !r.v) throw new Error(String(r.status)); return { u: r.u, v: r.v }; })
        .catch(() => { this.flows.delete(key); return null; });
      this.flows.set(key, p);
      if (this.flows.size > Math.max(12, LOD[this.quality].cacheTiles / 4)) this.flows.delete(this.flows.keys().next().value as string);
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
    const target = mpp * LOD[this.quality].waterCellPx;
    const maxL = Math.max(...idx.levels.map((l) => l.level));
    let level = Math.min(maxL, Math.max(0, Math.ceil(Math.log2(Math.max(1, target / g.cell_size_m)))));
    const b = map.getBounds();
    if (!b) return null;
    const corners = [[b.getWest(), b.getSouth()], [b.getWest(), b.getNorth()], [b.getEast(), b.getSouth()], [b.getEast(), b.getNorth()]].map(([x, y]) => lonLatToUtm(x, y));
    const minE = Math.min(...corners.map((c) => c[0])); const maxE = Math.max(...corners.map((c) => c[0]));
    const minN = Math.min(...corners.map((c) => c[1])); const maxN = Math.max(...corners.map((c) => c[1]));
    const cap = LOD[this.quality].waterTiles;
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
      // the frame's tile index failed (not cached): try again shortly
      if (!p && my === this.seq && this.run && !this.indexes.has(i)) { window.setTimeout(() => { if (my === this.seq) this.refresh(); }, 2000); return; }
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
      this.active = [...this.meshes.values()].filter((t) => t.mesh.visible);
      this.evict(want);
      // flow for the particles (district / street zoom only)
      if (this.particles && this.particlesOn && this.map && this.map.getZoom() >= 12.5) {
        const flows = await Promise.all(p.keys.map(([l, ty, tx]) => this.flowTile(l, ty, tx, i)));
        if (my !== this.seq) return;
        p.keys.forEach(([l, ty, tx], k) => {
          const t = this.meshes.get(`${l}/${ty}/${tx}`);
          if (!t || t.flowFrame === i) return;
          const f = flows[k];
          t.u = f?.u ?? null; t.v = f?.v ?? null; t.flowFrame = i;
          const seeds: number[] = [];
          if (t.u && t.v) for (let q = 0; q < t.depth.length; q += 1) if (t.depth[q] > 0.15 && t.kind[q] === 0 && Math.hypot(t.u[q], t.v[q]) > 0.03) seeds.push(q);
          t.seeds = Int32Array.from(seeds);
        });
        this.particles.tile.fill(-1);
      }
      this.map?.triggerRepaint();
      this.onDrawn?.({ frame: i, level: p.level, tiles: p.keys.length, wetCells });
    });
  };
  private evict(keep: Set<string>) {
    const max = LOD[this.quality].cacheMeshes;
    if (this.meshes.size <= max) return;
    const old = [...this.meshes.values()].filter((t) => !keep.has(t.key)).sort((a, b) => a.used - b.used);
    for (const t of old.slice(0, this.meshes.size - max)) { this.scene.remove(t.mesh); t.geo.dispose(); this.meshes.delete(t.key); }
  }

  /* ---------- flow particles ---------- */
  /** Advect the particles one step through the modelled velocity (x40 speed so slow sheet flow reads), respawning in
   *  wet, moving cells; each particle is drawn as a short streak along its velocity. */
  private stepParticles() {
    const pt = this.particles!;
    const now = performance.now();
    const dt = Math.min(0.05, this.lastT ? (now - this.lastT) / 1000 : 0.016);
    this.lastT = now;
    const tiles = this.active.filter((t) => t.u && t.seeds.length);
    const K = 40; const TAIL = 24;
    for (let k = 0; k < pt.n; k += 1) {
      let t = pt.tile[k] >= 0 ? this.active[pt.tile[k]] : undefined;
      let ok = !!t && !!t.u && pt.age[k] < 160;
      if (ok && t) {
        const r = Math.round(pt.fr[k]); const c = Math.round(pt.fc[k]);
        if (r < 0 || c < 0 || r >= t.rows || c >= t.cols) ok = false;
        else {
          const i = r * t.cols + c; const u = t.u![i]; const v = t.v![i];
          if (!(t.depth[i] > 0.1) || !(Math.abs(u) + Math.abs(v) > 0.01)) ok = false;
          else { pt.fc[k] += (u * dt * K) / t.grid.cell_size_m; pt.fr[k] -= (v * dt * K) / t.grid.cell_size_m; pt.age[k] += 1; }
        }
      }
      if (!ok) {
        if (!tiles.length) { pt.tile[k] = -1; pt.pos.fill(0, k * 6, k * 6 + 6); continue; }
        t = tiles[(Math.random() * tiles.length) | 0];
        const q = t.seeds[(Math.random() * t.seeds.length) | 0];
        pt.tile[k] = this.active.indexOf(t);
        pt.fr[k] = Math.floor(q / t.cols) + Math.random() - 0.5; pt.fc[k] = (q % t.cols) + Math.random() - 0.5;
        pt.age[k] = (Math.random() * 120) | 0;
      }
      t = this.active[pt.tile[k]];
      const R = t.rows; const C = t.cols;
      const uu = C > 1 ? Math.min(1, Math.max(0, pt.fc[k] / (C - 1))) : 0; const vv = R > 1 ? Math.min(1, Math.max(0, pt.fr[k] / (R - 1))) : 0;
      const [a, b, c2, d] = t.corners;
      const x = (1 - uu) * (1 - vv) * a[0] + uu * (1 - vv) * b[0] + (1 - uu) * vv * c2[0] + uu * vv * d[0];
      const y = (1 - uu) * (1 - vv) * a[1] + uu * (1 - vv) * b[1] + (1 - uu) * vv * c2[1] + uu * vv * d[1];
      const i = Math.round(pt.fr[k]) * C + Math.round(pt.fc[k]);
      const u = t.u?.[i] ?? 0; const v = t.v?.[i] ?? 0; const sp = Math.hypot(u, v) || 1;
      const z = (t.depth[i] || 0) + 0.38; const tl = TAIL * Math.min(1, Math.sqrt(sp));
      const o = k * 6;
      pt.pos[o] = x; pt.pos[o + 1] = y; pt.pos[o + 2] = z;
      pt.pos[o + 3] = x - (u / sp) * tl; pt.pos[o + 4] = y - (v / sp) * tl; pt.pos[o + 5] = z;
    }
    (pt.geo.attributes.position as THREE.BufferAttribute).needsUpdate = true;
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
    const t: TileMesh = { key, level, rows: R, cols: C, grid: g, corners: [p00, p10, p01, p11], u: null, v: null, flowFrame: -1, seeds: new Int32Array(0), mesh, geo, depth, kind, cls: new Uint8Array(0), frame: -1, used: performance.now() };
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

/** B70: tile fetch + TGV3 decode in a Web Worker (transferable buffers); main-thread fallback without workers. */
type Decoded = { status: number; grid?: TgvGrid; depth?: Float32Array; u?: Float32Array; v?: Float32Array };
let worker: Worker | null | undefined;
let workerSeq = 0;
const pending = new Map<number, (r: Decoded) => void>();
function decodeTile(url: string, kind: 'depth' | 'flow'): Promise<Decoded> {
  if (worker === undefined) {
    try {
      worker = new Worker(new URL('./tileWorker.ts', import.meta.url), { type: 'module' });
      worker.onmessage = (e: MessageEvent<Decoded & { id: number }>) => { const f = pending.get(e.data.id); pending.delete(e.data.id); f?.(e.data); };
      worker.onerror = () => { worker = null; for (const f of pending.values()) f({ status: 0 }); pending.clear(); };
    } catch { worker = null; }
  }
  const abs = new URL(url, location.href).href;
  if (worker) {
    const id = ++workerSeq;
    return new Promise((resolve) => {
      // a hung request must not stall the frame: give up after 15 s (status 0 = retry later)
      const timer = window.setTimeout(() => { if (pending.delete(id)) resolve({ status: 0 }); }, 15000);
      pending.set(id, (d) => { window.clearTimeout(timer); resolve(d); });
      worker!.postMessage({ id, url: abs, kind });
    });
  }
  return fetch(abs).then(async (r) => {
    if (!r.ok || r.status === 204) return { status: r.status };
    const f = parseTgv3(await r.arrayBuffer());
    return kind === 'depth' ? { status: 200, grid: f.header.grid, depth: tgvDepthMetres(f) } : { status: 200, grid: f.header.grid, ...tgvFlow(f) };
  }).catch(() => ({ status: 0 }));
}

/**
 * Load the display mask of a 30 m grid version (contract 3c57c2f): B61's /v3/static/display-mask.bin?cell_m=30&grid_version=
 * (v1 = A31, v2 = A32). A v2 run never borrows the v1 mask (different, pit-filled grid); without a mask nothing is hidden.
 */
export async function loadDisplayMask(version: 'v1' | 'v2' = 'v1', api = '/api/ai/v3'): Promise<DisplayMask | null> {
  const urls = [`${api}/static/display-mask.bin?cell_m=30&grid_version=${version}`];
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
