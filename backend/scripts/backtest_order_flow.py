"""Order Flow backtest: the board's triggers, traded with realistic fills and costs.

Phase 1 of the Order Flow study. The triggers are not re-derived here: they
come from the board's own code (buildMarketFlow and reconcileSignals in
frontend/src/order-flow/features/market-flow), replayed minute by minute in
strict point-in-time mode by `npm run order-flow:export`, which writes
backend/data/order_flow_backtest/triggers.jsonl. This script trades them.

Point in time
-------------
A minute bar stamped `at` closes at `at + 1 min`. At minute `t` the board saw
only bars closed by `t`. Every feature in the trade log is computed from
those bars, or was frozen by the export at the trigger's `seenAt`. Fills are
never at the price the decision was made on: a trigger read at `t` fills at
the close of the bar that closes `entry_delay` minutes later, and an exit
decided at `t` fills the same way. Stops and targets are the board's own,
checked on bar closes, as the board does.

Execution
---------
One lot per trigger. Each side pays half the bid-ask spread plus slippage,
in basis points of the price. Charges are an Indian futures round trip:
brokerage (flat per order, capped at a share of turnover), STT on the sell
leg, exchange and SEBI fees on both, stamp duty on the buy leg, and GST on
brokerage and fees. All are flags.

A trade exits at the board's decision (close, or the stop or target of a
continued trigger), else at square-off, else at the session's last stored
bar (the log keeps candles only while the page was open).

Not in the data, so not in the log: order-book delta, bid-ask imbalance,
absorption, traded volume and VWAP. The stored futures bars carry close and
open interest only. ATR and volatility are measured from closes.

Run: backend/.venv/bin/python backend/scripts/backtest_order_flow.py [--help]
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SIGNALS_DIR = ROOT / "backend/data/order_flow_signals"
OUT_DIR = ROOT / "backend/data/order_flow_backtest"
MINUTE = 60_000
IST = "Asia/Kolkata"


# ── Configuration ───────────────────────────────────────────────────────────


@dataclass
class Costs:
    """Per side unless stated. Defaults: a discount broker on NSE stock futures."""

    slippage_bps: float = 1.0
    half_spread_bps: float = 1.0
    brokerage_per_order: float = 20.0
    brokerage_cap_pct: float = 0.03
    stt_sell_pct: float = 0.02
    exchange_pct: float = 0.00173
    sebi_per_crore: float = 10.0
    stamp_buy_pct: float = 0.002
    gst_pct: float = 18.0

    def charges(self, buy_value: float, sell_value: float) -> float:
        """Rupee charges of a round trip with these buy and sell turnovers."""
        brokerage = sum(min(self.brokerage_per_order, v * self.brokerage_cap_pct / 100) for v in (buy_value, sell_value))
        turnover = buy_value + sell_value
        exchange = turnover * self.exchange_pct / 100
        sebi = turnover * self.sebi_per_crore / 1e7
        stt = sell_value * self.stt_sell_pct / 100
        stamp = buy_value * self.stamp_buy_pct / 100
        gst = (brokerage + exchange + sebi) * self.gst_pct / 100
        return brokerage + exchange + sebi + stt + stamp + gst

    @property
    def side_bps(self) -> float:
        return self.slippage_bps + self.half_spread_bps


@dataclass
class Execution:
    entry_delay: int = 1
    """Bars between the minute a trigger is read and the bar whose close fills it."""
    square_off: str = "15:20"
    """IST; anything still open is closed at the first bar closing at or after it."""
    min_risk_bps: float = 10.0
    """Floor on the stop distance used for R, so a hairline zone does not make R explode."""


@dataclass
class ExitOverrides:
    """Exit rules layered on the board's own (Phase 3 tries these; the baseline uses none)."""

    time_stop_min: int | None = None
    """Close a trade that has not reached +`time_stop_r` R within this many minutes."""
    time_stop_r: float = 0.0
    breakeven_at_r: float | None = None
    """Once a close reaches this many R in favour, the stop moves to the entry."""
    hard_stop_r: float | None = None
    """A stop this many R from the entry, on closes, in addition to the board's."""


