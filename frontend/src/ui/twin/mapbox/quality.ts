/**
 * B70 · performance tiers for the 3D city (owner: "run without any lagging ... even at low laptop graphics and less memory").
 * Tier = Low / Medium / High. Auto picks a starting tier from the GPU renderer, navigator.deviceMemory,
 * hardwareConcurrency and the battery (one step down when discharging), then a frame-time monitor steps down after
 * sustained slow frames (median > 40 ms or under 25 FPS for ~4 s) and back up when smooth (p90 < 22 ms for ~12 s, ~60 s after a slow step-down), never above the
 * starting tier. The user can pin Low / Medium / High in Layers (stored in localStorage 'tg-perf').
 * No Mapbox import here, so panels can read it without loading the map bundle.
 */
export type Quality = 'low' | 'medium' | 'high';
export type PerfMode = 'auto' | Quality;
export interface GpuQuality { tier: Quality; renderer: string }

/** Level of detail per tier. Map-creation settings (pixelRatio, antialias, tile cache) apply when the shared map is made. */
// B72: maxTileCacheSize bounds Mapbox's off-screen tile cache per source. An Open Buildings 2.5D extrusion tile holds
// ~4 MB of JS heap; uncapped (high) or at 160 (medium) three street-level views kept ~400 MB of building tiles alive.
// High starts buildings at z13 (as medium): at a 65° pitch the z12 horizon tiles hold tens of thousands of far buildings.
export const LOD: Record<Quality, {
  buildingsMinZoom: number; buildingsMinHeight: number; ambientOcclusion: boolean; verticalGradient: boolean;
  waterTiles: number; waterCellPx: number; ripples: boolean; particles: number; animateFps: number;
  labelZoomShift: number; floodColourEveryMs: number; pixelRatioCap: number; antialias: boolean; maxTileCacheSize: number | null;
  cacheTiles: number; cacheMeshes: number;
}> = {
  high: { buildingsMinZoom: 13, buildingsMinHeight: 0, ambientOcclusion: true, verticalGradient: true, waterTiles: 12, waterCellPx: 2, ripples: true, particles: 5000, animateFps: 60, labelZoomShift: 0, floodColourEveryMs: 1200, pixelRatioCap: 2, antialias: true, maxTileCacheSize: 8, cacheTiles: 160, cacheMeshes: 32 },
  medium: { buildingsMinZoom: 13, buildingsMinHeight: 0, ambientOcclusion: false, verticalGradient: true, waterTiles: 8, waterCellPx: 3, ripples: true, particles: 1500, animateFps: 30, labelZoomShift: 0.5, floodColourEveryMs: 2500, pixelRatioCap: 1.5, antialias: false, maxTileCacheSize: 8, cacheTiles: 96, cacheMeshes: 20 },
  low: { buildingsMinZoom: 14, buildingsMinHeight: 6, ambientOcclusion: false, verticalGradient: false, waterTiles: 6, waterCellPx: 5, ripples: false, particles: 0, animateFps: 0, labelZoomShift: 1, floodColourEveryMs: 0, pixelRatioCap: 1, antialias: false, maxTileCacheSize: 4, cacheTiles: 48, cacheMeshes: 12 },
};
const ORDER: Quality[] = ['low', 'medium', 'high'];
const down = (q: Quality): Quality => ORDER[Math.max(0, ORDER.indexOf(q) - 1)];
const up = (q: Quality, cap: Quality): Quality => ORDER[Math.min(ORDER.indexOf(cap), ORDER.indexOf(q) + 1)];

let cached: GpuQuality | null = null;
/** Starting tier from the GPU renderer, memory and CPU cores (battery handled by the controller). */
export function detectQuality(): GpuQuality {
  if (cached) return cached;
  let renderer = '';
  try {
    const gl = document.createElement('canvas').getContext('webgl2');
    const d = gl?.getExtension('WEBGL_debug_renderer_info');
    renderer = String(d ? gl!.getParameter(d.UNMASKED_RENDERER_WEBGL) : '');
  } catch { renderer = ''; }
  const r = renderer.toLowerCase();
  let tier: Quality = /swiftshader|llvmpipe|software|basic render/.test(r) ? 'low' : /nvidia|geforce|rtx|gtx|radeon rx|radeon pro|quadro|arc a/.test(r) ? 'high' : 'medium';
  const nav = (typeof navigator !== 'undefined' ? navigator : {}) as Navigator & { deviceMemory?: number };
  if ((nav.deviceMemory ?? 8) <= 2 || (nav.hardwareConcurrency ?? 8) <= 2) tier = 'low';
  else if ((nav.deviceMemory ?? 8) <= 4 || (nav.hardwareConcurrency ?? 8) <= 4) tier = tier === 'high' ? 'medium' : tier;
  cached = { tier, renderer };
  return cached;
}

