import { fmtPrice } from '@/order-flow/utils/formatters';
import { clockOf, compactUnits, type FlowStock } from './marketFlowModel';
import { deltaAgrees, valuePlace, type IndexTape } from './tapeModel';

const signedUnits = (value: number) => `${value > 0 ? '+' : value < 0 ? '−' : ''}${compactUnits(Math.abs(value))}`;
const shareText = (value: number) => `${value > 0 ? '+' : value < 0 ? '−' : ''}${Math.abs(value * 100).toFixed(0)}%`;
const toneOfValue = (value: number | null | undefined) => (value == null || Math.abs(value) < 1e-9 ? 'is-flat' : value > 0 ? 'is-up' : 'is-down');

const FEED_TEXT: Record<IndexTape['feed'], string> = { live: 'Live', stale: 'Feed stopped', off: 'No feed' };
const VALUE_TEXT = { above: 'above value', inside: 'inside value', below: 'below value' } as const;

/**
 * An index's tape in the detail: the last 15 minutes' delta and the session's
 * cumulative delta from the live scan's feed, the book's bid against offer,
 * and the volume profile's value area. Every figure is descriptive: the board
 * ranks and triggers without it, and each trigger keeps a copy for the backtest.
 */
export function TapePanel({ stock }: { stock: FlowStock }) {
  const tape = stock.tape;
  if (!tape) return null;
  const reading = tape.tape;
  const price = stock.fut?.price ?? stock.spot;
  const agrees = deltaAgrees(tape, stock.side);
  const place = valuePlace(tape.profile, price);
  const divergence = reading?.divergence ?? null;
  const last = reading?.bars[reading.bars.length - 1];
  return (
    <section className="mf-popup__rr mf-tape" aria-label="Tape">
      <h4>
        Tape <small className={`mf-tape__feed is-${tape.feed}`}>{FEED_TEXT[tape.feed]}{last ? ` · to ${clockOf(last[0] + 60_000)}` : ''}</small>
      </h4>
      {tape.note && <p>{tape.note}</p>}
      <dl>
        <div>
          <dt>Delta 15m</dt>
          <dd className={toneOfValue(reading?.delta15)}>
            {reading ? signedUnits(reading.delta15) : '—'}
            {reading?.deltaRatio15 != null && <small> {shareText(reading.deltaRatio15)} of vol</small>}
          </dd>
        </div>
        <div>
          <dt>Cum. delta</dt>
          <dd className={toneOfValue(reading?.cvd)}>{reading ? signedUnits(reading.cvd) : '—'}{reading && <small> {reading.minutes}m</small>}</dd>
        </div>
        <div>
          <dt>Book</dt>
          <dd className={toneOfValue(tape.book?.imbalance)}>
            {tape.book ? <>{shareText(tape.book.imbalance)} <small>bid vs offer</small></> : '—'}
          </dd>
        </div>
        <div>
          <dt>Value area</dt>
          <dd>{tape.profile ? <>{fmtPrice(tape.profile.val)}–{fmtPrice(tape.profile.vah)} <small>POC {fmtPrice(tape.profile.poc)}</small></> : '—'}</dd>
        </div>
      </dl>
      {reading && reading.bars.length > 1 && <CvdLine bars={reading.bars} />}
      <p>
        {agrees == null ? 'Delta has no clear lean' : agrees ? 'Delta leans with the move' : 'Delta leans against the move'}
        {place ? ` · price ${VALUE_TEXT[place]}` : ''}
        {divergence ? ` · ${divergence.kind === 'bearish' ? 'rise on net selling' : 'fall on net buying'} over ${divergence.minutes}m (${shareText(divergence.deltaRatio)})` : ''}
      </p>
      <p><small>Delta is estimated from trades at the bid or the ask. Shown and logged with triggers; no trigger uses it yet.</small></p>
    </section>
  );
}

/** Cumulative delta through the session, with the zero rule. */
function CvdLine({ bars }: { bars: NonNullable<IndexTape['tape']>['bars'] }) {
  const width = 300;
  const height = 30;
  let low = 0;
  let high = 0;
  for (const bar of bars) { low = Math.min(low, bar[4]); high = Math.max(high, bar[4]); }
  const span = high - low || 1;
  const t0 = bars[0][0];
  const t1 = bars[bars.length - 1][0];
  const x = (t: number) => ((t - t0) / Math.max(1, t1 - t0)) * width;
  const y = (v: number) => 2 + (1 - (v - low) / span) * (height - 4);
  let d = '';
  bars.forEach((bar, i) => { d += `${i ? 'L' : 'M'}${x(bar[0]).toFixed(1)},${y(bar[4]).toFixed(1)}`; });
  const end = bars[bars.length - 1][4];
  return (
    <svg className={`mf-tape__cvd ${toneOfValue(end)}`} width="100%" height={height} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label={`Cumulative delta, ${signedUnits(end)}`}>
      <line className="mf-tape__zero" x1="0" x2={width} y1={y(0)} y2={y(0)} vectorEffect="non-scaling-stroke" />
      <path className="mf-tape__line" d={d} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}