@dataclass
class Config:
    costs: Costs = field(default_factory=Costs)
    execution: Execution = field(default_factory=Execution)
    exits: ExitOverrides = field(default_factory=ExitOverrides)


# ── Data ────────────────────────────────────────────────────────────────────


class SessionBars:
    """One session's futures bars, per symbol, as arrays, with the point-in-time features built on them."""

    def __init__(self, date: str):
        self.date = date
        self.bars: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        for path in sorted((SIGNALS_DIR / date / "candles").glob("*.json")):
            rows = json.loads(path.read_text())
            if not rows:
                continue
            arr = np.array(sorted(rows), dtype=float)
            self.bars[path.stem] = (arr[:, 0].astype(np.int64), arr[:, 1], arr[:, 2])
        self.square_off_ms: int | None = None

    def closed_by(self, symbol: str, t: int) -> int:
        """How many bars of `symbol` had closed by `t` (so index - 1 is the latest visible)."""
        at = self.bars[symbol][0]
        return int(np.searchsorted(at + MINUTE, t, side="right"))

    def fill_index(self, symbol: str, t: int, delay: int) -> int | None:
        """The bar whose close fills an order decided at `t`: it closes at or after t + delay min."""
        at = self.bars[symbol][0]
        i = int(np.searchsorted(at + MINUTE, t + delay * MINUTE, side="left"))
        return i if i < len(at) else None


