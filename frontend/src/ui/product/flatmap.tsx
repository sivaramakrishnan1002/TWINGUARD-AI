/**
 * B72: lightweight 2D map for the tabs that are not the 3D twin (ward choropleth, road network, shelters, what-if
 * extents, reservoir schematic). One canvas, redrawn only when its inputs or the view change (no animation loop), with
 * wheel / drag pan-zoom, click picking and HTML place pills. Equirectangular projection around Chennai (13° N), which
 * is accurate to well under a pixel at city scale.
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { utmToLonLat } from '../api/geo';
import { loadCityRoads, type CityRoads } from '../api/fixtures';
import type * as T from '../api/v3types';

export type BBox = [number, number, number, number];
/** Chennai Metropolitan Area display box (lon/lat). */
export const CMA_BBOX: BBox = [79.98, 12.83, 80.37, 13.31];
/** Greater Chennai Corporation (200 wards) display box. */
export const GCC_BBOX: BBox = [80.12, 12.84, 80.36, 13.24];
const KX = Math.cos((13 * Math.PI) / 180);

export interface Proj { (lon: number, lat: number): [number, number]; k: number; inv: (x: number, y: number) => [number, number]; w: number; h: number }
export interface Pill { lon: number; lat: number; text: string; tone?: 'cyan' | 'amber' | 'red' | 'green' | 'violet' }
export type Draw = (ctx: CanvasRenderingContext2D, p: Proj) => void;

function makeProj(view: BBox, w: number, h: number): Proj {
  const [x0, y0, x1, y1] = view;
  const k = Math.min(w / ((x1 - x0) * KX), h / (y1 - y0));
  const cx = (x0 + x1) / 2; const cy = (y0 + y1) / 2;
  const f = ((lon: number, lat: number) => [w / 2 + (lon - cx) * KX * k, h / 2 - (lat - cy) * k]) as Proj;
  f.k = k; f.w = w; f.h = h;
  f.inv = (x, y) => [cx + (x - w / 2) / (KX * k), cy - (y - h / 2) / k];
  return f;
}

