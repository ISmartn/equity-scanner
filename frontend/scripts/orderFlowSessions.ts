/**
 * A stored Order Flow session, as the replay scripts read it, and the board's
 * inputs at any one minute of it. Shared by orderFlowReplay.ts (the settings
 * grid) and orderFlowExportTriggers.ts (the backtest's trigger stream).
 *
 * What a session needs, and where it comes from:
 * - futures candles with open interest: the trigger log's candle files
 *   (backend/data/order_flow_signals/<date>/candles). The minute bars in
 *   trading.db carry no open interest, so they cannot stand in.
 * - the future's previous close and open interest (the day window's base):
 *   backed out of the logged triggers' frozen readings (price and open
 *   interest change against the price and open interest they were read at).
 *   Both are facts of the previous session, so using them from the first
 *   minute is not a look ahead.
 * - option levels and spot: the session's market files when they were kept
 *   (only the latest session's are); otherwise each stock's levels, spot gap
 *   and spot previous close from its logged triggers, which leaves the
 *   option-writers check unmeasured on those sessions.
 */
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { basename, join, resolve } from 'node:path';
import type { SignalContext, FlowSignal } from '@/order-flow/features/market-flow/flowSignals.ts';
import { parseMarketFile, type ContractMarket, type ContractQuote, type ContractSeries } from '@/order-flow/features/options-scanner/contractScanModel';
import type { FuturesSeries } from '@/order-flow/features/options-scanner/futuresModel';
import type { Underlying } from '@/order-flow/lib/underlyings';

export const MINUTE = 60_000;
export const ROOT = resolve(process.cwd(), existsSync(join(process.cwd(), 'src/order-flow')) ? '..' : '.');
export const SIGNALS_DIR = join(ROOT, 'backend/data/order_flow_signals');
export const MARKET_DIR = join(ROOT, 'backend/data/order_flow/upstox');
export const UNDERLYINGS = join(ROOT, 'frontend/public/underlyings.json');
/** A session is replayed only when this share of its stocks has a previous close and open interest. */
export const MIN_COVERAGE = 0.9;

export type Candle = { at: number; close: number; oi: number };
export type LoggedSignal = Omit<FlowSignal, 'context'> & { context?: SignalContext };

export const readJson = <T>(path: string): T => JSON.parse(readFileSync(path, 'utf8')) as T;
export const median = (values: number[]) => {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = sorted.length >> 1;
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
};
export const push = <K, V>(map: Map<K, V[]>, key: K, value: V) => { const list = map.get(key); if (list) list.push(value); else map.set(key, [value]); };

export interface SessionData {
  date: string;
  candles: Map<string, Candle[]>;
  prev: Map<string, { close: number; oi: number }>;
  /** Each stock's logged readings, oldest first: levels, spot gap and spot previous close for a session without market files. */
  contexts: Map<string, SignalContext[]>;
  logged: LoggedSignal[];
  /** The session's market files by time, or null when none were kept. */
  markets: Array<{ at: number; path: string }> | null;
  coverage: number;
}

/** The previous close and open interest the board read against, backed out of each logged day-window reading. */
function impliedPrev(signals: readonly LoggedSignal[], candles: ReadonlyMap<string, Candle[]>) {
  const closes = new Map<string, number[]>();
  const ois = new Map<string, number[]>();
  for (const signal of signals) {
    const c = signal.context;
    if (!c || c.window !== 'day' || c.changePct == null || !(c.seenPrice > 0)) continue;
    push(closes, signal.symbol, c.seenPrice / (1 + c.changePct / 100));
    if (c.oiChangePct == null) continue;
    let match: Candle | null = null;
    for (const candle of candles.get(signal.symbol) ?? []) {
      if (candle.at + MINUTE > c.seenAt) break;
      if (Math.abs(candle.close - c.seenPrice) < 1e-6) match = candle;
    }
    if (match) push(ois, signal.symbol, match.oi / (1 + c.oiChangePct / 100));
  }
  const prev = new Map<string, { close: number; oi: number }>();
  for (const [symbol, list] of closes) {
    const close = median(list);
    const oi = median(ois.get(symbol) ?? []);
    if (close != null && oi != null) prev.set(symbol, { close, oi: Math.round(oi) });
  }
  return prev;
}

export function loadSession(date: string): SessionData {
  const dir = join(SIGNALS_DIR, date);
  const candles = new Map<string, Candle[]>();
  const candleDir = join(dir, 'candles');
  if (existsSync(candleDir)) {
    for (const file of readdirSync(candleDir)) {
      if (!file.endsWith('.json')) continue;
      const rows = readJson<Array<[number, number, number]>>(join(candleDir, file));
      candles.set(basename(file, '.json'), rows.map(([at, close, oi]) => ({ at, close, oi })).sort((a, b) => a.at - b.at));
    }
  }
  const logged = Object.values(readJson<Record<string, LoggedSignal>>(join(dir, 'signals.json')));
  const contexts = new Map<string, SignalContext[]>();
  for (const signal of logged) if (signal.context) push(contexts, signal.symbol, signal.context);
  for (const list of contexts.values()) list.sort((a, b) => a.seenAt - b.seenAt);
  const prev = impliedPrev(logged, candles);
  const marketDir = join(MARKET_DIR, date);
  const files = existsSync(marketDir) ? readdirSync(marketDir).filter(name => /^\d{4}\.json$/.test(name)) : [];
  const markets = files.length
    ? files.map(name => ({ at: Date.parse(`${date}T${name.slice(0, 2)}:${name.slice(2, 4)}:00+05:30`), path: join(marketDir, name) })).sort((a, b) => a.at - b.at)
    : null;
  const withCandles = [...candles.keys()].filter(symbol => (candles.get(symbol)?.length ?? 0) > 0);
  return { date, candles, prev, contexts, logged, markets, coverage: withCandles.length ? withCandles.filter(symbol => prev.has(symbol)).length / withCandles.length : 0 };
}

