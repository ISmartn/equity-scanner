import { useContext, useEffect, useMemo, useRef, useState } from 'react';
import { SymbolMark } from '@/order-flow/components/common/SymbolMark';
import { CaretLeftIcon, CaretRightIcon, CheckIcon, MinusIcon, XIcon } from '@/order-flow/assets/svg/icons';
import { expiryDisplay } from '@/order-flow/components/common/expiryDisplay';
import { fmtPrice } from '@/order-flow/utils/formatters';
import { candlesFromCloses } from './diagramModel';
import { MINUTE } from './flowChartModel';
import { useFlowFocus, type FocusState } from './flowFocus';
import { buildUpText, ChangeText, DotMeter, pctText, signedText, Spark, spotChange, toneOf, windowCandles } from './FlowParts';
import { INDEX_MEMBERS, indexBook } from './indexMembers';
import { clockOf, compactUnits, levelText, type FlowLevel, type FlowStock, type MarketFlow } from './marketFlowModel';
import { getThemeDirectory } from '@/order-flow/lib/underlyings';
import { TapePanel } from './FlowTape';
import { useBox } from './useBox';
import { basisText, MomentumContext } from './momentumRR';

interface FlowPopupProps {
  flow: MarketFlow;
  /** On a desktop the detail opens over the other half of the column, on hover; elsewhere it is a sheet, on a tap. */
  mode: 'half' | 'sheet';
}

/**
 * The live scan's asymmetric plan for the stock, on the cash price: the
 * qualified setup with its levels, or why it was turned down. Nothing while the
 * live scan has no row for it.
 */
function RRPlan({ stock }: { stock: FlowStock }) {
  const row = useContext(MomentumContext).rows.get(stock.symbol);
  if (!row) return null;
  if (row.status !== 'qualified') {
    return <p className="mf-popup__rr is-out"><b>No R:R plan</b> <small>{row.reject_reasons[0] ?? 'Not qualified'}</small></p>;
  }
  const long = row.direction === 'long';
  return (
    <section className={`mf-popup__rr ${long ? 'is-up' : 'is-down'}`} aria-label="R:R plan">
      <h4>{long ? 'Long' : 'Short'} · {row.setup_label}{row.horizon === 'swing' ? ' · swing' : ''} <span className="mf-rr">{row.rr_ratio?.toFixed(1)}R</span> <small>score {Math.round(row.score ?? 0)}</small></h4>
      <dl>
        <div><dt>Entry</dt><dd>{row.entry_zone ? `${fmtPrice(row.entry_zone.low)}–${fmtPrice(row.entry_zone.high)}` : '—'}</dd></div>
        <div><dt>Stop</dt><dd className="is-stop">{row.stop_loss != null ? fmtPrice(row.stop_loss) : '—'} <small>{basisText(row.stop_basis)}</small></dd></div>
        <div><dt>T1</dt><dd className="is-target">{row.target_1 != null ? fmtPrice(row.target_1) : '—'} <small>{basisText(row.target_1_basis)}</small></dd></div>
        <div><dt>T2</dt><dd className="is-target">{row.target_2 != null ? fmtPrice(row.target_2) : '—'} <small>{row.rr_ratio_t2 != null ? `${row.rr_ratio_t2.toFixed(1)}R` : ''}</small></dd></div>
      </dl>
      {row.invalidation_reason && <p><small>Invalid on: {row.invalidation_reason}</small></p>}
    </section>
  );
}

const SHOW_DELAY_MS = 70;
const HIDE_DELAY_MS = 90;

/**
 * The detail of one underlying: its future through the window with the
 * window's base, the zone and the option levels drawn in, and the reading in
 * figures. It follows the board's focus on its own (the board does not
 * re-render for it): a tile or card under the pointer shows it, a click pins
 * it with its links and a close button, Escape lets it go.
 *
 * On a desktop the hover preview takes the OTHER half of the right column (a
 * bullish tile's detail over the bearish half), so the chart and the line it
 * lights stay in view. A click opens the full detail over the whole column
 * (owner, 26 Oct 2026: "make the pop-up better"): a taller chart, every
 * conviction check in words, ← → to step through the side's list, and the
 * close and step controls in the app's own icons.
 */
