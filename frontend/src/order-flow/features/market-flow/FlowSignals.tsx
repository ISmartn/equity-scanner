import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { BellIcon, XIcon } from '@/order-flow/assets/svg/icons';
import { CapsuleSegmented } from '@/order-flow/components/common/CapsuleSegmented';
import { fmtPrice } from '@/order-flow/utils/formatters';
import type { FlowFocus } from './flowFocus';
import { loadSignals, pnlOf, priceOf, reconcileSignals, saveSignals, STALE_AFTER_MINUTES, type FlowSignal, type SignalPlan, type TriggerGate } from './flowSignals';
import { clockOf, FLOW_RR_SETTINGS, type FlowStock, type MarketFlow } from './marketFlowModel';
import { loadGate, saveGate, type MomentumBoard } from './momentumRR';
import { useSignalRecorder } from './signalRecorder';

type Filter = 'all' | 'buy' | 'sell';
type Status = 'active' | 'holding' | 'closed' | 'missed';

/** Where a trigger stands: live, watched on after the board decided to continue, or done. */
export const statusOf = (signal: FlowSignal): Status => (signal.state === 'active' ? 'active' : signal.decision === 'continued' ? 'holding' : signal.decision === 'missed' ? 'missed' : 'closed');
const isLive = (signal: FlowSignal) => { const status = statusOf(signal); return status === 'active' || status === 'holding'; };
/** How a stale trigger ended, from the entry to where the board closed it: a win, a loss, or flat. A missed or still-held one has no result. */
export type Result = 'win' | 'loss' | 'flat';
export const resultOf = (signal: FlowSignal): Result | null => {
  if (statusOf(signal) !== 'closed' || signal.decidedPrice == null) return null;
  const { points } = pnlOf(signal, signal.decidedPrice);
  return points > 0 ? 'win' : points < 0 ? 'loss' : 'flat';
};
const RESULT_TEXT = { win: '✓ Success', loss: '✕ Fail', flat: '− Flat' } as const;
const PANE_ID = 'mf-signals';

/**
 * The session's trigger log, kept in this browser and rebuilt against every new reading of the board.
 * With the R:R gate on, a new trigger needs the live scan's momentum board to have the stock qualified
 * the same way; the gate is read as it stands at each board reading, so a held zone gets another look
 * at the next one.
 */
export function useFlowSignals(flow: MarketFlow | null, board: MomentumBoard) {
  const [store, setStore] = useState(() => loadSignals() ?? { date: '', readAt: 0, signals: [] as FlowSignal[], dismissed: [] as string[] });
  const [gateOn, setGateOn] = useState(loadGate);
  const gateRef = useRef<TriggerGate | null>(null);
  gateRef.current = gateOn ? board : null;
  useEffect(() => {
    if (!flow) return;
    const gate = gateRef.current;
    setStore(current => {
      const base = current.date === flow.date ? current : { date: flow.date, readAt: 0, signals: [], dismissed: [] };
      const signals = reconcileSignals(base.signals, flow, Date.now(), base.dismissed, { gate });
      return base === current && signals === current.signals ? current : { ...base, signals };
    });
  }, [flow]);
  const setGate = useCallback((on: boolean) => { saveGate(on); setGateOn(on); }, []);
  useEffect(() => { if (store.date) saveSignals(store); }, [store]);
  const markRead = useCallback(() => setStore(current => ({ ...current, readAt: Date.now() })), []);
  const clear = useCallback(() => setStore(current => ({ ...current, readAt: Date.now(), signals: [], dismissed: [...current.dismissed, ...current.signals.map(signal => signal.id)] })), []);
  const { failed } = useSignalRecorder(flow, store.date, store.signals);
  const unread = store.signals.reduce((n, signal) => n + (signal.updatedAt > store.readAt ? 1 : 0), 0);
  return { signals: store.signals, readAt: store.readAt, unread, markRead, clear, saveFailed: failed, gateOn, setGate, gateLive: board.live };
}

type Signals = ReturnType<typeof useFlowSignals>;