const quote = (strike: number, side: 'CE' | 'PE', oi: number): ContractQuote => ({
  strike, side, ltp: 0, prevClose: null, oi, prevOi: null, volume: 0, prevVolumeLots: null, avgPrice: 0, iv: null,
  bid: 0, ask: 0, bidQty: 0, askQty: 0, dayHigh: null, dayLow: null, lastTradeAt: null, delta: null,
});

/**
 * A market file stood in for by each stock's latest logged reading at or
 * before `t`: its levels, and spot as the future less the gap read then.
 *
 * `strict`: before a stock's first logged reading its option levels are not
 * known yet, so it carries none (no target), and only the spot gap and spot
 * previous close of that first reading are borrowed, which keeps it on the
 * board. Without `strict` (the settings grid, as it always ran) the first
 * reading's levels are used from the open, which borrows option levels from
 * later in the session.
 */
export function syntheticMarket(session: SessionData, t: number, futureClose: (symbol: string) => number | null, kinds: ReadonlyMap<string, Underlying['kind']>, strict = false): ContractMarket {
  const series: ContractSeries[] = [];
  for (const [symbol, list] of session.contexts) {
    const fut = futureClose(symbol);
    if (fut == null) continue;
    let ctx = list[0];
    let known = false;
    for (const item of list) { if (item.seenAt > t) break; ctx = item; known = true; }
    const quotes: ContractQuote[] = [];
    if (known || !strict) {
      const { support, support2, resistance, resistance2 } = ctx.levels;
      if (support != null) quotes.push(quote(support, 'PE', 2));
      if (support2 != null) quotes.push(quote(support2, 'PE', 1));
      if (resistance != null) quotes.push(quote(resistance, 'CE', 2));
      if (resistance2 != null) quotes.push(quote(resistance2, 'CE', 1));
    }
    series.push({
      symbol, kind: kinds.get(symbol) ?? ctx.kindOfUnderlying, expiry: ctx.expiry, lot: ctx.lot, lotSource: 'catalogue', at: t,
      spot: fut - (ctx.seenPrice - ctx.spot), spotPrevClose: ctx.prevClose, atm: null, quotes,
    });
  }
  return { at: t, date: session.date, series, minutes: [] };
}

export interface MinuteInputs { t: number; market: ContractMarket; futures: Map<string, FuturesSeries | null> }

/**
 * The board's inputs minute by minute, oldest first. At minute `t` a future
 * carries only the candles that had closed by then (`at + 1 min <= t`) and
 * the latest market file stamped at or before `t`: nothing later is visible.
 */
export function* sessionMinutes(session: SessionData, universeAll: readonly Underlying[], options: { strict?: boolean } = {}): Generator<MinuteInputs & { universe: Underlying[]; symbols: string[] }> {
  const symbols = [...session.candles.keys()].filter(symbol => session.prev.has(symbol) && (session.candles.get(symbol)?.length ?? 0) > 0);
  const inSession = new Set(symbols);
  const universe = universeAll.filter(item => inSession.has(item.symbol));
  const kinds = new Map(universeAll.map(item => [item.symbol, item.kind]));
  const expiryOf = (symbol: string) => session.contexts.get(symbol)?.[0]?.expiry ?? '';

  let start = Infinity;
  let end = -Infinity;
  for (const symbol of symbols) {
    const list = session.candles.get(symbol)!;
    start = Math.min(start, list[0].at + MINUTE);
    end = Math.max(end, list[list.length - 1].at + MINUTE);
  }
  const cursor = new Map(symbols.map(symbol => [symbol, 0]));
  let marketIndex = -1;
  let market: ContractMarket | null = null;
  for (let t = start; t <= end; t += MINUTE) {
    const futures = new Map<string, FuturesSeries | null>();
    const closes = new Map<string, number>();
    for (const symbol of symbols) {
      const list = session.candles.get(symbol)!;
      let n = cursor.get(symbol)!;
      while (n < list.length && list[n].at + MINUTE <= t) n++;
      cursor.set(symbol, n);
      const prev = session.prev.get(symbol)!;
      const expiry = expiryOf(symbol);
      futures.set(symbol, { symbol, contractDate: expiry, months: [expiry], prevClose: prev.close, prevOi: prev.oi, candles: list.slice(0, n) });
      if (n > 0) closes.set(symbol, list[n - 1].close);
    }
    if (session.markets) {
      let next = marketIndex;
      while (next + 1 < session.markets.length && session.markets[next + 1].at <= t) next++;
      // Before the first stored file there is nothing to read: strict skips the minute, the grid borrows the first file.
      if (next < 0) { if (options.strict) continue; next = 0; }
      if (next !== marketIndex || !market) { market = parseMarketFile(readJson(session.markets[next].path)); marketIndex = next; }
    } else {
      market = syntheticMarket(session, t, symbol => closes.get(symbol) ?? null, kinds, options.strict);
    }
    if (!market) continue;
    yield { t, market, futures, universe, symbols };
  }
}

export function loadUniverse(): { universe: Underlying[]; sectorLabels: Record<string, string> } {
  const payload = readJson<{ underlyings: Underlying[]; themes?: { sectors?: Record<string, { label: string }> } }>(UNDERLYINGS);
  return {
    universe: payload.underlyings.filter(item => item && typeof item.symbol === 'string' && item.lot > 0),
    sectorLabels: Object.fromEntries(Object.entries(payload.themes?.sectors ?? {}).map(([id, value]) => [id, value.label])),
  };
}
