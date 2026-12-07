import type { FlowSide } from './marketFlowModel';

/**
 * The index tape (backend `order_flow/tape.py`, `GET /api/order-flow/tape/{symbol}`):
 * the near-month future's estimated delta, the book's bid against offer, and
 * the session's volume profile, for NIFTY and BANKNIFTY. Descriptive only: no
 * check, rank or trigger reads it. Each trigger keeps a copy (`tapeContext`)
 * so a backtest can show whether it separates winners from losers first.
 */

export const TAPE_SYMBOLS = ['NIFTY', 'BANKNIFTY'] as const;

export interface TapeDivergence {
  /** bearish: the price rose on net selling; bullish: it fell on net buying. */
  kind: 'bearish' | 'bullish';
  minutes: number;
  priceChangePct: number;
  /** Delta as a share of the window's volume, signed. */
  deltaRatio: number;
}

export interface IndexTape {
  symbol: string;
  session: string;
  at: number;
  /** live: the live scan streams it now; stale: the feed stopped, the tape holds its last minute; off: no feed this session. */
  feed: 'live' | 'stale' | 'off';
  note: string | null;
  months: Array<{ expiry: string; ltp: number; oi: number; last_tick_at: number | null }> | null;
  tape: {
    /** [epoch ms, close, volume, delta, cumulative delta] per sealed minute. */
    bars: Array<[number, number, number, number, number]>;
    cvd: number;
    minutes: number;
    delta15: number;
    volume15: number;
    deltaRatio15: number | null;
    buyShare15: number | null;
    divergence: TapeDivergence | null;
  } | null;
  book: { bidQty: number; askQty: number; imbalance: number; bid: number | null; ask: number | null; topBidQty: number | null; topAskQty: number | null } | null;
  profile: { step: number; poc: number; vah: number; val: number; volume: number; bins: Array<[number, number]> } | null;
}

/** The share of volume the last 15 minutes' delta must lean before it is said to lean at all. */
export const DELTA_LEAN = 0.05;

/** Where a price sits against the value area. */
export function valuePlace(profile: IndexTape['profile'], price: number): 'above' | 'inside' | 'below' | null {
  if (!profile || !(price > 0)) return null;
  return price > profile.vah ? 'above' : price < profile.val ? 'below' : 'inside';
}

/** Does the last 15 minutes' delta lean the side's way? Null without a side, a tape, or a clear lean. */
export function deltaAgrees(tape: IndexTape | null | undefined, side: FlowSide | null): boolean | null {
  const ratio = tape?.tape?.deltaRatio15;
  if (ratio == null || (side !== 'bullish' && side !== 'bearish') || Math.abs(ratio) < DELTA_LEAN) return null;
  return (ratio > 0) === (side === 'bullish');
}

/** What a trigger keeps of the tape: flat figures a backtest can sort by. */
export interface TapeSignalContext {
  feed: IndexTape['feed'];
  delta15: number | null;
  deltaRatio15: number | null;
  buyShare15: number | null;
  cvd: number | null;
  divergence: TapeDivergence['kind'] | null;
  bookImbalance: number | null;
  poc: number | null;
  vah: number | null;
  val: number | null;
  value: 'above' | 'inside' | 'below' | null;
  deltaAgrees: boolean | null;
}

export function tapeContext(tape: IndexTape, side: FlowSide | null, price: number): TapeSignalContext {
  return {
    feed: tape.feed,
    delta15: tape.tape?.delta15 ?? null,
    deltaRatio15: tape.tape?.deltaRatio15 ?? null,
    buyShare15: tape.tape?.buyShare15 ?? null,
    cvd: tape.tape?.cvd ?? null,
    divergence: tape.tape?.divergence?.kind ?? null,
    bookImbalance: tape.book?.imbalance ?? null,
    poc: tape.profile?.poc ?? null,
    vah: tape.profile?.vah ?? null,
    val: tape.profile?.val ?? null,
    value: valuePlace(tape.profile, price),
    deltaAgrees: deltaAgrees(tape, side),
  };
}