export function FlatMap({ bbox = CMA_BBOX, draw, deps, pills = [], onPick, onView, label, overlay, className = '', minHeight = 360, controls = true }: {
  bbox?: BBox;
  draw: Draw;
  /** values that should trigger a redraw */
  deps: unknown[];
  pills?: Pill[];
  onPick?: (lon: number, lat: number, p: Proj) => void;
  /** the visible lon/lat box after pan/zoom (debounced) */
  onView?: (b: BBox) => void;
  label: string;
  overlay?: ReactNode;
  className?: string;
  minHeight?: number;
  /** zoom buttons and north arrow (off for thumbnails) */
  controls?: boolean;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const cv = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState<[number, number]>([0, 0]);
  const [view, setView] = useState<BBox>(bbox);
  const drag = useRef<{ x: number; y: number; v: BBox; moved: boolean } | null>(null);
  /** B95a: touch: active pointers, and the two-finger pinch state (start view, distance, midpoint) */
  const pts = useRef(new Map<number, { x: number; y: number }>());
  const pinch = useRef<{ v: BBox; d0: number; mx: number; my: number; k: number } | null>(null);
  useEffect(() => { setView(bbox); }, [bbox[0], bbox[1], bbox[2], bbox[3]]);
  useEffect(() => {
    const el = wrap.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => setSize([el.clientWidth, el.clientHeight]));
    ro.observe(el);
    setSize([el.clientWidth, el.clientHeight]);
    return () => ro.disconnect();
  }, []);
  const proj = size[0] > 0 ? makeProj(view, size[0], size[1]) : null;
  useEffect(() => {
    if (!onView || !proj) return;
    const t = window.setTimeout(() => { const [a, b] = proj.inv(0, proj.h); const [c, d] = proj.inv(proj.w, 0); onView([a, b, c, d]); }, 400);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, size[0], size[1]]);
  useEffect(() => {
    const c = cv.current;
    if (!c || !proj) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    c.width = Math.round(size[0] * dpr); c.height = Math.round(size[1] * dpr);
    const ctx = c.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, size[0], size[1]);
    ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    draw(ctx, proj);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [size[0], size[1], view, ...deps]);
  const zoom = useCallback((f: number, x: number, y: number) => {
    if (!proj) return;
    const [lon, lat] = proj.inv(x, y);
    setView(([a, b, c, d]) => {
      const w = (c - a) * f; const h = (d - b) * f;
      if (w < 0.004 || w > 2) return [a, b, c, d];
      const rx = (lon - a) / (c - a); const ry = (lat - b) / (d - b);
      return [lon - rx * w, lat - ry * h, lon - rx * w + w, lat - ry * h + h];
    });
  }, [proj]);
  return (
    <div className={`tg-flatmap ${className}`} ref={wrap} style={{ minHeight }} role="img" aria-label={label}
      onWheel={(e) => { const r = wrap.current!.getBoundingClientRect(); zoom(e.deltaY > 0 ? 1.2 : 1 / 1.2, e.clientX - r.left, e.clientY - r.top); }}
      onPointerDown={(e) => {
        pts.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
        (e.target as Element).setPointerCapture?.(e.pointerId);
        if (pts.current.size === 2 && proj) {
          // two fingers: pinch-zoom about their midpoint (and pan with it); a pinch is never a pick
          const [a, b] = [...pts.current.values()];
          pinch.current = { v: view, d0: Math.max(10, Math.hypot(a.x - b.x, a.y - b.y)), mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2, k: proj.k };
          if (drag.current) drag.current.moved = true;
          return;
        }
        drag.current = { x: e.clientX, y: e.clientY, v: view, moved: false };
      }}
      onPointerMove={(e) => {
        if (pts.current.has(e.pointerId)) pts.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
        const pz = pinch.current;
        if (pz && pts.current.size >= 2 && proj) {
          const [a, b] = [...pts.current.values()];
          const d = Math.max(10, Math.hypot(a.x - b.x, a.y - b.y)); const mx = (a.x + b.x) / 2; const my = (a.y + b.y) / 2;
          const f = pz.d0 / d; const [A, B, C, D] = pz.v;
          const w = (C - A) * f; const h = (D - B) * f;
          if (w < 0.004 || w > 2) return;
          // scale about the start midpoint (its place in the view box), then follow the midpoint's movement
          const r = wrap.current!.getBoundingClientRect();
          const p0 = makeProj(pz.v, size[0], size[1]); const [lon, lat] = p0.inv(pz.mx - r.left, pz.my - r.top);
          const rx = (lon - A) / (C - A); const ry = (lat - B) / (D - B);
          const k1 = pz.k / f; const ox = (mx - pz.mx) / (KX * k1); const oy = (my - pz.my) / k1;
          setView([lon - rx * w - ox, lat - ry * h + oy, lon - rx * w + w - ox, lat - ry * h + h + oy]);
          return;
        }
        const d = drag.current; if (!d || !proj) return;
        const dx = e.clientX - d.x; const dy = e.clientY - d.y;
        if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
        if (!d.moved) return;
        const ox = dx / (KX * proj.k); const oy = dy / proj.k;
        setView([d.v[0] - ox, d.v[1] + oy, d.v[2] - ox, d.v[3] + oy]);
      }}
      onPointerCancel={(e) => { pts.current.delete(e.pointerId); if (pts.current.size < 2) pinch.current = null; drag.current = null; }}
      onPointerUp={(e) => {
        pts.current.delete(e.pointerId);
        if (pinch.current) { if (pts.current.size < 2) pinch.current = null; drag.current = null; return; }
        const d = drag.current; drag.current = null;
        if (d && !d.moved && proj && onPick) { const r = wrap.current!.getBoundingClientRect(); const [lon, lat] = proj.inv(e.clientX - r.left, e.clientY - r.top); onPick(lon, lat, proj); }
      }}>
      <canvas ref={cv} style={{ width: '100%', height: '100%' }} />
      {proj && <div className="tg-flatmap__pills" aria-hidden="true">{pills.map((p) => { const [x, y] = proj(p.lon, p.lat); return x < -50 || y < -20 || x > size[0] + 50 || y > size[1] + 20 ? null : <span key={`${p.text}-${p.lon}`} className={`tg-pill-place tg-pill-place--${p.tone ?? 'cyan'}`} style={{ left: x, top: y }}>{p.text}</span>; })}</div>}
      {controls && <><div className="tg-flatmap__ctl"><button type="button" aria-label="Zoom in" onClick={() => zoom(1 / 1.5, size[0] / 2, size[1] / 2)}>+</button><button type="button" aria-label="Zoom out" onClick={() => zoom(1.5, size[0] / 2, size[1] / 2)}>−</button><button type="button" aria-label="Reset view" onClick={() => setView(bbox)}>⌂</button></div>
      <span className="tg-flatmap__north" aria-hidden="true">N<br />▲</span></>}
      {overlay}
    </div>
  );
}