/** The bell in the page bar and the pane it opens: every buy, sell and stale trigger of the session, newest first. */
export function FlowSignals({ signals: log, focus, flow }: { signals: Signals; focus: FlowFocus; flow: MarketFlow | null }) {
  const { signals, unread, markRead, clear, saveFailed, gateOn, setGate, gateLive } = log;
  const [open, setOpen] = useState(false);
  const [top, setTop] = useState(0);
  const [filter, setFilter] = useState<Filter>('all');
  const bellRef = useRef<HTMLButtonElement>(null);
  const close = useCallback(() => setOpen(false), []);

  // While the pane is open, what lands in it is read.
  useEffect(() => { if (open && unread > 0) markRead(); }, [open, unread, markRead]);
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  const toggle = () => {
    if (!open) setTop(Math.round(bellRef.current?.getBoundingClientRect().bottom ?? 0) + 8);
    setOpen(!open);
  };
  // Live and stale triggers are always on screen in two panels; Buy and Sell narrow both.
  const counts = useMemo(() => {
    const c = { all: signals.length, buy: 0, sell: 0 };
    for (const signal of signals) c[signal.kind]++;
    return c;
  }, [signals]);
  const shown = signals.filter(signal => filter === 'all' || signal.kind === filter);
  const liveShown = shown.filter(isLive);
  const staleShown = shown.filter(signal => !isLive(signal));
  const tally = useMemo(() => {
    const t = { win: 0, loss: 0 };
    for (const signal of staleShown) { const r = resultOf(signal); if (r === 'win' || r === 'loss') t[r]++; }
    return t;
  }, [staleShown]);
  const stocks = useMemo(() => new Map((flow?.stocks ?? []).map(stock => [stock.symbol, stock])), [flow]);

  const row = (signal: FlowSignal) => <SignalRow key={signal.id} signal={signal} stock={stocks.get(signal.symbol) ?? null} fresh={signal.updatedAt > log.readAt} focus={focus} />;

  return (
    <>
      <button ref={bellRef} type="button" className={`mf-bell${unread ? ' has-unread' : ''}`} aria-label={unread ? `Notifications, ${unread} new` : 'Notifications'}
        aria-expanded={open} aria-controls={PANE_ID} title="Notifications" onClick={toggle}>
        <BellIcon size={18} />
        {unread > 0 && <span className="mf-bell__count" aria-hidden="true">{unread > 99 ? '99+' : unread}</span>}
      </button>
      {open && (
        <aside id={PANE_ID} className="mf-signals" style={{ top }} aria-label="Notifications">
          <header className="mf-signals__head">
            <h2>Notifications</h2>
            {signals.length > 0 && <button type="button" className="mf-signals__clear" onClick={clear}>Clear</button>}
            <button type="button" className="mf-popup__tool" aria-label="Close notifications" onClick={close}><XIcon size={16} /></button>
          </header>
          <CapsuleSegmented<Filter> options={[
            { value: 'all', label: 'All', count: counts.all, title: `All notifications (${counts.all})` },
            { value: 'buy', label: 'Buy', count: counts.buy, title: `Buy triggers, live and stale (${counts.buy})` },
            { value: 'sell', label: 'Sell', count: counts.sell, title: `Sell triggers, live and stale (${counts.sell})` },
          ]} value={filter} onChange={setFilter} ariaLabel="Show" groupId="flow-signals" size="panel" fill className="mf-signals__filter" />
          <label className="mf-signals__gate" title="A new trigger needs the live scan to have the stock qualified the same way: fresh positioning, sustained flow, a tight stop and at least 2R to the nearest obstacle">
            <input type="checkbox" checked={gateOn} onChange={event => setGate(event.target.checked)} />
            <span>R:R gate</span>
            {gateOn && <small className={gateLive ? 'is-live' : 'is-warn'}>{gateLive ? 'live scan on' : 'live scan not running: no new triggers'}</small>}
          </label>
          {signals.length ? (
            <div className="mf-signals__cols">
              <section className="mf-signals__col" aria-label="Live triggers">
                <h3 className="mf-signals__group">Live <b>{liveShown.length}</b></h3>
                {liveShown.length
                  ? <ol className="mf-signals__list">{liveShown.map(row)}</ol>
                  : <p className="mf-signals__empty">Nothing live{filter === 'all' ? '' : ` on the ${filter} side`}.</p>}
              </section>
              <section className="mf-signals__col is-stale" aria-label="Stale triggers">
                <h3 className="mf-signals__group is-stale">Stale <b>{staleShown.length}</b>
                  <span className="mf-signals__tally" title="Closed in profit, and closed at a loss, from the middle of the entry zone">
                    <span className="is-win">✓ {tally.win}</span><span className="is-loss">✕ {tally.loss}</span>
                  </span></h3>
                {staleShown.length
                  ? <ol className="mf-signals__list">{staleShown.map(row)}</ol>
                  : <p className="mf-signals__empty">Nothing stale{filter === 'all' ? '' : ` on the ${filter} side`}.</p>}
              </section>
            </div>
          ) : (
            <p className="mf-signals__empty">No triggers yet. A zone read on the bullish side is a buy, on the bearish side a sell.</p>
          )}
          <p className={`mf-signals__note${saveFailed ? ' is-warn' : ''}`}>
            {saveFailed ? 'Could not save to the server; trying again with the next reading. ' : 'Every trigger is saved on the server for backtests; Clear only empties this list. '}
          </p>
          <details className="mf-signals__how">
            <summary>How triggers work</summary>
          <p className="mf-signals__note">
            Entry is the zone, the stop its far edge, the target the first option level past it. Stale once the side turns, the zone is replaced, the stop or target is hit, or after {STALE_AFTER_MINUTES} minutes; the board then decides to close or continue it and says why. Profit and loss are from the middle of the entry zone.
          </p>
          <p className="mf-signals__note">
            No trigger is raised on short covering or long unwinding, or when the stop is closer than {FLOW_RR_SETTINGS.minStopAtr1m}× the average 1-minute move or {FLOW_RR_SETTINGS.minStopPct}% of the price. With the R:R gate on, the live scan must also agree; its plan, on the cash price, is shown under the trigger.
          </p>
          </details>
        </aside>
      )}
    </>
  );
}

