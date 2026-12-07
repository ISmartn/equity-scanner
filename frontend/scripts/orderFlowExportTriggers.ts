/**
 * The backtest's trigger stream: the board's own reading (buildMarketFlow)
 * and trigger log (reconcileSignals), at the live settings, run minute by
 * minute over the stored sessions in strict point-in-time mode, with every
 * trigger's full reading frozen at the minute it was first raised.
 *
 * Nothing in a record is read later than its `seenAt`, except the lifecycle
 * fields (stale, decision, close), which reconcileSignals itself wrote at
 * the minute they happened, from the candles closed by then.
 *
 * Output, one directory for the backtest (backend/data/order_flow_backtest):
 * - triggers.jsonl: one trigger a line.
 * - breadth.json: per session and minute, how many stocks read bullish,
 *   bearish and rangebound, and the median futures change: the regime.
 *
 * Run from the repo root: npm run order-flow:export -- [--sessions d1,d2] [--include-partial]
 */
import { existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { buildMarketFlow, DEFAULT_FLOW_SETTINGS, ZONE_SPAN_MINUTES, type FlowStock, type MarketFlow } from '@/order-flow/features/market-flow/marketFlowModel.ts';
// The extension is spelled out: FlowSignals.tsx sits beside it and the bundler can pick the wrong one.
import { reconcileSignals, STALE_AFTER_MINUTES, type FlowSignal } from '@/order-flow/features/market-flow/flowSignals.ts';
import { loadSession, loadUniverse, median, MIN_COVERAGE, ROOT, sessionMinutes, SIGNALS_DIR } from './orderFlowSessions';

const OUT_DIR = join(ROOT, 'backend/data/order_flow_backtest');

function parseArgs(argv: string[]) {
  const get = (name: string) => { const i = argv.indexOf(`--${name}`); return i >= 0 ? argv[i + 1] : undefined; };
  return { sessions: get('sessions')?.split(',') ?? null, partial: argv.includes('--include-partial') };
}

const reading = (r: FlowStock['fut']) => (r ? { priceChangePct: r.priceChangePct, oiChangePct: r.oiChangePct, buildUp: r.buildUp } : null);
const level = (l: FlowStock['support']) => (l ? { strike: l.strike, distancePct: l.distancePct } : null);

/** Everything the board knew about a stock, and about the board, the minute a trigger was raised. */
function snapshot(stock: FlowStock, flow: MarketFlow) {
  const sideList = stock.side === 'bullish' ? flow.bullish : flow.bearish;
  const sector = flow.sectors.find(item => item.id === stock.sector);
  const featured = (stock.side === 'bullish' ? flow.featured.bullish : flow.featured.bearish).some(item => item.symbol === stock.symbol);
  return {
    price: stock.fut?.price ?? null, spot: stock.spot, spotChangePct: stock.spotChangePct,
    changePct: stock.changePct, oiChangePct: stock.oiChangePct, buildUp: stock.buildUp, side: stock.side,
    fut: reading(stock.fut), futHour: reading(stock.futHour), futQuarter: reading(stock.futQuarter),
    strength: stock.strength, rank: stock.rank, sideCount: sideList.length, featured,
    checks: Object.fromEntries(stock.checks.map(check => [check.id, check.pass])),
    options: stock.options,
    support: level(stock.support), support2: level(stock.support2), resistance: level(stock.resistance), resistance2: level(stock.resistance2),
    zone: stock.zone,
    sectorLean: sector?.lean ?? null, sectorChangePct: sector?.changePct ?? null, sectorCount: sector?.count ?? null,
    board: { bullish: flow.bullish.length, bearish: flow.bearish.length, rangebound: flow.rangebound.length, read: flow.futures.read },
  };
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  const { universe, sectorLabels } = loadUniverse();
  const dates = (args.sessions ?? readdirSync(SIGNALS_DIR).filter(name => /^\d{4}-\d{2}-\d{2}$/.test(name))).sort();
  mkdirSync(OUT_DIR, { recursive: true });
  const lines: string[] = [];
  const breadth: Record<string, Array<[number, number, number, number, number | null]>> = {};
  const sessions: Array<Record<string, unknown>> = [];

  for (const date of dates) {
    if (!existsSync(join(SIGNALS_DIR, date, 'signals.json'))) { console.log(`${date}: skipped, no trigger log`); continue; }
    const session = loadSession(date);
    if (session.coverage < MIN_COVERAGE && !args.partial) {
      console.log(`${date}: skipped, only ${Math.round(session.coverage * 100)}% of stocks have a previous close and open interest`);
      continue;
    }
    const began = Date.now();
    let signals: FlowSignal[] = [];
    const frozen = new Map<string, ReturnType<typeof snapshot>>();
    const minutes: Array<[number, number, number, number, number | null]> = [];
    let lastT = 0;
    for (const { t, market, futures, universe: inSession } of sessionMinutes(session, universe, { strict: true })) {
      const flow = buildMarketFlow(market, futures, inSession, sectorLabels, DEFAULT_FLOW_SETTINGS, { now: t, zoneSpanMinutes: ZONE_SPAN_MINUTES });
      signals = reconcileSignals(signals, flow, t, [], { staleAfterMinutes: STALE_AFTER_MINUTES, maxSignals: Infinity });
      const bySymbol = new Map(flow.stocks.map(stock => [stock.symbol, stock]));
      for (const signal of signals) {
        if (frozen.has(signal.id)) continue;
        const stock = bySymbol.get(signal.symbol);
        if (stock) frozen.set(signal.id, snapshot(stock, flow));
      }
      const changes = flow.stocks.flatMap(stock => (stock.source === 'futures' && stock.changePct != null ? [stock.changePct] : []));
      minutes.push([t, flow.bullish.length, flow.bearish.length, flow.rangebound.length, median(changes)]);
      lastT = t;
    }
    breadth[date] = minutes;
    for (const signal of signals) {
      lines.push(JSON.stringify({ session: date, ...signal, seenAt: signal.context.seenAt, features: frozen.get(signal.id) ?? null }));
    }
    sessions.push({ date, stocks: session.prev.size, triggers: signals.length, spot: session.markets ? 'market files' : 'logged readings', lastMinute: lastT, coverage: session.coverage });
    console.log(`${date}: ${signals.length} triggers, ${session.prev.size} stocks, spot and levels from ${session.markets ? 'market files' : 'logged readings'}, ${((Date.now() - began) / 1000).toFixed(1)}s`);
  }
  writeFileSync(join(OUT_DIR, 'triggers.jsonl'), `${lines.join('\n')}\n`);
  writeFileSync(join(OUT_DIR, 'breadth.json'), JSON.stringify(breadth));
  writeFileSync(join(OUT_DIR, 'sessions.json'), JSON.stringify({ settings: { floorPct: 0.5, zoneSpanMinutes: ZONE_SPAN_MINUTES, staleAfterMinutes: STALE_AFTER_MINUTES, strict: true }, sessions }, null, 1));
  console.log(`\n${lines.length} triggers written to ${join(OUT_DIR, 'triggers.jsonl')}`);
}

main();
