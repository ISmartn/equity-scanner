/**
 * Order Flow replay: the board's own reading (buildMarketFlow) and trigger
 * log (reconcileSignals) run minute by minute over the stored sessions, once
 * per combination of move floor, zone span and stale timer, and every trigger
 * scored as a trade.
 *
 * Session loading and the minute-by-minute inputs are in orderFlowSessions.ts.
 *
 * A trade enters at the future's price the minute the trigger is first read
 * and exits at the board's decision price; one still open at the last candle
 * is marked there.
 *
 * Run from the repo root: npm run order-flow:replay -- [--sessions d1,d2]
 *   [--floors 0.3,0.5] [--spans 10,15] [--stale 60,90] [--include-partial]
 */
import { existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { buildMarketFlow, DEFAULT_FLOW_SETTINGS, FLOOR_DEFAULT, ZONE_SPAN_MINUTES } from '@/order-flow/features/market-flow/marketFlowModel.ts';
// The extension is spelled out: FlowSignals.tsx sits beside it and the bundler can pick the wrong one.
import { reconcileSignals, STALE_AFTER_MINUTES, type FlowSignal } from '@/order-flow/features/market-flow/flowSignals.ts';
import type { Underlying } from '@/order-flow/lib/underlyings';
import { loadSession, loadUniverse, median, MIN_COVERAGE, MINUTE, push, ROOT, sessionMinutes, SIGNALS_DIR, type LoggedSignal, type SessionData } from './orderFlowSessions';

const OUT_DIR = join(ROOT, 'backend/data/order_flow_replay');
/** Rough round trip on a future (brokerage, STT, exchange charges, slippage), % of the price: the report's net column. */
const COST_PCT = 0.05;

interface Args { sessions: string[] | null; floors: number[]; spans: number[]; stale: number[]; partial: boolean }

function parseArgs(argv: string[]): Args {
  const get = (name: string) => { const i = argv.indexOf(`--${name}`); return i >= 0 ? argv[i + 1] : undefined; };
  const nums = (name: string, fallback: number[]) => get(name)?.split(',').map(Number).filter(Number.isFinite) ?? fallback;
  return {
    sessions: get('sessions')?.split(',') ?? null,
    floors: nums('floors', [0.3, 0.5, 0.75, 1, 1.5]),
    spans: nums('spans', [5, 10, 15, 20, 30]),
    stale: nums('stale', [30, 60, 90, 120]),
    partial: argv.includes('--include-partial'),
  };
}

// ── Replay ───────────────────────────────────────────────────────────────

interface Chain { floor: number; span: number; stale: number; signals: FlowSignal[] }

interface ReplayResult {
  session: SessionData;
  chains: Chain[];
  priceAt: (symbol: string, t: number) => number | null;
  lastPrice: (symbol: string) => number | null;
  spot: 'market files' | 'logged readings';
}

function replaySession(session: SessionData, universeAll: readonly Underlying[], sectorLabels: Record<string, string>, args: Args): ReplayResult {
  const priceAt = (symbol: string, t: number) => {
    let price: number | null = null;
    for (const candle of session.candles.get(symbol) ?? []) { if (candle.at + MINUTE > t) break; price = candle.close; }
    return price;
  };
  const lastPrice = (symbol: string) => session.candles.get(symbol)?.at(-1)?.close ?? null;

  const chains: Chain[] = [];
  const flowConfigs = args.floors.flatMap(floor => args.spans.map(span => ({ floor, span, chains: args.stale.map(stale => { const chain: Chain = { floor, span, stale, signals: [] }; chains.push(chain); return chain; }) })));
  for (const { t, market, futures, universe } of sessionMinutes(session, universeAll)) {
    for (const config of flowConfigs) {
      const flow = buildMarketFlow(market, futures, universe, sectorLabels, { ...DEFAULT_FLOW_SETTINGS, floorPct: config.floor }, { now: t, zoneSpanMinutes: config.span });
      for (const chain of config.chains) chain.signals = reconcileSignals(chain.signals, flow, t, [], { staleAfterMinutes: chain.stale, maxSignals: Infinity });
    }
  }
  return { session, chains, priceAt, lastPrice, spot: session.markets ? 'market files' : 'logged readings' };
}

// ── Scoring ──────────────────────────────────────────────────────────────

interface Trade {
  session: string; symbol: string; kind: 'buy' | 'sell'; seenAt: number; entry: number; exit: number; pnlPct: number; perLot: number;
  open: boolean; outcome: string | null; closedBy: string | null; buildUp: string | null; checks: number | null; rank: number | null;
  strength: number; fwd30: number | null; fwd60: number | null;
}

function tradesOf(signals: readonly LoggedSignal[], result: ReplayResult): Trade[] {
  const trades: Trade[] = [];
  for (const signal of signals) {
    const c = signal.context;
    if (!c || signal.decision === 'missed' || !(c.seenPrice > 0)) continue;
    const dir = signal.kind === 'buy' ? 1 : -1;
    const closed = signal.decision === 'closed' && signal.decidedPrice != null;
    // An older log has stale triggers with no decision: they ended at the stale price.
    const staleOnly = signal.state === 'stale' && signal.decision == null && signal.exitPrice != null;
    const last = result.lastPrice(signal.symbol);
    const exit = closed ? signal.decidedPrice! : staleOnly ? signal.exitPrice! : last;
    if (exit == null) continue;
    const move = (price: number | null) => (price == null ? null : (dir * (price - c.seenPrice)) / c.seenPrice * 100);
    const lastAt = result.session.candles.get(signal.symbol)?.at(-1)?.at ?? 0;
    const forward = (minutes: number) => (c.seenAt + minutes * MINUTE <= lastAt + MINUTE ? move(result.priceAt(signal.symbol, c.seenAt + minutes * MINUTE)) : null);
    trades.push({
      session: result.session.date, symbol: signal.symbol, kind: signal.kind, seenAt: c.seenAt, entry: c.seenPrice, exit,
      pnlPct: move(exit)!, perLot: dir * (exit - c.seenPrice) * c.lot, open: !closed && !staleOnly,
      outcome: signal.outcome, closedBy: signal.closedBy, buildUp: c.buildUp,
      checks: c.checksCounted ? c.checksHeld / c.checksCounted : null, rank: c.rank, strength: c.strength,
      fwd30: forward(30), fwd60: forward(60),
    });
  }
  return trades;
}

interface Summary { n: number; win: number | null; avg: number | null; med: number | null; sum: number; net: number | null; fwd30: number | null; fwd60: number | null; perLot: number }

function summarise(trades: readonly Trade[]): Summary {
  const pnl = trades.map(trade => trade.pnlPct);
  const mean = (values: number[]) => (values.length ? values.reduce((a, b) => a + b, 0) / values.length : null);
  const avg = mean(pnl);
  return {
    n: trades.length,
    win: trades.length ? trades.filter(trade => trade.pnlPct > 0).length / trades.length * 100 : null,
    avg, med: median(pnl), sum: pnl.reduce((a, b) => a + b, 0), net: avg == null ? null : avg - COST_PCT,
    fwd30: mean(trades.flatMap(trade => (trade.fwd30 == null ? [] : [trade.fwd30]))),
    fwd60: mean(trades.flatMap(trade => (trade.fwd60 == null ? [] : [trade.fwd60]))),
    perLot: trades.reduce((sum, trade) => sum + trade.perLot, 0),
  };
}

// ── Report ───────────────────────────────────────────────────────────────

const f = (value: number | null, digits = 2) => (value == null || !Number.isFinite(value) ? '—' : value.toFixed(digits));
const rupees = (value: number) => `${value < 0 ? '−' : ''}₹${Math.round(Math.abs(value)).toLocaleString('en-IN')}`;
const clock = (ms: number) => new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', hour: '2-digit', hour12: false }).format(ms);
const SUMMARY_HEAD = '| Trades | Win % | Avg % | Median % | Net avg % | +30 min % | +60 min % | Sum % | P&L, 1 lot each |\n|---:|---:|---:|---:|---:|---:|---:|---:|---:|';
const summaryCells = (s: Summary) => `${s.n} | ${f(s.win, 0)} | ${f(s.avg)} | ${f(s.med)} | ${f(s.net)} | ${f(s.fwd30)} | ${f(s.fwd60)} | ${f(s.sum, 1)} | ${rupees(s.perLot)}`;

function breakdown(title: string, trades: readonly Trade[], keyOf: (trade: Trade) => string, order?: string[]): string {
  const groups = new Map<string, Trade[]>();
  for (const trade of trades) push(groups, keyOf(trade), trade);
  const keys = order ? order.filter(key => groups.has(key)) : [...groups.keys()].sort();
  const head = SUMMARY_HEAD.replace('| Trades', `| ${title} | Trades`).replace('|---:', '|---|---:');
  return [head, ...keys.map(key => `| ${key} | ${summaryCells(summarise(groups.get(key)!))} |`)].join('\n');
}

function breakdowns(trades: readonly Trade[]): string {
  const checksBucket = (trade: Trade) => (trade.checks == null ? 'none counted' : trade.checks >= 0.75 ? '75–100%' : trade.checks >= 0.5 ? '50–74%' : '0–49%');
  const rankBucket = (trade: Trade) => (trade.rank == null ? '—' : trade.rank <= 3 ? '1–3' : trade.rank <= 10 ? '4–10' : '11+');
  const end = (trade: Trade) => (trade.open ? 'open at last candle' : `${trade.outcome ?? '—'}${trade.closedBy && trade.closedBy !== 'call' ? ` → ${trade.closedBy}` : ''}`);
  return [
    '#### By side\n', breakdown('Side', trades, trade => trade.kind),
    '\n#### By build-up\n', breakdown('Build-up', trades, trade => trade.buildUp ?? '—'),
    '\n#### By share of checks held\n', breakdown('Checks held', trades, checksBucket, ['0–49%', '50–74%', '75–100%', 'none counted']),
    '\n#### By rank on its side\n', breakdown('Rank', trades, rankBucket, ['1–3', '4–10', '11+', '—']),
    '\n#### By hour first read (IST)\n', breakdown('Hour', trades, trade => `${clock(trade.seenAt)}:00`),
    '\n#### By how it ended\n', breakdown('Ended', trades, end),
  ].join('\n');
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  const { universe, sectorLabels } = loadUniverse();

  const dates = (args.sessions ?? readdirSync(SIGNALS_DIR).filter(name => /^\d{4}-\d{2}-\d{2}$/.test(name))).sort();
  const sessions: SessionData[] = [];
  const skipped: string[] = [];
  for (const date of dates) {
    if (!existsSync(join(SIGNALS_DIR, date, 'signals.json'))) { skipped.push(`${date}: no trigger log`); continue; }
    const session = loadSession(date);
    if (session.coverage < MIN_COVERAGE && !args.partial) {
      skipped.push(`${date}: only ${Math.round(session.coverage * 100)}% of stocks have a previous close and open interest in the log (needs ${MIN_COVERAGE * 100}%; --include-partial replays it anyway)`);
      continue;
    }
    sessions.push(session);
  }
  if (!sessions.length) { console.error(`No session to replay.\n${skipped.join('\n')}`); process.exit(1); }

  const isDefault = (chain: Pick<Chain, 'floor' | 'span' | 'stale'>) => chain.floor === FLOOR_DEFAULT.day && chain.span === ZONE_SPAN_MINUTES && chain.stale === STALE_AFTER_MINUTES;
  const results: ReplayResult[] = [];
  for (const session of sessions) {
    const began = Date.now();
    const result = replaySession(session, universe, sectorLabels, args);
    results.push(result);
    console.log(`${session.date}: ${session.prev.size} stocks, ${result.chains.length} settings, ${((Date.now() - began) / 1000).toFixed(1)}s (spot and levels from ${result.spot})`);
  }

  const key = (chain: Pick<Chain, 'floor' | 'span' | 'stale'>) => `${chain.floor}|${chain.span}|${chain.stale}`;
  const byConfig = new Map<string, { floor: number; span: number; stale: number; trades: Trade[]; bySession: Map<string, Trade[]> }>();
  for (const result of results) {
    for (const chain of result.chains) {
      const entry = byConfig.get(key(chain)) ?? { floor: chain.floor, span: chain.span, stale: chain.stale, trades: [] as Trade[], bySession: new Map<string, Trade[]>() };
      const trades = tradesOf(chain.signals, result);
      entry.trades.push(...trades);
      entry.bySession.set(result.session.date, trades);
      byConfig.set(key(chain), entry);
    }
  }
  const ranked = [...byConfig.values()].map(entry => ({ ...entry, summary: summarise(entry.trades) }))
    .filter(entry => entry.summary.n > 0)
    .sort((a, b) => (b.summary.avg ?? -Infinity) - (a.summary.avg ?? -Infinity));
  const sessionAvgs = (entry: typeof ranked[number]) => results.map(result => summarise(entry.bySession.get(result.session.date) ?? []));
  const steady = (entry: typeof ranked[number]) => sessionAvgs(entry).every(s => s.n > 0 && (s.avg ?? 0) > 0);

  const loggedTrades = results.flatMap(result => tradesOf(result.session.logged, result));
  const defaults = byConfig.get(key({ floor: FLOOR_DEFAULT.day, span: ZONE_SPAN_MINUTES, stale: STALE_AFTER_MINUTES }));

  const lines: string[] = [];
  lines.push(`# Order Flow replay`, '');
  lines.push(`Sessions: ${results.map(result => `${result.session.date} (${result.session.prev.size} stocks, spot and levels from ${result.spot})`).join(', ')}.`);
  if (skipped.length) lines.push('', `Skipped: ${skipped.join('; ')}.`);
  lines.push('', `Window: day. Entry is the future's price the minute a trigger is first read; exit is the board's decision price, or the last candle for one still open. Net subtracts ${COST_PCT}% a trade for costs. "+30 min" and "+60 min" are the move the trigger's way that long after entry, whatever the exit rules did. Live settings: floor ${FLOOR_DEFAULT.day}%, zone ${ZONE_SPAN_MINUTES} min, stale after ${STALE_AFTER_MINUTES} min (marked ★).`);
  lines.push('', `With ${results.length} session${results.length === 1 ? '' : 's'}, read these as hints, not settings to adopt: a setting that wins on one day and loses on the next is noise. "Every session" marks a setting whose average was positive on each day.`);

  lines.push('', '## Fidelity: the live settings against what the board logged', '');
  lines.push('| Session | Logged triggers | Replayed | Logged ones the replay also raised |', '|---|---:|---:|---:|');
  for (const result of results) {
    const chain = result.chains.find(isDefault);
    if (!chain) continue;
    const logged = new Set(result.session.logged.map(signal => signal.id));
    const replayed = new Set(chain.signals.map(signal => signal.id));
    const both = [...logged].filter(id => replayed.has(id)).length;
    lines.push(`| ${result.session.date} | ${logged.size} | ${replayed.size} | ${both} (${f(logged.size ? both / logged.size * 100 : null, 0)}%) |`);
  }
  lines.push('', 'The board only logs while the page is open and reads futures every two minutes; the replay reads every minute, so it raises zones the page never saw.');

  lines.push('', '## What the board logged, scored the same way', '', SUMMARY_HEAD, `| ${summaryCells(summarise(loggedTrades))} |`);

  lines.push('', '## Every setting, best average first', '');
  lines.push(`| Floor % | Zone min | Stale min | ${SUMMARY_HEAD.split('\n')[0].slice(2)} ${results.map(result => `${result.session.date} avg % (n)`).join(' | ')} | Every session |`);
  lines.push(`|---:|---:|---:|${SUMMARY_HEAD.split('\n')[1].slice(1)}${results.map(() => '---:|').join('')}:---:|`);
  for (const entry of ranked) {
    const star = isDefault(entry) ? ' ★' : '';
    const perSession = sessionAvgs(entry).map(s => `${f(s.avg)} (${s.n})`).join(' | ');
    lines.push(`| ${entry.floor}${star} | ${entry.span} | ${entry.stale} | ${summaryCells(entry.summary)} | ${perSession} | ${steady(entry) ? 'yes' : ''} |`);
  }

  const one = (label: string, pick: (entry: typeof ranked[number]) => number) => {
    const values = [...new Set(ranked.map(pick))].sort((a, b) => a - b);
    const rows = values.map(value => {
      const trades = ranked.filter(entry => pick(entry) === value).flatMap(entry => entry.trades);
      return `| ${value} | ${summaryCells(summarise(trades))} |`;
    });
    return [`| ${label} |${SUMMARY_HEAD.split('\n')[0].slice(1)}`, `|---:${SUMMARY_HEAD.split('\n')[1]}`, ...rows].join('\n');
  };
  lines.push('', '## One setting at a time (all the others pooled)', '', '### Floor', '', one('Floor %', entry => entry.floor));
  lines.push('', '### Zone span', '', one('Zone min', entry => entry.span), '', '### Stale timer', '', one('Stale min', entry => entry.stale));

  if (defaults) lines.push('', '## Inside the live settings (★)', '', breakdowns(defaults.trades));
  const best = ranked.find(steady) ?? ranked[0];
  if (best && !isDefault(best)) lines.push('', `## Inside the best ${steady(best) ? 'every-session ' : ''}setting: floor ${best.floor}%, zone ${best.span} min, stale ${best.stale} min`, '', breakdowns(best.trades));

  mkdirSync(OUT_DIR, { recursive: true });
  const stamp = results.map(result => result.session.date).join('_');
  const reportPath = join(OUT_DIR, `report_${stamp}.md`);
  writeFileSync(reportPath, `${lines.join('\n')}\n`);
  writeFileSync(join(OUT_DIR, `results_${stamp}.json`), JSON.stringify({
    sessions: results.map(result => ({ date: result.session.date, stocks: result.session.prev.size, spot: result.spot })),
    skipped,
    settings: ranked.map(entry => ({ floor: entry.floor, span: entry.span, stale: entry.stale, summary: entry.summary, bySession: Object.fromEntries(results.map(result => [result.session.date, summarise(entry.bySession.get(result.session.date) ?? [])])) })),
    liveTrades: defaults?.trades ?? [],
    loggedTrades,
  }, null, 1));

  console.log(`\nReport: ${reportPath}`);
  const show = (entry: typeof ranked[number]) => `floor ${entry.floor}% zone ${entry.span}m stale ${entry.stale}m: ${entry.summary.n} trades, win ${f(entry.summary.win, 0)}%, avg ${f(entry.summary.avg)}%, per session ${sessionAvgs(entry).map(s => f(s.avg)).join(' / ')}`;
  const live = ranked.find(isDefault);
  if (live) console.log(`Live   ${show(live)}`);
  for (const entry of ranked.slice(0, 5)) console.log(`Top    ${show(entry)}${steady(entry) ? '  (every session)' : ''}`);
}

main();