const signedNumber = (value: number, digits = 2) => `${value > 0 ? '+' : value < 0 ? '−' : ''}${Math.abs(value).toFixed(digits)}`;
const rupees = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 });
const signedRupees = (value: number) => `${value > 0 ? '+' : value < 0 ? '−' : ''}₹${rupees.format(Math.abs(Math.round(value)))}`;
const toneOfPnl = (value: number) => (value > 0 ? 'is-up' : value < 0 ? 'is-down' : '');
const CLOSED_BY = { call: 'Closed', stop: 'Stopped out', target: 'Target hit' } as const;

/** What a trade made from the entry to a price, as words: points, %, and a lot. */
function Pnl({ signal, price }: { signal: FlowSignal; price: number }) {
  const pnl = pnlOf(signal, price);
  return (
    <span className={`mf-signal__pnl ${toneOfPnl(pnl.points)}`}>
      {signedNumber(pnl.points)} pts · {signedNumber(pnl.pct)}% · {signedRupees(pnl.perLot)}<small>/lot</small>
    </span>
  );
}

/** The live scan's plan that let the trigger through, on the cash price. */
function PlanLine({ plan }: { plan: SignalPlan }) {
  return (
    <p className="mf-signal__rr" title="The live scan's plan when the trigger was raised; levels on the cash price">
      <b>{plan.rr != null ? `${plan.rr.toFixed(1)}R` : 'R:R'}</b> {plan.setup ?? ''}{plan.horizon === 'swing' ? ' · swing' : ''}
      {plan.stop != null && <> · cash stop {fmtPrice(plan.stop)}</>}
      {plan.target1 != null && <> · T1 {fmtPrice(plan.target1)}</>}
      {plan.score != null && <small> · score {Math.round(plan.score)}</small>}
    </p>
  );
}

/**
 * A row lights its stock on the board and opens the same detail a tile does
 * (hover or keyboard focus to preview, click to keep it open). A trigger that
 * went stale carries the board's decision, close or continue, and why.
 */
