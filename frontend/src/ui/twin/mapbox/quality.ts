/** GPU quality tier for the Mapbox 3D city (same rule as the Cesium twin): discrete GPU = high, integrated = standard,
 *  software rasteriser = low. No Mapbox import, so panels can show it without loading the map bundle. */
export type Quality = 'high' | 'standard' | 'low';
export interface GpuQuality { tier: Quality; renderer: string }
let cached: GpuQuality | null = null;
export function detectQuality(): GpuQuality {
  if (cached) return cached;
  let renderer = '';
  try {
    const gl = document.createElement('canvas').getContext('webgl2');
    const d = gl?.getExtension('WEBGL_debug_renderer_info');
    renderer = String(d ? gl!.getParameter(d.UNMASKED_RENDERER_WEBGL) : '');
  } catch { renderer = ''; }
  const r = renderer.toLowerCase();
  const tier: Quality = /swiftshader|llvmpipe|software|basic render/.test(r) ? 'low' : /nvidia|geforce|rtx|gtx|radeon rx|radeon pro|quadro|arc a/.test(r) ? 'high' : 'standard';
  cached = { tier, renderer };
  return cached;
}
/** Level-of-detail settings per tier (buildings minzoom, max water tiles in view, flow particles). */
export const LOD: Record<Quality, { buildingsMinZoom: number; waterTiles: number; particles: number; animate: boolean }> = {
  high: { buildingsMinZoom: 12, waterTiles: 12, particles: 5000, animate: true },
  standard: { buildingsMinZoom: 13, waterTiles: 8, particles: 1800, animate: true },
  low: { buildingsMinZoom: 14, waterTiles: 6, particles: 0, animate: false },
};