def load_triggers(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def load_breadth(path: Path) -> dict[str, pd.DataFrame]:
    raw = json.loads(path.read_text())
    out = {}
    for date, rows in raw.items():
        frame = pd.DataFrame(rows, columns=["t", "bullish", "bearish", "rangebound", "median_change"]).set_index("t")
        out[date] = frame
    return out


def ist(ms: int | float) -> pd.Timestamp:
    return pd.Timestamp(int(ms), unit="ms", tz="UTC").tz_convert(IST)


def ms_at(date: str, hhmm: str) -> int:
    return int(pd.Timestamp(f"{date} {hhmm}", tz=IST).tz_convert("UTC").value // 1_000_000)


# ── Features at the trigger (all from bars closed by seenAt) ────────────────


def candle_features(bars: SessionBars, symbol: str, t: int, direction: int) -> dict:
    at, close, oi = bars.bars[symbol]
    n = bars.closed_by(symbol, t)
    if n < 2:
        return {}
    c = close[:n]
    o = oi[:n]
    price = c[-1]
    rets = np.diff(c) / c[:-1]
    last30 = rets[-30:]
    moves14 = np.abs(np.diff(c[-15:]))
    window = c[-31:]
    path = np.abs(np.diff(window)).sum()
    er30 = abs(window[-1] - window[0]) / path if path > 0 else 0.0
    hi, lo = c.max(), c.min()
    oi15 = (o[-1] - o[-16]) / o[-16] * 100 if n >= 16 and o[-16] > 0 else np.nan
    ret15 = (c[-1] - c[-16]) / c[-16] * 100 if n >= 16 else np.nan
    return {
        "bars_seen": n,
        "rv30_pct": float(np.std(last30, ddof=1) * 100) if len(last30) > 2 else np.nan,
        "atr14_pct": float(moves14.mean() / price * 100) if len(moves14) else np.nan,
        "er30": float(er30),
        "ret_open_dir_pct": float(direction * (price - c[0]) / c[0] * 100),
        "ret15_dir_pct": float(direction * ret15) if not np.isnan(ret15) else np.nan,
        "oi15_pct": float(oi15),
        # How far price sits from the day's extreme in its own direction: 0 is at the high (buy) / low (sell).
        "from_extreme_pct": float((hi - price) / price * 100 if direction > 0 else (price - lo) / price * 100),
        "day_range_pct": float((hi - lo) / price * 100),
    }


def market_features(breadth: pd.DataFrame | None, t: int, direction: int) -> dict:
    if breadth is None or breadth.empty:
        return {}
    upto = breadth.loc[:t]
    if upto.empty:
        return {}
    row = upto.iloc[-1]
    measured = row.bullish + row.bearish + row.rangebound
    bias = (row.bullish - row.bearish) / measured if measured else np.nan
    return {
        "breadth_bias_dir": float(direction * bias),
        "market_median_dir_pct": float(direction * row.median_change) if pd.notna(row.median_change) else np.nan,
    }


def flatten_features(trig: dict, direction: int) -> dict:
    f = trig.get("features") or {}
    ctx = trig.get("context") or {}
    checks = f.get("checks") or {}
    zone = f.get("zone") or {}
    price = f.get("price") or ctx.get("seenPrice")
    counted = [v for v in checks.values() if v is not None]
    target = trig.get("target")
    zone_low, zone_high = trig["entryLow"], trig["entryHigh"]
    out = {
        "change_pct": f.get("changePct"),
        "change_abs_pct": abs(f["changePct"]) if f.get("changePct") is not None else None,
        "oi_change_pct": f.get("oiChangePct"),
        "spot_change_dir_pct": direction * f["spotChangePct"] if f.get("spotChangePct") is not None else None,
        "build_up": f.get("buildUp"),
        "hour_change_dir_pct": direction * f["futHour"]["priceChangePct"] if f.get("futHour") else None,
        "hour_oi_change_pct": (f.get("futHour") or {}).get("oiChangePct"),
        "quarter_change_dir_pct": direction * f["futQuarter"]["priceChangePct"] if f.get("futQuarter") else None,
        "quarter_oi_change_pct": (f.get("futQuarter") or {}).get("oiChangePct"),
        "strength": f.get("strength"),
        "rank": f.get("rank"),
        "side_count": f.get("sideCount"),
        "rank_share": (f["rank"] / f["sideCount"]) if f.get("rank") and f.get("sideCount") else None,
        "featured": f.get("featured"),
        "checks_held": sum(1 for v in counted if v),
        "checks_counted": len(counted),
        "checks_share": (sum(1 for v in counted if v) / len(counted)) if counted else None,
        **{f"check_{k}": (None if v is None else int(v)) for k, v in checks.items()},
        "pcr": (f.get("options") or {}).get("pcr"),
        "zone_oi_added": zone.get("oiAdded"),
        "zone_width_pct": (zone_high - zone_low) / price * 100 if price else None,
        "zone_minutes": (zone["to"] - zone["from"]) / MINUTE if zone else None,
        # Where the price was against the zone when read: >0 is past the zone the trade's way (chasing).
        "entry_past_zone_pct": ((price - zone_high) if direction > 0 else (zone_low - price)) / price * 100 if price else None,
        "stop_dist_pct": abs(price - trig["stop"]) / price * 100 if price else None,
        "target_dist_pct": abs(target["price"] - price) / price * 100 if target and price else None,
        "has_target": target is not None,
        "sector": ctx.get("sector"),
        "sector_lean_agrees": (None if f.get("sectorLean") in (None, "mixed", "rangebound") else int(f["sectorLean"] == ("bullish" if direction > 0 else "bearish"))),
        "sector_change_dir_pct": direction * f["sectorChangePct"] if f.get("sectorChangePct") is not None else None,
        "kind_of_underlying": ctx.get("kindOfUnderlying"),
        "lag_min": (trig["seenAt"] - trig["triggeredAt"]) / MINUTE,
    }
    if out["stop_dist_pct"] and out["target_dist_pct"]:
        out["reward_risk"] = out["target_dist_pct"] / out["stop_dist_pct"]
    else:
        out["reward_risk"] = None
    return out


# ── Simulation ─────────────────────────────────────────────────────────────


def board_exit_time(trig: dict) -> tuple[int | None, str]:
    """When the board called the trade over, and why; None while it was still in play at the end."""
    decision = trig.get("decision")
    if decision == "closed" and trig.get("decidedAt") is not None:
        by = trig.get("closedBy")
        return int(trig["decidedAt"]), ("board_close:" + (trig.get("outcome") or "?")) if by == "call" else f"continued_{by}"
    return None, "open"


def simulate_trade(trig: dict, bars: SessionBars, cfg: Config, breadth: pd.DataFrame | None) -> dict | None:
    symbol = trig["symbol"]
    if symbol not in bars.bars or trig.get("decision") == "missed":
        return None
    at, close, _ = bars.bars[symbol]
    direction = 1 if trig["kind"] == "buy" else -1
    seen = int(trig["seenAt"])
    ex = cfg.execution
    entry_i = bars.fill_index(symbol, seen, ex.entry_delay)
    square_ms = bars.square_off_ms
    last_i = len(at) - 1
    if square_ms is not None:
        sq_i = int(np.searchsorted(at + MINUTE, square_ms, side="left"))
        last_i = min(last_i, sq_i)
    if entry_i is None or entry_i >= last_i:
        return None

    side = cfg.costs.side_bps / 1e4
    entry_ref = close[entry_i]
    entry_fill = entry_ref * (1 + direction * side)
    stop = float(trig["stop"])
    risk = max(direction * (entry_fill - stop), entry_fill * ex.min_risk_bps / 1e4)

    # The board's exit, if it made one, fills on the bar after its decision.
    board_t, reason = board_exit_time(trig)
    exit_i = last_i
    bi = bars.fill_index(symbol, board_t, ex.entry_delay) if board_t is not None else None
    if bi is not None and bi <= last_i:
        exit_i = max(bi, entry_i)
    else:
        reason = "square_off" if last_i < len(at) - 1 else "data_end"

    # Overrides, walked bar by bar on closes from the entry; a rule that fires decides at that bar's close and fills on the next.
    ov = cfg.exits
    if any(v is not None for v in (ov.time_stop_min, ov.breakeven_at_r, ov.hard_stop_r)):
        stop_level = None
        for i in range(entry_i + 1, exit_i):
            r_now = direction * (close[i] - entry_fill) / risk
            decided = None
            if ov.hard_stop_r is not None and r_now <= -ov.hard_stop_r:
                decided = "hard_stop"
            if decided is None and ov.breakeven_at_r is not None:
                if stop_level is None and r_now >= ov.breakeven_at_r:
                    stop_level = 0.0
                if stop_level is not None and r_now <= stop_level:
                    decided = "breakeven"
            if decided is None and ov.time_stop_min is not None and (at[i] + MINUTE - (at[entry_i] + MINUTE)) >= ov.time_stop_min * MINUTE:
                peak = (direction * (close[entry_i:i + 1] - entry_fill) / risk).max()
                if peak < ov.time_stop_r:
                    decided = "time_stop"
            if decided:
                exit_i, reason = min(i + 1, exit_i), decided
                break

    exit_ref = close[exit_i]
    exit_fill = exit_ref * (1 - direction * side)
    lot = int((trig.get("context") or {}).get("lot") or 1)
    gross_pts = direction * (exit_fill - entry_fill)
    buy_px, sell_px = (entry_fill, exit_fill) if direction > 0 else (exit_fill, entry_fill)
    charges = cfg.costs.charges(buy_px * lot, sell_px * lot)
    net_rupees = gross_pts * lot - charges
    net_pts = net_rupees / lot
    path = direction * (close[entry_i:exit_i + 1] - entry_fill)
    mfe_i = int(path.argmax())
    early = path[: min(len(path), 6)]
    board_reason = trig.get("outcome")

    row = {
        "id": trig["id"],
        "session": trig["session"],
        "symbol": symbol,
        "direction": trig["kind"],
        "triggered_at": ist(trig["triggeredAt"]),
        "signal_at": ist(seen),
        "entry_at": ist(at[entry_i] + MINUTE),
        "exit_at": ist(at[exit_i] + MINUTE),
        "hold_min": (at[exit_i] - at[entry_i]) / MINUTE,
        "lot": lot,
        "signal_price": float(trig["context"]["seenPrice"]),
        "entry_price": float(entry_fill),
        "exit_price": float(exit_fill),
        "stop": stop,
        "target": (trig.get("target") or {}).get("price"),
        "target_name": (trig.get("target") or {}).get("name"),
        "risk_pts": float(risk),
        "risk_pct": float(risk / entry_fill * 100),
        "gross_pnl": float(gross_pts * lot),
        "charges": float(charges),
        "net_pnl": float(net_rupees),
        "net_pnl_pct": float(net_pts / entry_fill * 100),
        "r_multiple": float(net_pts / risk),
        "mfe_pct": float(path.max() / entry_fill * 100),
        "mae_pct": float(path.min() / entry_fill * 100),
        "mfe_r": float(path.max() / risk),
        "mae_r": float(path.min() / risk),
        "mfe_min": float(mfe_i),
        "mfe5_r": float(early.max() / risk),
        "mae5_r": float(early.min() / risk),
        "exit_reason": reason,
        "board_stale_reason": board_reason,
        "board_decision": trig.get("decision"),
        "board_closed_by": trig.get("closedBy"),
        "minute_of_day": ist(seen).hour * 60 + ist(seen).minute,
    }
    row.update(flatten_features(trig, direction))
    row.update(candle_features(bars, symbol, seen, direction))
    row.update(market_features(breadth, seen, direction))
    if row.get("atr14_pct") and row["atr14_pct"] > 0:
        row["stop_dist_atr"] = row["stop_dist_pct"] / row["atr14_pct"] if row.get("stop_dist_pct") is not None else None
        row["entry_past_zone_atr"] = row["entry_past_zone_pct"] / row["atr14_pct"] if row.get("entry_past_zone_pct") is not None else None
    return row


def run(triggers: list[dict], cfg: Config, sessions: list[str] | None = None, breadth: dict[str, pd.DataFrame] | None = None) -> pd.DataFrame:
    by_session: dict[str, list[dict]] = {}
    for trig in triggers:
        if sessions and trig["session"] not in sessions:
            continue
        by_session.setdefault(trig["session"], []).append(trig)
    rows = []
    for date in sorted(by_session):
        bars = SessionBars(date)
        bars.square_off_ms = ms_at(date, cfg.execution.square_off) if cfg.execution.square_off else None
        b = (breadth or {}).get(date)
        # Chronological: by the minute each trigger was read.
        for trig in sorted(by_session[date], key=lambda x: (x["seenAt"], x["symbol"])):
            row = simulate_trade(trig, bars, cfg, b)
            if row:
                rows.append(row)
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame = frame.sort_values(["entry_at", "symbol"]).reset_index(drop=True)
    return frame


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--triggers", type=Path, default=OUT_DIR / "triggers.jsonl")
    p.add_argument("--out", type=Path, default=OUT_DIR / "backtest_trades.csv")
    p.add_argument("--sessions", help="comma list; default every exported session")
    p.add_argument("--entry-delay", type=int, default=1)
    p.add_argument("--square-off", default="15:20")
    p.add_argument("--slippage-bps", type=float, default=1.0)
    p.add_argument("--half-spread-bps", type=float, default=1.0)
    p.add_argument("--brokerage", type=float, default=20.0, help="rupees per order")
    p.add_argument("--min-risk-bps", type=float, default=10.0)
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = Config(
        costs=Costs(slippage_bps=args.slippage_bps, half_spread_bps=args.half_spread_bps, brokerage_per_order=args.brokerage),
        execution=Execution(entry_delay=args.entry_delay, square_off=args.square_off, min_risk_bps=args.min_risk_bps),
    )
    triggers = load_triggers(args.triggers)
    breadth = load_breadth(OUT_DIR / "breadth.json")
    sessions = args.sessions.split(",") if args.sessions else None
    trades = run(triggers, cfg, sessions, breadth)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    trades.to_csv(args.out, index=False)
    (args.out.with_suffix(".config.json")).write_text(json.dumps(asdict(cfg), indent=1))
    missed = sum(1 for t in triggers if t.get("decision") == "missed" and (not sessions or t["session"] in sessions))
    print(f"{len(trades)} trades from {len(triggers)} triggers ({missed} missed: never in play) -> {args.out}")
    if not trades.empty:
        print(trades.groupby("session").agg(trades=("net_pnl", "size"), win=("net_pnl", lambda s: (s > 0).mean() * 100), net=("net_pnl", "sum"), avg_r=("r_multiple", "mean")).round(2).to_string())


if __name__ == "__main__":
    main()