function SignalRow({ signal, stock, fresh, focus }: { signal: FlowSignal; stock: FlowStock | null; fresh: boolean; focus: FlowFocus }) {
  const status = statusOf(signal);
  const tone = signal.kind === 'buy' ? 'is-up' : 'is-down';
  const lit = useRef(false);
  const enter = () => { lit.current = true; focus.hoverSymbol(signal.symbol, 'tile'); };
  const leave = () => { if (lit.current) { lit.current = false; focus.hoverSymbol(null, 'tile'); } };
  // A row that goes away (filter, clear, the pane closing) under the pointer lets the detail go.
  useEffect(() => leave, []); // eslint-disable-line react-hooks/exhaustive-deps
  const pin = () => focus.togglePin(signal.symbol, 'tile');
  const chip = status === 'active' ? [tone, signal.kind === 'buy' ? 'Buy' : 'Sell'] : status === 'holding' ? [tone, 'Holding'] : status === 'closed' ? ['is-stale', 'Closed'] : ['is-stale', 'Stale'];
  const now = stock && stock.futures === 'read' ? priceOf(stock) : null;
  const lean = status === 'holding' ? 'continue' : 'close';
  const result = resultOf(signal);
  return (
    <li className={`mf-signal ${tone} is-${status}${result ? ` is-${result}` : ''}${fresh ? ' is-fresh' : ''}`} tabIndex={0}
      aria-label={`${signal.symbol} ${status === 'active' ? signal.kind : status}${result ? `, ${result === 'win' ? 'success' : result === 'loss' ? 'fail' : 'flat'}` : ''}: show detail`}
      onPointerEnter={enter} onPointerLeave={leave} onFocus={enter} onBlur={leave}
      onClick={pin}
      onKeyDown={event => { if (event.target === event.currentTarget && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); pin(); } }}>
      <div className="mf-signal__top">
        <span className={`mf-signal__kind ${chip[0]}`}>{chip[1]}</span>
        <b className="mf-signal__sym" title={stock?.name ? `${signal.symbol} · ${stock.name}` : signal.symbol}>{signal.symbol}</b>
        {status !== 'active' && status !== 'holding' && <small className="mf-signal__was">was {signal.kind}</small>}
        {status === 'missed' && <span className="mf-signal__result is-flat" title="First read after it had already gone stale: never in play">Missed</span>}
        {result && signal.decidedPrice != null && <span className={`mf-signal__result is-${result}`} title={`Closed ${signedNumber(pnlOf(signal, signal.decidedPrice).points)} pts from the entry`}>{RESULT_TEXT[result]}</span>}
        <time className="mf-signal__time" dateTime={new Date(signal.triggeredAt).toISOString()} title="When the zone completed">{clockOf(signal.triggeredAt)}</time>
      </div>
      <dl className="mf-signal__levels">
        <div><dt>Fut entry</dt><dd>{fmtPrice(signal.entryLow)}–{fmtPrice(signal.entryHigh)}</dd></div>
        <div><dt>Fut stop</dt><dd className="is-stop">{fmtPrice(signal.stop)}</dd></div>
        <div><dt>Target</dt><dd className="is-target">{signal.target ? <>{fmtPrice(signal.target.price)} <small>{signal.target.name}</small></> : '—'}</dd></div>
      </dl>
      {signal.context?.plan && <PlanLine plan={signal.context.plan} />}
      {signal.state === 'stale' && signal.staleReason && (
        <p className="mf-signal__why">{signal.staleReason}{signal.staleAt != null && <> · {clockOf(signal.staleAt)}</>}</p>
      )}
      {status === 'holding' && signal.hold && signal.decidedPrice != null && (
        <div className={`mf-signal__decide is-${lean}`}>
          <p className="mf-signal__advice"><b>Decision: continue.</b> {signal.decisionWhy}</p>
          <p className="mf-signal__plan">
            Since {signal.decidedAt != null ? clockOf(signal.decidedAt) : ''} at fut {fmtPrice(signal.decidedPrice)}. Watching {signal.hold.stop != null ? <>fut stop <b>{fmtPrice(signal.hold.stop)}</b>{signal.outcome === 'target' && ' (the entry)'}</> : 'no stop'}{' and '}
            {signal.hold.target ? <>target <b>{fmtPrice(signal.hold.target.price)}</b> <small>{signal.hold.target.name}</small></> : 'no target'}; closes when one is reached.
          </p>
          {now != null && <p className="mf-signal__plan">Fut now {fmtPrice(now)} <Pnl signal={signal} price={now} /></p>}
        </div>
      )}
      {status === 'closed' && signal.decidedPrice != null && signal.closedBy && (
        <div className={`mf-signal__decide is-${lean}`}>
          {signal.closedBy === 'call' && <p className="mf-signal__advice"><b>Decision: close.</b> {signal.decisionWhy}</p>}
          {signal.closedBy !== 'call' && signal.decisionWhy && <p className="mf-signal__plan">Continued: {signal.decisionWhy}</p>}
          <p className="mf-signal__plan">
            {CLOSED_BY[signal.closedBy]} at fut {fmtPrice(signal.decidedPrice)}{signal.decidedAt != null && <> · {clockOf(signal.decidedAt)}</>} <Pnl signal={signal} price={signal.decidedPrice} />
          </p>
        </div>
      )}
    </li>
  );
}