/* ───────── drawing helpers ───────── */

type Geom = { type: string; coordinates: unknown };
function polysOf(g: Geom): number[][][][] {
  if (g.type === 'Polygon') return [g.coordinates as number[][][]];
  if (g.type === 'MultiPolygon') return g.coordinates as number[][][][];
  return [];
}
function linesOf(g: Geom): number[][][] {
  if (g.type === 'LineString') return [g.coordinates as number[][]];
  if (g.type === 'MultiLineString') return g.coordinates as number[][][];
  if (g.type === 'Polygon') return g.coordinates as number[][][];
  if (g.type === 'MultiPolygon') return (g.coordinates as number[][][][]).flat();
  return [];
}
export function pathGeom(ctx: CanvasRenderingContext2D, p: Proj, g: Geom) {
  ctx.beginPath();
  for (const poly of polysOf(g)) for (const ring of poly) ring.forEach(([lon, lat], i) => { const [x, y] = p(lon, lat); if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y); });
}
export function fillGeom(ctx: CanvasRenderingContext2D, p: Proj, g: Geom, fill: string, stroke?: string, width = 1) {
  pathGeom(ctx, p, g);
  ctx.fillStyle = fill; ctx.fill('evenodd');
  if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = width; ctx.stroke(); }
}
export function strokeGeom(ctx: CanvasRenderingContext2D, p: Proj, g: Geom, stroke: string, width = 1, dash?: number[]) {
  ctx.beginPath();
  for (const line of linesOf(g)) line.forEach(([lon, lat], i) => { const [x, y] = p(lon, lat); if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y); });
  ctx.strokeStyle = stroke; ctx.lineWidth = width; ctx.setLineDash(dash ?? []); ctx.stroke(); ctx.setLineDash([]);
}
export function dot(ctx: CanvasRenderingContext2D, p: Proj, lon: number, lat: number, r: number, fill: string, stroke = 'rgba(0,0,0,.55)') {
  const [x, y] = p(lon, lat);
  ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fillStyle = fill; ctx.fill(); ctx.lineWidth = 1; ctx.strokeStyle = stroke; ctx.stroke();
}
/** Point-in-geometry test for picking (lon/lat). */
export function inGeom(lon: number, lat: number, g: Geom): boolean {
  let inside = false;
  for (const poly of polysOf(g)) for (const ring of poly) for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i]; const [xj, yj] = ring[j];
    if ((yi > lat) !== (yj > lat) && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** Depth colour ramp (same classes as the 3D legend, capped at 3 m). */
export function depthRgba(d: number): [number, number, number, number] {
  if (d < 0.15) return [127, 227, 255, 150];
  if (d < 0.5) return [47, 168, 255, 190];
  if (d < 1) return [31, 92, 255, 215];
  if (d < 2) return [155, 92, 255, 230];
  return [255, 59, 138, 240];
}
const RASTER = new WeakMap<object, HTMLCanvasElement>();
/**
 * Draw a model depth frame (UTM 44N grid) as an image: one pixel per cell, placed with an affine transform from three
 * grid corners (UTM -> lon/lat is affine to < 1 px over the CMA). `colour` returns null for transparent cells.
 */
export function drawRaster(ctx: CanvasRenderingContext2D, p: Proj, d: T.DepthFrame, colour: (v: number | null, r: number, c: number) => [number, number, number, number] | null = (v) => (v != null && v >= 0.1 ? depthRgba(v) : null), key?: object) {
  let img = key ? RASTER.get(key) : undefined;
  if (!img) {
    img = document.createElement('canvas');
    img.width = d.cols; img.height = d.rows;
    const g = img.getContext('2d')!;
    const data = g.createImageData(d.cols, d.rows);
    for (let r = 0; r < d.rows; r += 1) {
      const row = d.values[r];
      for (let c = 0; c < d.cols; c += 1) {
        const col = colour(row[c], r, c);
        if (!col) continue;
        const o = (r * d.cols + c) * 4;
        data.data[o] = col[0]; data.data[o + 1] = col[1]; data.data[o + 2] = col[2]; data.data[o + 3] = col[3];
      }
    }
    g.putImageData(data, 0, 0);
    if (key) RASTER.set(key, img);
  }
  const gs = d.grid; const cs = gs.cell_size_m;
  const at = (c: number, r: number) => { const [lon, lat] = utmToLonLat(gs.origin_x_m + c * cs, gs.origin_y_m - r * cs); return p(lon, lat); };
  const o = at(0, 0); const ex = at(d.cols, 0); const ey = at(0, d.rows);
  ctx.save();
  ctx.imageSmoothingEnabled = false;
  ctx.transform((ex[0] - o[0]) / d.cols, (ex[1] - o[1]) / d.cols, (ey[0] - o[0]) / d.rows, (ey[1] - o[1]) / d.rows, o[0], o[1]);
  ctx.drawImage(img, 0, 0);
  ctx.restore();
}

/** A legend box for the flat maps. */
export function FlatLegend({ title, items, className = '' }: { title: string; items: { label: ReactNode; color: string; kind?: 'line' | 'dot' | 'box' | 'hatch' }[]; className?: string }) {
  return (
    <div className={`tg-flatlegend ${className}`}>
      <strong>{title}</strong>
      <ul>{items.map((it, i) => <li key={i}><i className={`is-${it.kind ?? 'box'}`} style={{ background: it.kind === 'hatch' ? `repeating-linear-gradient(45deg, ${it.color} 0 3px, transparent 3px 6px)` : it.color }} />{it.label}</li>)}</ul>
    </div>
  );
}

/* ───────── citywide major roads (bundled context layer, tools/ui/export_ui_roads_cma.py) ───────── */
let cityRoadsCache: CityRoads | null | undefined;
export function useCityRoads(): CityRoads | null {
  const [r, setR] = useState<CityRoads | null>(cityRoadsCache ?? null);
  useEffect(() => { if (cityRoadsCache === undefined) loadCityRoads().then((x) => { cityRoadsCache = x ?? null; setR(cityRoadsCache); }); }, []);
  return r;
}
/** Draw the delta-encoded CMA road lines ([class, lon0e5, lat0e5, dlon, dlat, ...]); major classes thicker. */
export function drawCityRoads(ctx: CanvasRenderingContext2D, p: Proj, roads: CityRoads | null, colour = 'rgba(120,160,190,.35)', scale = 1) {
  if (!roads) return;
  ctx.strokeStyle = colour; ctx.setLineDash([]);
  for (let cls = 0; cls < roads.classes.length; cls += 1) {
    ctx.lineWidth = (cls <= 1 ? 1.6 : cls === 2 ? 1.2 : 0.8) * scale;
    ctx.beginPath();
    for (const l of roads.lines) {
      if (l[0] !== cls) continue;
      let lon = l[1]; let lat = l[2];
      let [x, y] = p(lon / 1e5, lat / 1e5); ctx.moveTo(x, y);
      for (let i = 3; i + 1 < l.length; i += 2) { lon += l[i]; lat += l[i + 1]; [x, y] = p(lon / 1e5, lat / 1e5); ctx.lineTo(x, y); }
    }
    ctx.stroke();
  }
}
/** A map pin with a ring. */
export function pin(ctx: CanvasRenderingContext2D, p: Proj, lon: number, lat: number, colour: string) {
  const [x, y] = p(lon, lat);
  ctx.beginPath(); ctx.arc(x, y, 9, 0, Math.PI * 2); ctx.fillStyle = `${colour}44`; ctx.fill();
  ctx.beginPath(); ctx.arc(x, y, 5, 0, Math.PI * 2); ctx.fillStyle = colour; ctx.fill(); ctx.lineWidth = 2; ctx.strokeStyle = '#fff'; ctx.stroke();
}