/** The shared performance controller (one per page). */
class PerfController {
  mode: PerfMode = 'auto';
  base: Quality = 'medium';
  tier: Quality = 'medium';
  onBattery = false;
  private listeners = new Set<(t: Quality) => void>();
  private gaps: number[] = [];
  private last = 0;
  private slow = 0;
  private smooth = 0;
  /** smooth windows needed before stepping up; raised after a slow step-down so an idle map does not bounce the tier back */
  private upAfter = 6;
  /** no step-down during the first 10 s (initial tile and data loading) */
  private warmUntil = 10000;
  private history: { at: number; tier: Quality; why: string }[] = [];
  private running = false;
  private windowStart = 0;
  constructor() {
    if (typeof window === 'undefined') return;
    this.base = detectQuality().tier;
    try { const m = localStorage.getItem('tg-perf'); if (m === 'auto' || m === 'low' || m === 'medium' || m === 'high') this.mode = m; } catch { /* storage off */ }
    this.tier = this.mode === 'auto' ? this.base : this.mode;
    // battery: one step down while discharging (auto only)
    const nav = navigator as Navigator & { getBattery?: () => Promise<{ charging: boolean; addEventListener: (e: string, f: () => void) => void }> };
    nav.getBattery?.().then((bat) => {
      const apply = () => { this.onBattery = !bat.charging; if (this.mode === 'auto') this.set(this.onBattery ? down(this.base) : this.base); };
      apply();
      bat.addEventListener('chargingchange', apply);
    }).catch(() => undefined);
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') this.startMonitor(); });
    this.startMonitor();
    if (import.meta.env.DEV) (window as unknown as { __tgPerf?: unknown }).__tgPerf = { state: () => ({ mode: this.mode, tier: this.tier, base: this.base, onBattery: this.onBattery, history: this.history.slice(-8) }), setMode: (m: PerfMode) => this.setMode(m) };
  }
  /** Ceiling for auto: the detected tier, one lower on battery. */
  private cap(): Quality { return this.onBattery ? down(this.base) : this.base; }
  setMode(m: PerfMode) {
    this.mode = m;
    try { localStorage.setItem('tg-perf', m); } catch { /* storage off */ }
    this.set(m === 'auto' ? this.cap() : m);
  }
  private set(t: Quality, why = 'mode') { if (t === this.tier) return; this.tier = t; this.history.push({ at: Math.round(performance.now()), tier: t, why }); for (const f of this.listeners) f(t); }
  subscribe(f: (t: Quality) => void) { this.listeners.add(f); return () => { this.listeners.delete(f); }; }
  /** Frame-time monitor: windows of 2 s; auto mode only; paused while the page is hidden. */
  private startMonitor() {
    if (this.running || typeof requestAnimationFrame === 'undefined') return;
    this.running = true;
    this.last = 0; this.gaps = []; this.windowStart = performance.now();
    const loop = (t: number) => {
      if (document.visibilityState !== 'visible') { this.running = false; return; }
      // one-off stalls over 250 ms are loading (tiles, panels, data), not rendering speed: left out of the windows
      if (this.last && t - this.last < 250) this.gaps.push(t - this.last);
      this.last = t;
      if (t - this.windowStart >= 2000 && this.gaps.length > 10) {
        const s = [...this.gaps].sort((a, b) => a - b);
        const p50 = s[Math.floor(s.length / 2)]; const p90 = s[Math.floor(s.length * 0.9)];
        if (this.mode === 'auto') {
          // slow: median frame > 40 ms, or under 25 FPS on average (bursty stalls keep the median low on integrated GPUs)
          const fps = (this.gaps.length * 1000) / Math.max(1, this.gaps.reduce((x, y) => x + y, 0));
          if (p50 > 40 || fps < 25) { this.slow += 1; this.smooth = 0; } else if (p90 < 22) { this.smooth += 1; this.slow = 0; } else { this.slow = 0; this.smooth = 0; }
          if (this.slow >= 2 && t > this.warmUntil && this.tier !== 'low') { this.set(down(this.tier), 'slow'); this.slow = 0; this.smooth = 0; this.upAfter = 30; }
          if (this.smooth >= this.upAfter && this.tier !== this.cap()) { this.set(up(this.tier, this.cap()), 'smooth'); this.smooth = 0; }
        }
        this.gaps = []; this.windowStart = t;
      }
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }
}
let perf: PerfController | null = null;
export function perfController(): PerfController { perf ??= new PerfController(); return perf; }