export function FlowPopup({ flow, mode }: FlowPopupProps) {
  const focus = useFlowFocus();
  const [shown, setShownState] = useState<FocusState | null>(null);
  const shownRef = useRef<FocusState | null>(null);
  const timer = useRef(0);
  useEffect(() => {
    const setShown = (next: FocusState | null) => { shownRef.current = next; setShownState(next); };
    return focus.subscribe(state => {
      window.clearTimeout(timer.current);
      // A sector's stocks open on a click. Hover still lights its lines, and a
      // pinned list stays up while the pointer moves across the other names.
      const symbolWanted = state.symbol && (state.pinned || (mode === 'half' && state.origin !== 'chart')) ? state : null;
      const sectorWanted = focus.pinned.sector ? focus.pinned : null;
      const wanted = symbolWanted ?? sectorWanted;
      // Leaving waits a beat too: crossing the gap between two tiles does not close and reopen it.
      if (!wanted) {
        if (shownRef.current?.pinned || state.symbol || state.sector) setShown(null);
        else if (shownRef.current) timer.current = window.setTimeout(() => setShown(null), HIDE_DELAY_MS);
        return;
      }
      // Moving from one tile to the next swaps at once; arriving from nowhere waits a beat, so a sweep across the board does not flash.
      if (shownRef.current || wanted.pinned) setShown(wanted);
      else timer.current = window.setTimeout(() => setShown(wanted), SHOW_DELAY_MS);
    });
  }, [focus, mode]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  // While a detail is pinned, ← and → step to the neighbour in its side's list.
  const step = useRef<(by: number) => void>(() => {});
  useEffect(() => {
    if (!shown?.pinned) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
      if (event.target instanceof HTMLElement && event.target.closest('input, textarea, select, [contenteditable]')) return;
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') { event.preventDefault(); step.current(event.key === 'ArrowRight' ? 1 : -1); }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [shown?.pinned]);

  const stock = useMemo(() => (shown?.symbol ? flow.stocks.find(item => item.symbol === shown.symbol) ?? null : null), [shown, flow.stocks]);
  if (shown?.sector && !shown.symbol) {
    const open = (symbol: string) => focus.togglePin(symbol, 'tile');
    const close = () => focus.clear();
    return (
      <div className={`mf-popup ${mode === 'sheet' ? 'is-sheet' : 'is-full'} is-pinned is-index`} role={shown.pinned ? 'dialog' : 'tooltip'} aria-label="Stocks">
        {shown.sector === 'index'
          ? <IndexPicker flow={flow} pinned={shown.pinned} onOpen={open} onClose={close} />
          : <SectorStocks flow={flow} sectorId={shown.sector} pinned={shown.pinned} onOpen={open} onClose={close} />}
      </div>
    );
  }
  if (!shown || !stock) return null;
  const full = shown.pinned && mode === 'half';
  const where = mode === 'sheet' ? 'is-sheet' : full ? 'is-full' : stock.side === 'bearish' ? 'is-top' : 'is-bottom';
  const list = stock.side === 'bullish' ? flow.bullish : stock.side === 'bearish' ? flow.bearish : null;
  const at = list ? list.findIndex(item => item.symbol === stock.symbol) : -1;
  const prev = list && at > 0 ? list[at - 1] : null;
  const next = list && at >= 0 && at < list.length - 1 ? list[at + 1] : null;
  step.current = by => { const target = by > 0 ? next : prev; if (target) focus.togglePin(target.symbol, 'key'); };
  const book = stock.kind === 'index' ? indexBook(stock.symbol, flow.stocks) : null;
  const listed = stock.kind === 'index' && stock.symbol in INDEX_MEMBERS;
  const indexList = Boolean(shown.pinned && book && book.rows.length);
  return (
    <div className={`mf-popup ${where} ${toneOf(stock)}${shown.pinned ? ' is-pinned' : ''}${indexList ? ' is-index' : ''}`} role={shown.pinned ? 'dialog' : 'tooltip'} aria-label={`${stock.symbol} in detail`}>
      <header className="mf-popup__head">
        <SymbolMark symbol={stock.symbol} kind={stock.kind} size={30} showTitle={false} className="mf-logo mf-popup__logo" />
        <span className="mf-popup__id">
          <b>{stock.symbol}</b>
          <span>{stock.name}{stock.kind === 'stock' ? ` · ${stock.sectorLabel}` : ' · Index'}</span>
        </span>
        <span className="mf-popup__spark"><Spark stock={stock} width={64} height={22} /></span>
        <span className="mf-popup__price">
          <b>₹{fmtPrice(stock.spot)}</b>
          <ChangeText value={stock.changePct} />
          {stock.prevClose ? <span className={`mf-num ${toneOf(stock)}`}>{signedText(spotChange(stock))}</span> : null}
        </span>
        {shown.pinned && (
          <span className="mf-popup__tools">
            {list && (
              <>
                <button type="button" className="mf-popup__tool" aria-label={prev ? `Previous: ${prev.symbol}` : 'No previous stock'} aria-keyshortcuts="ArrowLeft" title={prev ? `Previous: ${prev.symbol}` : undefined} disabled={!prev} onClick={() => step.current(-1)}><CaretLeftIcon size={16} /></button>
                <span className="mf-popup__count" aria-hidden="true">{at + 1}/{list.length}</span>
                <button type="button" className="mf-popup__tool" aria-label={next ? `Next: ${next.symbol}` : 'No next stock'} aria-keyshortcuts="ArrowRight" title={next ? `Next: ${next.symbol}` : undefined} disabled={!next} onClick={() => step.current(1)}><CaretRightIcon size={16} /></button>
              </>
            )}
            <button type="button" className="mf-popup__tool mf-popup__close" aria-label="Close the detail" aria-keyshortcuts="Escape" title="Close" onClick={() => focus.clear()}><XIcon size={16} /></button>
          </span>
        )}
      </header>
      {indexList && book && (
        <IndexStocks symbol={stock.symbol} book={book} listed={listed} onOpen={symbol => focus.togglePin(symbol, 'tile')} />
      )}
      {!indexList && <MiniChart stock={stock} window={flow.window} />}
      {!indexList && <dl className="mf-popup__facts">
        <div><dt>Rank</dt><dd>{stock.rank != null && list ? <>#{stock.rank} <small>of {list.length} {stock.side === 'bullish' ? 'up' : 'down'}</small></> : <small>Flat, inside ±{flow.floorPct}%</small>}</dd></div>
        <div><dt>Build-up</dt><dd className={`mf-tone is-${stock.side ?? 'flat'}`}>{buildUpText(stock)}</dd></div>
        <div><dt>Conviction</dt><dd>{stock.checks.length ? <DotMeter checks={stock.checks} count /> : <small>—</small>}</dd></div>
        <div><dt>Open Interest</dt><dd><ChangeText value={stock.oiChangePct} digits={1} neutral />{stock.fut && <small> {compactUnits(stock.fut.oi)}</small>}</dd></div>
        <div><dt>Support</dt><dd className="is-put">{levelPair(stock.support, stock.support2, 'S')}</dd></div>
        <div><dt>Resistance</dt><dd className="is-call">{levelPair(stock.resistance, stock.resistance2, 'R')}</dd></div>
        <div className="is-wide"><dt>Fut zone</dt><dd>{stock.zone ? <>{fmtPrice(stock.zone.low)}–{fmtPrice(stock.zone.high)} <small>{clockOf(stock.zone.from)}–{clockOf(stock.zone.to)}</small></> : <small>None</small>}</dd></div>
      </dl>}
      {!indexList && <RRPlan stock={stock} />}
      <TapePanel stock={stock} />
      {!indexList && full && stock.checks.length > 0 && (
        <section className="mf-popup__checks" aria-label="Why it ranks here">
          <h4>Why it ranks here</h4>
          <ul>
            {stock.checks.map(check => (
              <li key={check.id} className={check.pass == null ? 'is-unknown' : check.pass ? 'is-held' : 'is-open'}>
                <span className="mf-popup__mark" aria-hidden="true">{check.pass == null ? <MinusIcon size={12} /> : check.pass ? <CheckIcon size={12} /> : <XIcon size={12} />}</span>
                <span><b>{check.label}</b><small>{check.note}</small></span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {shown.pinned && stock.kind === 'index' && !indexList && (
        <IndexStocks symbol={stock.symbol} book={book} listed={listed} onOpen={symbol => focus.togglePin(symbol, 'tile')} />
      )}
      {shown.pinned ? (
        <footer className="mf-popup__foot">
          <span>{pcrText(stock)}Levels from the {expiryDisplay(stock.expiry).label} expiry</span>
        </footer>
      ) : (
        <p className="mf-popup__hint">Click to keep it open · {pcrText(stock)}levels from the {expiryDisplay(stock.expiry).label} expiry</p>
      )}
    </div>
  );
}

function SectorStocks({ flow, sectorId, pinned, onOpen, onClose }: { flow: MarketFlow; sectorId: string; pinned: boolean; onOpen: (symbol: string) => void; onClose: () => void }) {
  const sector = flow.sectors.find(item => item.id === sectorId) ?? null;
  const label = getThemeDirectory()?.sectors[sectorId]?.label ?? sector?.label ?? 'Sector';
  const bySymbol = new Map(flow.stocks.map(stock => [stock.symbol, stock]));
  const rows = (sector?.symbols ?? []).flatMap(symbol => {
    const stock = bySymbol.get(symbol);
    return stock && stock.kind !== 'index' ? [stock] : [];
  }).sort((a, b) => (b.changePct ?? -Infinity) - (a.changePct ?? -Infinity));
  const changes = rows.map(row => row.changePct).filter((value): value is number => value != null && Number.isFinite(value));
  const up = changes.filter(value => value > 0.05).length;
  const down = changes.filter(value => value < -0.05).length;
  const sorted = [...changes].sort((a, b) => a - b);
  const median = sorted.length === 0 ? null : sorted.length % 2 === 1 ? sorted[(sorted.length - 1) / 2] : (sorted[sorted.length / 2 - 1] + sorted[sorted.length / 2]) / 2;
  const book = { total: rows.length, rows, missing: 0, up, down, flat: changes.length - up - down, median };
  return (
    <>
      <header className="mf-popup__head">
        <span className="mf-popup__id">
          <b>{label}</b>
          <span>{sector ? `${sector.bullish} up · ${sector.bearish} down` : 'Stocks'}</span>
        </span>
        <span className="mf-popup__price"><ChangeText value={sector?.changePct} /></span>
        {pinned && <button type="button" className="mf-popup__tool mf-popup__close" aria-label="Close the detail" onClick={onClose}><XIcon size={16} /></button>}
      </header>
      <IndexStocks symbol={label} book={book} listed={rows.length > 0} onOpen={onOpen} />
    </>
  );
}

function IndexPicker({ flow, pinned, onOpen, onClose }: { flow: MarketFlow; pinned: boolean; onOpen: (symbol: string) => void; onClose: () => void }) {
  const order = ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'MIDCPNIFTY', 'SENSEX', 'BANKEX', 'NIFTYNXT50'];
  const indexes = flow.stocks.filter(stock => stock.kind === 'index' && stock.symbol in INDEX_MEMBERS)
    .sort((a, b) => order.indexOf(a.symbol) - order.indexOf(b.symbol));
  const [symbol, setSymbol] = useState(() => indexes.find(stock => stock.symbol === 'NIFTY')?.symbol ?? indexes[0]?.symbol ?? 'NIFTY');
  const current = indexes.find(stock => stock.symbol === symbol) ?? indexes[0] ?? null;
  const book = indexBook(current?.symbol ?? symbol, flow.stocks);
  return (
    <>
      <header className="mf-popup__head">
        <span className="mf-popup__id">
          <b>{current?.symbol ?? 'Indices'}</b>
          <span>{current?.name ?? 'Indices'} · stocks</span>
        </span>
        {current && (
          <span className="mf-popup__price">
            <b>₹{fmtPrice(current.spot)}</b>
            <ChangeText value={current.changePct} />
          </span>
        )}
        {pinned && <button type="button" className="mf-popup__tool mf-popup__close" aria-label="Close the detail" onClick={onClose}><XIcon size={16} /></button>}
      </header>
      <div className="mf-indexchips" role="tablist" aria-label="Indices">
        {indexes.map(item => (
          <button key={item.symbol} type="button" role="tab" aria-selected={item.symbol === (current?.symbol ?? symbol)} className={item.symbol === (current?.symbol ?? symbol) ? 'is-on' : ''} onClick={() => setSymbol(item.symbol)}>
            {item.symbol} <ChangeText value={item.changePct} />
          </button>
        ))}
      </div>
      <IndexStocks symbol={current?.symbol ?? symbol} book={book} listed={Boolean(book)} onOpen={onOpen} />
      {current && <TapePanel stock={current} />}
    </>
  );
}

function IndexStocks({ symbol, book, listed, onOpen }: { symbol: string; book: ReturnType<typeof indexBook>; listed: boolean; onOpen: (symbol: string) => void }) {
  if (!listed || !book) {
    return (
      <section className="mf-members" aria-label={`${symbol} stocks`}>
        <p className="mf-members__sum">Stocks in this index are not listed here yet.</p>
      </section>
    );
  }
  const median = book.median == null ? '—' : pctText(book.median);
  const off = book.missing > 0 ? ` · ${book.missing} not on this board` : '';
  return (
    <section className="mf-members" aria-label={`${symbol} stocks`}>
      <p className="mf-members__sum">{book.rows.length} of {book.total} · {book.up} up · {book.down} down · median {median}{off}</p>
      <ul className="mf-members__list">
        {book.rows.map(row => (
          <li key={row.symbol}>
            <button type="button" className="mf-members__row" onClick={() => onOpen(row.symbol)}>
              <span className="mf-members__sym">{row.symbol}</span>
              <ChangeText value={row.changePct} className="mf-members__pct" />
              <span className={`mf-members__bu mf-tone is-${row.side ?? 'flat'}`}>{buildUpText(row)}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

const pcrText = (stock: FlowStock) => (stock.options.pcr != null ? `PCR ${stock.options.pcr.toFixed(2)} · ` : '');

const levelPair = (first: FlowLevel | null, second: FlowLevel | null, letter: string) => {
  if (!first) return <small>None</small>;
  return <>{letter}1 {levelText(first.strike)}{second && <small> · {letter}2 {levelText(second.strike)}</small>}</>;
};

/**
 * The future through the window: candles from its minute closes, the base as a dashed
 * rule (the previous close for the day, the window's first candle for 1h and
 * 15m), the zone as a box over its time and price, and the option levels as
 * rules labelled at the right when they sit near the session's range.
 */
function MiniChart({ stock, window: win }: { stock: FlowStock; window: MarketFlow['window'] }) {
  const [ref, box] = useBox<HTMLDivElement>();
  const candles = windowCandles(stock);
  const note = stock.futures === 'pending' ? 'Loading future…' : stock.futures === 'failed' ? 'Could not load future' : stock.futures === 'unavailable' ? 'No future listed for this underlying' : candles.length < 2 ? 'Too few minutes yet for a line' : null;
  const { width: w, height: h } = box;
  let body = null;
  if (!note && w > 0 && h > 0) {
    const pad = { top: 8, right: 100, bottom: 18, left: 6 };
    let low = Infinity;
    let high = -Infinity;
    for (const candle of candles) { low = Math.min(low, candle.close); high = Math.max(high, candle.close); }
    const base = stock.fut?.priceFrom ?? null;
    if (base != null) { low = Math.min(low, base); high = Math.max(high, base); }
    if (stock.zone) { low = Math.min(low, stock.zone.low); high = Math.max(high, stock.zone.high); }
    const range = Math.max(high - low, (stock.fut?.price ?? stock.spot) * 0.002);
    const levels: Array<[string, FlowLevel]> = [];
    for (const [name, level] of [['S1', stock.support], ['S2', stock.support2], ['R1', stock.resistance], ['R2', stock.resistance2]] as Array<[string, FlowLevel | null]>) {
      if (level && level.strike >= low - range * 0.6 && level.strike <= high + range * 0.6) levels.push([name, level]);
    }
    const profile = stock.tape?.profile;
    const marks: Array<[string, number]> = profile
      ? ([['POC', profile.poc], ['VAH', profile.vah], ['VAL', profile.val]] as Array<[string, number]>).filter(([, price]) => price >= low - range * 0.6 && price <= high + range * 0.6)
      : [];
    for (const [, level] of levels) { low = Math.min(low, level.strike); high = Math.max(high, level.strike); }
    for (const [, price] of marks) { low = Math.min(low, price); high = Math.max(high, price); }
    const margin = (high - low) * 0.06 || range * 0.06;
    low -= margin; high += margin;
    const t0 = stock.fut?.from ?? candles[0].at;
    const t1 = candles[candles.length - 1].at + MINUTE;
    const x = (t: number) => pad.left + ((t - t0) / Math.max(1, t1 - t0)) * (w - pad.left - pad.right);
    const y = (price: number) => pad.top + (1 - (price - low) / (high - low)) * (h - pad.top - pad.bottom);
    const last = candles[candles.length - 1];
    // Candles from the minute closes: 5 minutes for a day, 1 minute for the short windows.
    const span = candles.length > 120 ? 5 : candles.length > 30 ? 2 : 1;
    const bars = candlesFromCloses(candles, span);
    const bw = Math.max(1.2, ((w - pad.left - pad.right) / Math.max(1, bars.length)) * 0.62);
    // Level tags are kept 12px apart at the right edge.
    const tags = [...levels.map(([name, level]) => ({ name: `${name} ${levelText(level.strike)}`, y: y(level.strike), cls: name.startsWith('S') ? 'is-put' : 'is-call' })),
      ...marks.map(([name, price]) => ({ name: `${name} ${fmtPrice(price)}`, y: y(price), cls: 'is-profile' })),
      ...(base != null ? [{ name: win === 'day' ? `Fut prev ${fmtPrice(base)}` : `Fut from ${fmtPrice(base)}`, y: y(base), cls: 'is-base' }] : [])].sort((a, b) => a.y - b.y);
    // Tags stay 14px apart (they touched at 12px: "Prev 1990.60" sat on "S2 1900").
    for (let i = 1; i < tags.length; i++) if (tags[i].y - tags[i - 1].y < 14) tags[i].y = tags[i - 1].y + 14;
    const ticks = [t0, t0 + (t1 - t0) / 2, t1];
    body = (
      <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} role="img" aria-label={`${stock.symbol} future, ${candles.length} minutes, from ${fmtPrice(candles[0].close)} to ${fmtPrice(last.close)}`}>
        {stock.zone && stock.zone.to > t0 && (
          <rect className="mf-mini__zone" x={x(Math.max(t0, stock.zone.from))} width={Math.max(3, x(Math.min(t1, stock.zone.to)) - x(Math.max(t0, stock.zone.from)))}
            y={y(stock.zone.high)} height={Math.max(3, y(stock.zone.low) - y(stock.zone.high))} rx="2" />
        )}
        {levels.map(([name, level]) => <line key={name} className={`mf-mini__level ${name.startsWith('S') ? 'is-put' : 'is-call'}`} x1={pad.left} x2={w - pad.right + 4} y1={y(level.strike)} y2={y(level.strike)} />)}
        {marks.map(([name, price]) => <line key={name} className={`mf-mini__level is-profile${name === 'POC' ? ' is-poc' : ''}`} x1={pad.left} x2={w - pad.right + 4} y1={y(price)} y2={y(price)} />)}
        {base != null && <line className="mf-mini__base" x1={pad.left} x2={w - pad.right + 4} y1={y(base)} y2={y(base)} />}
        {bars.map(bar => {
          const cx = x(bar.at + (span * MINUTE) / 2);
          return (
            <g key={bar.at} className={bar.close >= bar.open ? 'is-up' : 'is-down'}>
              <line className="mf-mini__wick" x1={cx} x2={cx} y1={y(bar.high)} y2={y(bar.low)} />
              <rect className="mf-mini__body" x={cx - bw / 2} width={bw} y={y(Math.max(bar.open, bar.close))} height={Math.max(1, Math.abs(y(bar.open) - y(bar.close)))} />
            </g>
          );
        })}
        <circle className="mf-mini__dot" cx={x(last.at + MINUTE)} cy={y(last.close)} r="3" />
        {tags.map(tag => <text key={tag.name} className={`mf-mini__tag ${tag.cls}`} x={w - pad.right + 8} y={tag.y + 3.5}>{tag.name}</text>)}
        {ticks.map((t, i) => <text key={i} className="mf-mini__time" x={x(t)} y={h - 4} textAnchor={i === 0 ? 'start' : i === 2 ? 'end' : 'middle'}>{clockOf(t)}</text>)}
      </svg>
    );
  }
  return <div className="mf-mini" ref={ref}>{note ? <p className="mf-mini__note">{note}</p> : body}</div>;
}
