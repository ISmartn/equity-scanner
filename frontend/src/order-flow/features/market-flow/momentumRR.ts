import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { isMarketSessionTime } from '@/order-flow/lib/marketSession';

/**
 * The live scan's asymmetric momentum board (/api/live-scan/snapshot,
 * board=momentum_rr): stocks with fresh positioning, sustained flow, a tight
 * structural stop and at least 2R to the nearest obstacle. Levels are on the
 * cash price; the board's own triggers are on the future.
 *
 * The board uses it two ways: a badge on the stock, and the gate. While the
 * gate is on, a zone raises a trigger only when this board has the stock
 * qualified in the same direction. The gate needs the live scan running; with
 * it off the gate holds every new trigger and the pane says so.
 */

const API = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '');
const EVERY_MS = 15_000;
const GATE_KEY = 'orderFlow:rrGate:v1';

export interface MomentumRow {
  symbol: string;
  status: 'qualified' | 'rejected';
  direction: 'long' | 'short' | null;
  setup_type: string | null;
  setup_label: string | null;
  horizon: 'intraday' | 'swing' | null;
  entry_zone: { low: number; high: number } | null;
  stop_loss: number | null;
  stop_basis: string | null;
  target_1: number | null;
  target_1_basis: string | null;
  target_2: number | null;
  target_2_basis: string | null;
  risk_pct: number | null;
  rr_ratio: number | null;
  rr_ratio_t2: number | null;
  oi_buildup_type: string | null;
  oi_fresh: boolean | null;
  invalidation_reason: string | null;
  score: number | null;
  momentum_quality: number | null;
  entry_risk_quality: number | null;
  swing: { eligible: boolean; rr_ratio?: number | null; stop_loss?: number | null; target_1?: number | null; reason?: string | null } | null;
  reject_reasons: string[];
}

export interface MomentumBoard {
  rows: ReadonlyMap<string, MomentumRow>;
  /** The live scan is connected and its boards are fresh: only then can the gate pass anything. */
  live: boolean;
  error: string | null;
  at: number | null;
}

export const EMPTY_BOARD: MomentumBoard = { rows: new Map(), live: false, error: null, at: null };

/** The row that agrees with a side, or null. */
export function agreeingRow(board: Pick<MomentumBoard, 'rows'>, symbol: string, side: 'bullish' | 'bearish' | null | undefined): MomentumRow | null {
  const row = board.rows.get(symbol);
  if (!row || row.status !== 'qualified' || !side) return null;
  return row.direction === (side === 'bullish' ? 'long' : 'short') ? row : null;
}

export async function fetchMomentumBoard(signal?: AbortSignal): Promise<MomentumBoard> {
  const res = await fetch(`${API}/api/live-scan/snapshot?board=momentum_rr&limit=500`, { cache: 'no-store', signal });
  if (!res.ok) throw new Error(`Live scan ${res.status}`);
  const body = await res.json() as { rows?: MomentumRow[]; stale?: boolean; ranked_at?: number | null; status?: { status?: string } };
  const rows = new Map((body.rows ?? []).map(row => [row.symbol, row]));
  return { rows, live: body.status?.status === 'connected' && !body.stale, error: null, at: body.ranked_at ?? null };
}

/** The board, read again every 15 seconds in market hours while the page reads and the tab is visible. */
export function useMomentumBoard(paused = false): MomentumBoard {
  const [board, setBoard] = useState<MomentumBoard>(EMPTY_BOARD);
  const pausedRef = useRef(paused);
  pausedRef.current = paused;
  useEffect(() => {
    let controller: AbortController | null = null;
    const read = () => {
      controller?.abort();
      controller = new AbortController();
      const mine = controller;
      fetchMomentumBoard(mine.signal)
        .then(next => { if (!mine.signal.aborted) setBoard(next); })
        .catch(err => { if (!mine.signal.aborted) setBoard(current => ({ ...current, live: false, error: String(err?.message ?? err) })); });
    };
    read();
    const timer = window.setInterval(() => {
      if (pausedRef.current || document.visibilityState !== 'visible' || !isMarketSessionTime(Date.now())) return;
      read();
    }, EVERY_MS);
    return () => { window.clearInterval(timer); controller?.abort(); };
  }, []);
  return board;
}

export function loadGate(): boolean {
  try { return localStorage.getItem(GATE_KEY) !== 'off'; } catch { return true; }
}

export function saveGate(on: boolean): void {
  try { localStorage.setItem(GATE_KEY, on ? 'on' : 'off'); } catch { /* A private window keeps the choice for this visit only. */ }
}

export const MomentumContext = createContext<MomentumBoard>(EMPTY_BOARD);

export function useMomentumRow(symbol: string, side: 'bullish' | 'bearish' | null | undefined): MomentumRow | null {
  return agreeingRow(useContext(MomentumContext), symbol, side);
}

const BASIS: Record<string, string> = {
  day_high: 'day high', day_low: 'day low', pdh: 'prev. day high', pdl: 'prev. day low', high_20: '20-day high', low_20: '20-day low',
  coil_high: 'coil high', coil_low: 'coil low', swing_high_5: '5-day high', swing_low_5: '5-day low', atr_room: 'ATR room',
  atr_extension: 'ATR extension', atr_multiple: 'ATR multiple', t1_plus_risk: 'T1 + 1R', oi_resistance: 'OI wall', oi_support: 'OI wall',
};
export const basisText = (basis: string | null) => (basis ? BASIS[basis] ?? basis.replace(/_/g, ' ') : '');
