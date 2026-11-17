/**
 * B67 · forecast-model spread for live runs (B66 LiveForecastSpread) and the B68 (CR-023) members.
 * The ECMWF-driven 30 m live run is the headline; when the models disagree (ratio > 3 or range > 50 mm, decided by the
 * API) the banner says so prominently and names the model the run uses and where it sits (wettest / driest / between).
 * Totals are 72 h means over the city domain (MODEL_FORECAST). No banner for runs without a spread (before B66, A06 pilot).
 */
import type * as T from '../api/v3types';
import { Icon } from './ProductExperience';
import { runKindOf } from './runs';
import type { TwinData } from './state';

const SHORT: Record<string, string> = { ecmwf_ifs: 'ECMWF', ukmo_global_deterministic_10km: 'UK Met Office', icon_global: 'ICON', gfs_global: 'GFS' };
/** Short display name: ECMWF IFS HRES -> ECMWF, UK Met Office Global 10 km -> UK Met Office, DWD ICON Global -> ICON. */
export function modelShort(m: { model: string; label?: string }): string {
  if (SHORT[m.model]) return SHORT[m.model];
  const l = m.label ?? m.model;
  return /ecmwf/i.test(l) ? 'ECMWF' : /ukmo|met office/i.test(l) ? 'UK Met Office' : /icon/i.test(l) ? 'ICON' : l;
}
const mm = (v: number | null | undefined) => (v == null ? '—' : `${v < 10 ? v.toFixed(1) : Math.round(v)} mm`);

/** The spread and members of the run on screen (its own `live` block, else /live/status latest when it is that run). */
export function spreadFor(data: Pick<TwinData, 'run' | 'runId' | 'live'>): { spread: T.LiveForecastSpread | null; members: T.LiveMember[] | null } {
  if (runKindOf(data.run) !== 'LIVE_FORECAST') return { spread: null, members: null };
  const own = data.run?.live ?? null;
  const latest = data.live?.latest && data.live.latest.run_id === data.runId ? data.live.latest : null;
  return { spread: own?.forecast_spread ?? latest?.forecast_spread ?? null, members: own?.members ?? latest?.members ?? null };
}

/** One-sentence summary used by the banner, the header chip tooltip and tests. */
export function spreadSentence(s: T.LiveForecastSpread): { headline: string; detail: string; position: 'wettest' | 'driest' | 'between' | null } {
  const ok = s.models.filter((m) => m.status === 'ok' && m.domain_mean_total_mm != null);
  const parts = s.models.map((m) => (m.status === 'ok' ? `${modelShort(m)} ${mm(m.domain_mean_total_mm)}` : `${modelShort(m)} (unavailable)`));
  const drv = s.models.find((m) => m.used_by_run) ?? s.models.find((m) => m.model === s.driving_model);
  const totals = ok.map((m) => m.domain_mean_total_mm as number);
  let position: 'wettest' | 'driest' | 'between' | null = null;
  // rank the driving model only when the totals actually differ (all-dry cycles read 0.0 mm for every model)
  if (drv?.domain_mean_total_mm != null && totals.length > 1 && Math.max(...totals) - Math.min(...totals) >= 0.5) {
    const v = drv.domain_mean_total_mm;
    position = v >= Math.max(...totals) ? 'wettest' : v <= Math.min(...totals) ? 'driest' : 'between';
  }
  const who = drv ? modelShort(drv) : (s.driving_label ?? s.driving_model);
  const uses = position === 'wettest' ? `This run uses the wettest model (${who}).` : position === 'driest' ? `This run uses the driest model (${who}).` : `This run uses ${who}.`;
  return { headline: `${s.agreement === 'disagree' ? 'Forecast models disagree' : 'Forecast models agree'}: ${parts.join(', ')}.`, detail: uses, position };
}

/** Prominent banner (Overview): warning when the models disagree, an info line when they agree; members below. */
export function ForecastSpreadBanner({ data }: { data: TwinData }) {
  const { spread, members } = spreadFor(data);
  if (!spread) return null;
  const s = spreadSentence(spread);
  const bad = spread.agreement === 'disagree';
  return (
    <section className={`tg-spread${bad ? ' is-disagree' : ''}`} role={bad ? 'alert' : 'note'} aria-label="Forecast model spread" data-agreement={spread.agreement}>
      <div className="tg-spread__main">
        <Icon name={bad ? 'alert' : 'cloud'} size={20} />
        <div>
          <strong>{s.headline}</strong>
          <span> {s.detail} 72 h rainfall averaged over the city, {spread.window_utc[0].slice(5, 16).replace('T', ' ')} to {spread.window_utc[1].slice(5, 16).replace('T', ' ')} UTC (MODEL_FORECAST).</span>
        </div>
      </div>
      <ul className="tg-spread__models" aria-label="Per-model 72 h totals">
        {spread.models.map((m) => (
          <li key={m.model} className={m.used_by_run ? 'is-driving' : m.status !== 'ok' ? 'is-off' : ''}>
            <b>{modelShort(m)}</b>
            <span>{m.status === 'ok' ? mm(m.domain_mean_total_mm) : 'unavailable'}</span>
            <small>{m.used_by_run ? 'drives this run' : m.status === 'ok' ? `max ${mm(m.domain_max_hourly_mm)}/h` : (m.reason ?? 'excluded')}</small>
          </li>
        ))}
      </ul>
      <MembersRow data={data} members={members} />
    </section>
  );
}

function MembersRow({ data, members }: { data: TwinData; members: T.LiveMember[] | null }) {
  if (!members?.length) return <p className="tg-spread__members tg-muted">Other-model runs (60 m): none for this cycle.</p>;
  return (
    <ul className="tg-spread__members" aria-label="Other-model live runs (60 m)">
      {members.map((m) => (
        <li key={`${m.role}-${m.model}`}>
          <b>{m.role === 'driest' ? 'Driest' : 'Median'} · {modelShort(m)} {m.cell_size_m} m</b>
          <span>{m.state === 'completed' && m.summary ? `${m.summary.flooded_area_km2 == null ? '—' : m.summary.flooded_area_km2 < 1 ? m.summary.flooded_area_km2.toFixed(2) : m.summary.flooded_area_km2.toFixed(1)} km² flooded · max ${m.summary.max_depth_m?.toFixed(2) ?? '—'} m` : m.state === 'skipped' ? `skipped${m.skipped_reason ? `: ${m.skipped_reason}` : ''}` : m.state}</span>
          {m.state === 'completed' && m.run_id && <button type="button" className="tg-link" onClick={() => data.setRunId(m.run_id!)}>Open run →</button>}
        </li>
      ))}
    </ul>
  );
}

/** Compact chip for the live header (every tab): agree / disagree with the full sentence as tooltip. */
export function ForecastSpreadChip({ data }: { data: TwinData }) {
  const { spread } = spreadFor(data);
  if (!spread) return null;
  const s = spreadSentence(spread);
  const bad = spread.agreement === 'disagree';
  return <span className={`tg-spread-chip${bad ? ' is-disagree' : ''}`} title={`${s.headline} ${s.detail}`} aria-label={`${s.headline} ${s.detail}`}><i aria-hidden="true" />{bad ? 'Models disagree' : 'Models agree'}</span>;
}
