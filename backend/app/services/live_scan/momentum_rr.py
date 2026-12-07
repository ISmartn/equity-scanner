"""Asymmetric momentum board: fresh positioning, sustained flow, a tight structural stop, and room to run.

Pure functions over the quotes ``LiveBook.export_quotes`` publishes. No lock,
no database, no clock unless one is passed. Every threshold comes from one
``MomentumConfig`` so a backtest can replay the same code with other values.

Order of evaluation for one stock:

1. Universe: F&O stock, not banned, priced, fresh.
2. Direction: price and VWAP on the same side of the day.
3. Setup: VWAP pullback, fresh breakout, or momentum expansion (first match).
4. Stop: the setup's structure, widened to the noise floor, capped in ATR.
5. Target: the nearest obstacle or the ATR room left, whichever is closer.
6. Gates: extension, liquidity, futures build-up, participation, reward to risk.
7. Score: momentum quality and entry-risk quality, 0 to 100 each.

The noise floor is applied before reward to risk. A stop inside the noise
makes any target look like a large multiple of the risk; the order-flow
backtest's highest reward-to-risk fifth was its worst.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Any, Sequence

from .clocks import session_minute
from .momentum_config import MomentumConfig, get_config
from .ranker import session_rvol, trend_side

_LONG_BREAKS = (("prior_high", "previous day high"), ("orb_high", "opening range high"), ("coil_high", "8-day coil high"), ("high_20", "20-day high"))
_SHORT_BREAKS = (("prior_low", "previous day low"), ("coil_low", "8-day coil low"), ("low_20", "20-day low"))
_LONG_OBSTACLES = (("prior_high", "pdh"), ("high_20", "high_20"), ("coil_high", "coil_high"), ("day_high", "day_high"), ("swing_high_5", "swing_high_5"), ("oi_resistance", "oi_resistance"))
_SHORT_OBSTACLES = (("prior_low", "pdl"), ("low_20", "low_20"), ("coil_low", "coil_low"), ("day_low", "day_low"), ("swing_low_5", "swing_low_5"), ("oi_support", "oi_support"))
_SETUP_LABELS = {"VWAP_PULLBACK": "VWAP pullback", "FRESH_BREAKOUT": "Fresh breakout", "MOMENTUM_EXPANSION": "Momentum expansion"}


class Rejected(Exception):
    """One gate failed; the message is the reason shown on the row."""


@dataclass
class _Plan:
    setup_type: str
    stop_struct: float
    stop_basis: str
    invalidation: str


@dataclass
class _Eval:
    """Everything measured for one stock, filled as the gates run."""

    reasons: list[str] = field(default_factory=list)
    features: dict[str, Any] = field(default_factory=dict)
    components: dict[str, float] = field(default_factory=dict)


# ----------------------------------------------------------------- helpers


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 and number == number else None


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _r(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(float(value), digits)


def _pct(now: float, base: float) -> float | None:
    return (now - base) / base * 100.0 if base > 0 else None


def classify_buildup(price_change_pct: float, oi_change_pct: float, config: MomentumConfig) -> str:
    """The four futures quadrants, with the config's floors. Inside either floor is neutral."""
    up = price_change_pct > config.oi_price_floor_pct
    down = price_change_pct < -config.oi_price_floor_pct
    oi_up = oi_change_pct > config.oi_floor_pct
    oi_down = oi_change_pct < -config.oi_floor_pct
    if up and oi_up:
        return "long_buildup"
    if up and oi_down:
        return "short_covering"
    if down and oi_up:
        return "short_buildup"
    if down and oi_down:
        return "long_unwinding"
    return "neutral"


def atr_5m(bars: Sequence[Any], period: int) -> float | None:
    """ATR of 5-minute bars built from the 1-minute ring. Too few groups: the 1-minute ATR times √5."""
    groups: list[tuple[float, float, float]] = []
    current: int | None = None
    for bar in bars:
        bucket = bar.index // 5
        if bucket != current:
            groups.append((bar.high, bar.low, bar.close))
            current = bucket
        else:
            high, low, _close = groups[-1]
            groups[-1] = (max(high, bar.high), min(low, bar.low), bar.close)
    if len(groups) >= 3:
        ranges = [
            max(high, prev_close) - min(low, prev_close)
            for (high, low, _close), (_ph, _pl, prev_close) in zip(groups[1:], groups[:-1])
        ]
        return sum(ranges[-period:]) / len(ranges[-period:])
    if len(bars) >= 5:
        ranges = [bar.high - bar.low for bar in bars[-period:]]
        return (sum(ranges) / len(ranges)) * 5 ** 0.5
    return None


def efficiency(closes: Sequence[float], direction: int) -> float | None:
    """Net move the trade's way over the path travelled; 0 when the net move is against it."""
    if len(closes) < 3:
        return None
    path = sum(abs(b - a) for a, b in zip(closes[:-1], closes[1:]))
    return max(0.0, direction * (closes[-1] - closes[0])) / path if path > 0 else 0.0


def swing_pivot(bars: Sequence[Any], direction: int, ltp: float, lookback: int, wing: int) -> float | None:
    """The latest confirmed pullback low (long) or high (short) beyond the price, within ``lookback`` bars."""
    window = list(bars[-lookback:])
    for i in range(len(window) - 1 - wing, wing - 1, -1):
        if direction > 0:
            low = window[i].low
            if low < ltp and all(low < window[j].low for j in range(i - wing, i + wing + 1) if j != i):
                return low
        else:
            high = window[i].high
            if high > ltp and all(high > window[j].high for j in range(i - wing, i + wing + 1) if j != i):
                return high
    return None


def _crossed(bars: Sequence[Any], level: float, direction: int, lookback: int) -> int | None:
    """Index of the bar that first closed through ``level`` within the last ``lookback`` bars."""
    start = max(1, len(bars) - lookback)
    for i in range(start, len(bars)):
        now = direction * (bars[i].close - level)
        before = direction * (bars[i - 1].close - level)
        if now > 0 and before <= 0:
            return i
    return None


# ------------------------------------------------------------- the reading


def _oi_reading(quote: dict[str, Any], direction: int, config: MomentumConfig) -> tuple[str, str, float | None, bool]:
    """(buildup type, kind for this direction, day OI change %, fresh in the last bars)."""
    fut_ltp = _num(quote.get("fut_ltp"))
    fut_prev = _num(quote.get("fut_prev_close"))
    oi = _num(quote.get("fut_oi"))
    poi = _num(quote.get("fut_poi"))
    days = quote.get("days_to_expiry")
    if isinstance(days, int) and 0 <= days <= config.swing_rollover_days:
        return "rollover", "neutral", None, False
    if not (fut_ltp and fut_prev and oi and poi):
        return "unavailable", "neutral", None, False
    price_change = _pct(fut_ltp, fut_prev) or 0.0
    oi_change = _pct(oi, poi) or 0.0
    buildup = classify_buildup(price_change, oi_change, config)
    fresh = False
    fut_bars = list(quote.get("fut_bars") or ())[-config.oi_fresh_bars:]
    if len(fut_bars) >= 2 and fut_bars[0].oi > 0 and fut_bars[0].close > 0:
        recent_oi = _pct(fut_bars[-1].oi, fut_bars[0].oi) or 0.0
        recent_move = fut_bars[-1].close - fut_bars[0].close
        fresh = recent_oi >= config.oi_fresh_floor_pct and direction * recent_move > 0
    opened, covered = ("long_buildup", "short_covering") if direction > 0 else ("short_buildup", "long_unwinding")
    if buildup == opened:
        kind = "fresh"
    elif buildup == covered:
        kind = "covering"
    elif buildup == "neutral":
        kind = "neutral"
    else:
        kind = "opposing"
    return buildup, kind, oi_change, fresh


def _market_moves(quotes: Sequence[dict[str, Any]]) -> tuple[float | None, dict[str, float]]:
    """Nifty's change (the median stock when the index is not streaming) and each sector's median, once per pass."""
    nifty: float | None = None
    by_sector: dict[str, list[float]] = {}
    for quote in quotes:
        ltp = _num(quote.get("ltp"))
        prev = _num(quote.get("prev_close"))
        if not ltp or not prev:
            continue
        change = (ltp - prev) / prev * 100.0
        if quote.get("kind") == "index":
            if str(quote.get("symbol")).upper() in {"NIFTY", "NIFTY50", "NIFTY 50"}:
                nifty = change
            continue
        sector = quote.get("sector")
        if sector:
            by_sector.setdefault(str(sector), []).append(change)
    sectors = {name: statistics.median(values) for name, values in by_sector.items() if len(values) >= 3}
    if nifty is None:
        changes = [value for values in by_sector.values() for value in values]
        nifty = statistics.median(changes) if changes else None
    return nifty, sectors


def _sustained_rvol(quote: dict[str, Any], bars: Sequence[Any], config: MomentumConfig) -> float | None:
    """Median of the last few minutes, each against its time-of-day share of an average day."""
    avg = _num(quote.get("avg_volume_20"))
    if not avg:
        return None
    per_minute = avg / 375.0
    history = list(quote.get("minute_history") or [])
    weights = list(quote.get("minute_weights") or [])
    if len(history) >= config.sustained_bars and len(weights) == len(history):
        recent = [volume / weight if weight > 0 else float(volume) for volume, weight in zip(history, weights)][-config.sustained_bars:]
    else:
        recent = [float(bar.volume) for bar in bars[-config.sustained_bars:]]
    if len(recent) < config.sustained_bars:
        return None
    return statistics.median(recent) / per_minute


# ------------------------------------------------------------------ setups


def _find_setup(quote: dict[str, Any], bars: Sequence[Any], direction: int, ltp: float, vwap: float,
                atr: float, atr5: float, ext: float, config: MomentumConfig) -> _Plan:
    buffer = config.stop_buffer_atr5 * atr5
    recent = bars[-config.pullback_lookback:]
    last = bars[-1]

    touched = any(direction * (bar.low if direction > 0 else bar.high) - direction * (bar.vwap or vwap) <= config.pullback_touch_atr * atr for bar in recent)
    if touched and direction * (last.close - last.open) > 0:
        extreme = min(bar.low for bar in recent) if direction > 0 else max(bar.high for bar in recent)
        beyond_vwap = extreme < vwap if direction > 0 else extreme > vwap
        level = extreme if beyond_vwap else vwap
        side = "below" if direction > 0 else "above"
        return _Plan(
            setup_type="VWAP_PULLBACK",
            stop_struct=level - direction * buffer,
            stop_basis="pullback_low" if beyond_vwap else "vwap",
            invalidation=f"A 5-minute close {side} VWAP ({vwap:.2f}), or a print {side} the stop",
        )

    breaks = _LONG_BREAKS if direction > 0 else _SHORT_BREAKS
    best: tuple[int, float, str] | None = None
    for key, name in breaks:
        if key == "orb_high" and not quote.get("orb_locked"):
            continue
        level = _num(quote.get(key))
        if not level or direction * (ltp - level) <= 0 or direction * (ltp - level) > config.breakout_max_past_atr * atr:
            continue
        at = _crossed(bars, level, direction, config.breakout_lookback)
        if at is None:
            continue
        baseline = [bar.volume for bar in bars[max(0, at - 20):at] if bar.volume > 0]
        burst = bars[at].volume / statistics.median(baseline) if len(baseline) >= 5 and statistics.median(baseline) > 0 else None
        if burst is None or burst < config.breakout_min_burst:
            continue
        if best is None or at > best[0]:
            best = (at, level, name)
    if best is not None:
        _at, level, name = best
        side = "below" if direction > 0 else "above"
        return _Plan(
            setup_type="FRESH_BREAKOUT",
            stop_struct=level - direction * buffer,
            stop_basis="breakout_level",
            invalidation=f"A close back {side} the {name} ({level:.2f}), or a print {side} the stop",
        )

    if config.expansion_min_ext_atr <= ext <= config.max_vwap_ext_atr:
        pivot = swing_pivot(bars, direction, ltp, config.pivot_lookback, config.pivot_wing)
        if pivot is not None:
            side = "below" if direction > 0 else "above"
            return _Plan(
                setup_type="MOMENTUM_EXPANSION",
                stop_struct=pivot - direction * buffer,
                stop_basis="swing_pivot",
                invalidation=f"A print {side} the swing {'low' if direction > 0 else 'high'} ({pivot:.2f}), or the futures build-up turning to unwinding",
            )
    raise Rejected("No setup: not a VWAP pullback, a fresh breakout, or an expansion with a swing pivot")


def _targets(quote: dict[str, Any], direction: int, ltp: float, risk: float, atr: float, used: float,
             config: MomentumConfig) -> tuple[float, str, float, str]:
    """Target 1: the nearer of the closest obstacle and the ATR room left. Target 2: the next obstacle, or the extension."""
    room = (config.day_range_budget_atr - used) * atr
    if room <= 0:
        raise Rejected(f"No room left: the day has already moved {used:.2f} ATR this way")
    keys = _LONG_OBSTACLES if direction > 0 else _SHORT_OBSTACLES
    obstacles = sorted(
        ((level, name) for key, name in keys if (level := _num(quote.get(key))) and direction * (level - ltp) > 1e-9),
        key=lambda item: direction * (item[0] - ltp),
    )
    room_target = ltp + direction * room
    if obstacles and direction * (obstacles[0][0] - room_target) < 0:
        t1, t1_basis = obstacles[0]
    else:
        t1, t1_basis = room_target, "atr_room"
    beyond = [(level, name) for level, name in obstacles if direction * (level - t1) > 1e-9]
    if beyond:
        t2, t2_basis = beyond[0]
    else:
        t2, t2_basis = ltp + direction * config.t2_extension_atr * atr, "atr_extension"
    if direction * (t2 - t1) <= 0:
        t2, t2_basis = t1 + direction * risk, "t1_plus_risk"
    return t1, t1_basis, t2, t2_basis


# ----------------------------------------------------------------- scoring


def _momentum_quality(ev: _Eval, kind: str, oi_change: float | None, fresh: bool, config: MomentumConfig) -> float:
    f = ev.features
    oi_scale = _clamp(abs(oi_change or 0.0) / (2.0 * config.oi_floor_pct))
    if kind == "fresh":
        oi = 0.5 + 0.3 * oi_scale + (0.2 if fresh else 0.0)
    elif kind == "covering":
        oi = 0.4 * oi_scale
    else:
        oi = 0.25
    volume = 0.6 * _clamp((f["rvol_session"] - 1.0) / 2.0) + 0.4 * _clamp((f["rvol_sustained"] - 1.0) / 2.0)
    book = f.get("book_imbalance")
    flow = 0.75 * (0.5 * _clamp(f["delta_ratio_15"] / 0.3) + 0.5 * _clamp((f["delta_persistence"] - 0.5) / 0.5))
    flow += 0.25 * (0.5 if book is None else _clamp(0.5 + book / 0.6))
    trend = 0.5 * _clamp((f["vwap_hold"] - 0.5) / 0.5) + 0.5 * _clamp((f.get("efficiency") or 0.0) / 0.6)
    rs_parts = [_clamp(0.5 + 0.5 * value / config.rs_full_marks_atr) for value in (f.get("rs_nifty_atr"), f.get("rs_sector_atr")) if value is not None]
    rs = sum(rs_parts) / len(rs_parts) if rs_parts else 0.5
    parts = {
        "oi": config.w_oi * oi,
        "volume": config.w_volume * volume,
        "flow": config.w_flow * flow,
        "trend": config.w_trend * trend,
        "rs": config.w_rs * rs,
    }
    ev.components.update({key: round(value, 2) for key, value in parts.items()})
    return sum(parts.values())


def _entry_risk_quality(ev: _Eval, rr: float, stop_basis: str, config: MomentumConfig) -> float:
    f = ev.features
    span = max(1e-9, config.max_vwap_ext_atr - config.full_marks_ext_atr)
    extension = 1.0 - _clamp((f["ext_vwap_atr"] - config.full_marks_ext_atr) / span)
    rr_part = _clamp((rr - config.min_rr) / max(1e-9, config.rr_score_cap - config.min_rr))
    stop = config.noise_floor_stop_quality if stop_basis == "noise_floor" else 1.0
    spreads = [value / limit for value, limit in ((f.get("spread_pct"), config.max_spread_pct), (f.get("fut_spread_pct"), config.max_fut_spread_pct)) if value is not None and limit > 0]
    liquidity = 1.0 - _clamp(max(spreads)) if spreads else 0.5
    parts = {
        "extension": config.w_extension * extension,
        "rr": config.w_rr * rr_part,
        "stop": config.w_stop * stop,
        "liquidity": config.w_liquidity * liquidity,
    }
    ev.components.update({key: round(value, 2) for key, value in parts.items()})
    return sum(parts.values())


# ------------------------------------------------------------- swing plan


def swing_plan(quote: dict[str, Any], direction: int, config: MomentumConfig) -> dict[str, Any]:
    """Two to five sessions on daily structure. Independent of the intraday gates."""
    if not config.swing_enabled:
        return {"eligible": False, "reason": "Swing plans are switched off"}
    ltp = _num(quote.get("ltp")) or 0.0
    prev_close = _num(quote.get("prev_close")) or 0.0
    atr_pct = _num(quote.get("atr_pct"))
    if not ltp or not prev_close or not atr_pct:
        return {"eligible": False, "reason": "No daily ATR or price"}
    if ltp < config.min_price:
        return {"eligible": False, "reason": f"Price is under ₹{config.min_price:.0f}"}
    if (_num(quote.get("avg_volume_20")) or 0.0) * prev_close / 1e7 < config.min_turnover_cr:
        return {"eligible": False, "reason": f"Average turnover is under ₹{config.min_turnover_cr:.0f} cr"}
    buildup, kind, _oi_change, _fresh = _oi_reading(quote, direction, config)
    if kind == "opposing":
        return {"eligible": False, "reason": f"Futures show {buildup.replace('_', ' ')} against this side", "oi_buildup_type": buildup}
    atr = atr_pct / 100.0 * prev_close
    side = trend_side(prev_close, _num(quote.get("sma20")), quote.get("trend_20_pct"))
    if side != ("buy" if direction > 0 else "sell"):
        return {"eligible": False, "reason": "The 20-day trend does not agree with today's direction"}
    eff = quote.get("efficiency_20")
    if not isinstance(eff, (int, float)) or eff < config.swing_min_efficiency:
        return {"eligible": False, "reason": "The 20-day path is a range"}
    days = quote.get("days_to_expiry")
    if isinstance(days, int) and 0 <= days <= config.swing_rollover_days:
        return {"eligible": False, "reason": "Expiry is too close to hold a future for days"}
    if direction > 0:
        lows = [value for value in (_num(quote.get("swing_low_5")), _num(quote.get("prior_low"))) if value]
        structure = min(lows) if lows else None
    else:
        highs = [value for value in (_num(quote.get("swing_high_5")), _num(quote.get("prior_high"))) if value]
        structure = max(highs) if highs else None
    if structure is None or direction * (ltp - structure) <= 0:
        return {"eligible": False, "reason": "No daily swing level behind the price"}
    risk = direction * (ltp - structure)
    basis = "daily_swing"
    if risk < config.swing_min_stop_atr * atr:
        risk, basis = config.swing_min_stop_atr * atr, "atr_floor"
    if risk > config.swing_max_stop_atr * atr:
        return {"eligible": False, "reason": f"The daily swing stop is {risk / atr:.2f} ATR away, over {config.swing_max_stop_atr} ATR"}
    stop = ltp - direction * risk
    edge = _num(quote.get("high_20" if direction > 0 else "low_20"))
    atr_target = ltp + direction * config.swing_t1_atr * atr
    if edge and direction * (edge - ltp) > 0 and direction * (edge - atr_target) < 0:
        t1, t1_basis = edge, "high_20" if direction > 0 else "low_20"
    else:
        t1, t1_basis = atr_target, "atr_multiple"
    t2 = ltp + direction * max(config.swing_t2_atr * atr, abs(t1 - ltp) + risk)
    rr = abs(t1 - ltp) / risk
    plan = {
        "stop_loss": _r(stop), "stop_basis": basis, "target_1": _r(t1), "target_1_basis": t1_basis,
        "target_2": _r(t2), "rr_ratio": _r(rr), "rr_ratio_t2": _r(abs(t2 - ltp) / risk),
        "risk_pct": _r(risk / ltp * 100.0), "oi_buildup_type": buildup,
        "note": "Confirm on a close at or after 15:00, or next session",
    }
    if rr < config.swing_min_rr:
        return {"eligible": False, "reason": f"Swing reward to risk {rr:.2f} is under {config.swing_min_rr}", **plan}
    return {"eligible": True, "reason": None, **plan}


# ---------------------------------------------------------------- one stock


def evaluate(
    quote: dict[str, Any],
    *,
    progress: float,
    now: float | None = None,
    config: MomentumConfig | None = None,
    nifty_change_pct: float | None = None,
    sector_change_pct: float | None = None,
) -> dict[str, Any] | None:
    """One row of the board, qualified or rejected with its reasons. None for indexes and non-F&O names."""
    config = config or get_config()
    if quote.get("kind") == "index" or quote.get("segment") == "cash":
        return None
    ev = _Eval()
    row: dict[str, Any] = {
        "symbol": quote.get("symbol"), "company_name": quote.get("company_name"), "sector": quote.get("sector"),
        "kind": quote.get("kind") or "equity", "segment": quote.get("segment") or "fno",
        "ltp": _r(_num(quote.get("ltp"))), "status": "rejected", "direction": None, "setup_type": None,
        "setup_label": None, "horizon": None, "entry_zone": None, "stop_loss": None, "stop_basis": None,
        "target_1": None, "target_1_basis": None, "target_2": None, "target_2_basis": None,
        "risk_pct": None, "rr_ratio": None, "rr_ratio_t2": None, "oi_buildup_type": None, "oi_fresh": None,
        "invalidation_reason": None, "score": None, "momentum_quality": None, "entry_risk_quality": None,
        "components": ev.components, "features": ev.features, "swing": None, "reject_reasons": ev.reasons,
        "config_version": config.version,
    }
    direction = 0
    try:
        direction = _evaluate_intraday(quote, row, ev, progress, now, config, nifty_change_pct, sector_change_pct)
    except Rejected as exc:
        ev.reasons.append(str(exc))
    if direction == 0:
        ltp = _num(quote.get("ltp")) or 0.0
        prev = _num(quote.get("prev_close")) or 0.0
        direction = 1 if ltp > prev > 0 else -1 if 0 < ltp < prev else 0
    if direction and not quote.get("fo_ban"):
        row["swing"] = swing_plan(quote, direction, config)
    if row["status"] != "qualified" and row["swing"] and row["swing"].get("eligible"):
        _promote_swing(row, quote, direction)
    return row


def _promote_swing(row: dict[str, Any], quote: dict[str, Any], direction: int) -> None:
    swing = row["swing"]
    ltp = _num(quote.get("ltp")) or 0.0
    row.update({
        "status": "qualified", "horizon": "swing", "direction": "long" if direction > 0 else "short",
        "setup_type": "DAILY_TREND", "setup_label": "Daily trend",
        "entry_zone": {"low": _r(ltp * 0.998), "high": _r(ltp * 1.002)},
        "stop_loss": swing["stop_loss"], "stop_basis": swing["stop_basis"],
        "target_1": swing["target_1"], "target_1_basis": swing["target_1_basis"],
        "target_2": swing["target_2"], "target_2_basis": "atr_multiple",
        "risk_pct": swing["risk_pct"], "rr_ratio": swing["rr_ratio"], "rr_ratio_t2": swing["rr_ratio_t2"],
        "oi_buildup_type": swing["oi_buildup_type"],
        "invalidation_reason": f"A daily close beyond the stop ({swing['stop_loss']}); {swing['note'].lower()}",
    })


def _evaluate_intraday(quote: dict[str, Any], row: dict[str, Any], ev: _Eval, progress: float, now: float | None,
                       config: MomentumConfig, nifty_change_pct: float | None, sector_change_pct: float | None) -> int:
    f = ev.features
    if quote.get("fo_ban"):
        raise Rejected("In the F&O ban: no new positions")
    ltp = _num(quote.get("ltp"))
    prev_close = _num(quote.get("prev_close"))
    vwap = _num(quote.get("atp"))
    atr_pct = _num(quote.get("atr_pct"))
    if not ltp or not prev_close or not atr_pct:
        raise Rejected("No price, previous close, or daily ATR")
    if ltp < config.min_price:
        raise Rejected(f"Price is under ₹{config.min_price:.0f}")
    if now is not None:
        seen = quote.get("last_tick_at")
        if not isinstance(seen, (int, float)) or now - float(seen) > config.max_tick_age_sec:
            raise Rejected("No fresh print")
    if not vwap:
        raise Rejected("No VWAP yet")
    change_pct = (ltp - prev_close) / prev_close * 100.0
    if ltp > vwap and change_pct > 0:
        direction = 1
    elif ltp < vwap and change_pct < 0:
        direction = -1
    else:
        raise Rejected("Price and VWAP disagree on the day's side")
    row["direction"] = "long" if direction > 0 else "short"
    atr = atr_pct / 100.0 * prev_close

    # Session context first: the swing plan still runs when these stop the intraday one.
    if now is not None:
        minute = session_minute(now)
        if minute < config.entry_start_minute or minute >= config.entry_cutoff_minute:
            raise Rejected("Outside the intraday entry window")
    bars = list(quote.get("bars") or ())
    if len(bars) < config.min_session_bars:
        raise Rejected(f"Only {len(bars)} session minutes; {config.min_session_bars} needed")

    # Liquidity.
    spread_pct = quote.get("spread_pct")
    fut_spread_pct = quote.get("fut_spread_pct")
    f["spread_pct"] = _r(spread_pct, 3) if isinstance(spread_pct, (int, float)) else None
    f["fut_spread_pct"] = _r(fut_spread_pct, 3) if isinstance(fut_spread_pct, (int, float)) else None
    if f["spread_pct"] is not None and spread_pct > config.max_spread_pct:
        raise Rejected(f"Cash spread {spread_pct:.3f}% is over {config.max_spread_pct}%")
    if f["fut_spread_pct"] is not None and fut_spread_pct > config.max_fut_spread_pct:
        raise Rejected(f"Futures spread {fut_spread_pct:.3f}% is over {config.max_fut_spread_pct}%")
    avg_volume = _num(quote.get("avg_volume_20"))
    turnover_cr = (avg_volume or 0.0) * prev_close / 1e7
    f["turnover_cr"] = _r(turnover_cr, 1)
    if turnover_cr < config.min_turnover_cr:
        raise Rejected(f"Average turnover ₹{turnover_cr:.0f} cr is under ₹{config.min_turnover_cr:.0f} cr")

    # Extension.
    day_low = _num(quote.get("day_low")) or ltp
    day_high = _num(quote.get("day_high")) or ltp
    ext = direction * (ltp - vwap) / atr
    used = direction * (ltp - (day_low if direction > 0 else day_high)) / atr
    f["ext_vwap_atr"] = round(ext, 3)
    f["range_used_atr"] = round(used, 3)
    if ext > config.max_vwap_ext_atr:
        raise Rejected(f"Extended {ext:.2f} ATR from VWAP (cap {config.max_vwap_ext_atr})")
    if used > config.max_range_used_atr:
        raise Rejected(f"The day has used {used:.2f} ATR of range this way (cap {config.max_range_used_atr})")

    # Futures build-up.
    buildup, kind, oi_change, fresh = _oi_reading(quote, direction, config)
    row["oi_buildup_type"] = buildup
    row["oi_fresh"] = fresh
    f["oi_change_pct"] = _r(oi_change)
    if kind == "opposing":
        raise Rejected(f"Futures show {buildup.replace('_', ' ')} against a {row['direction']}")

    # Participation and order flow.
    rvol = session_rvol(float(quote.get("vtt") or 0), avg_volume, progress)
    sustained = _sustained_rvol(quote, bars, config)
    flow = [bar for bar in bars[-config.flow_bars:] if bar.volume > 0]
    total = sum(bar.volume for bar in flow)
    delta_ratio = direction * sum(bar.delta for bar in flow) / total if total > 0 else 0.0
    persist = bars[-config.persistence_bars:]
    persistence = sum(1 for bar in persist if direction * bar.delta > 0) / max(1, len(persist))
    hold = bars[-config.vwap_hold_bars:]
    vwap_hold = sum(1 for bar in hold if direction * (bar.close - (bar.vwap or vwap)) > 0) / max(1, len(hold))
    tbq = _num(quote.get("tbq"))
    tsq = _num(quote.get("tsq"))
    f.update({
        "rvol_session": _r(rvol or 0.0), "rvol_sustained": _r(sustained or 0.0),
        "delta_ratio_15": round(delta_ratio, 3), "delta_persistence": round(persistence, 2),
        "vwap_hold": round(vwap_hold, 2),
        "book_imbalance": round(direction * (tbq - tsq) / (tbq + tsq), 3) if tbq and tsq else None,
        "efficiency": _r(efficiency([bar.close for bar in bars[-config.efficiency_bars:]], direction), 3),
        "change_pct": round(change_pct, 2),
    })
    if nifty_change_pct is not None:
        f["rs_nifty"] = round(direction * (change_pct - nifty_change_pct), 2)
        f["rs_nifty_atr"] = round(f["rs_nifty"] / atr_pct, 3)
    if sector_change_pct is not None:
        f["rs_sector"] = round(direction * (change_pct - sector_change_pct), 2)
        f["rs_sector_atr"] = round(f["rs_sector"] / atr_pct, 3)
    if (rvol or 0.0) < config.min_rvol:
        raise Rejected(f"Session RVOL {rvol or 0:.2f} is under {config.min_rvol}")
    if (sustained or 0.0) < config.min_rvol_sustained:
        raise Rejected(f"Sustained RVOL {sustained or 0:.2f} is under {config.min_rvol_sustained}: a spike, not a flow")
    if delta_ratio < config.min_delta_ratio:
        raise Rejected(f"Order-flow delta {delta_ratio:.2f} is under {config.min_delta_ratio}")
    if persistence < config.min_delta_persistence:
        raise Rejected(f"Delta held the side in {persistence:.0%} of recent minutes (need {config.min_delta_persistence:.0%})")
    if vwap_hold < config.min_vwap_hold:
        raise Rejected(f"Held VWAP in {vwap_hold:.0%} of recent minutes (need {config.min_vwap_hold:.0%})")

    # Setup and stop.
    atr5 = atr_5m(bars, config.atr5_period) or 0.0
    f["atr5"] = _r(atr5, 3)
    plan = _find_setup(quote, bars, direction, ltp, vwap, atr, atr5, ext, config)
    row["setup_type"] = plan.setup_type
    row["setup_label"] = _SETUP_LABELS[plan.setup_type]
    structural = direction * (ltp - plan.stop_struct)
    if structural <= 0:
        raise Rejected("Price is already through the setup's stop")
    spread_abs = (spread_pct or 0.0) / 100.0 * ltp if isinstance(spread_pct, (int, float)) else 0.0
    floor = max(config.min_stop_atr5 * atr5, config.min_stop_pct / 100.0 * ltp, config.min_stop_spreads * spread_abs)
    cap = config.max_stop_atr * atr
    risk, stop_basis = structural, plan.stop_basis
    if risk < floor:
        risk, stop_basis = floor, "noise_floor"
    f["stop_atr"] = round(risk / atr, 3)
    if risk > cap:
        raise Rejected(f"Stop is {risk / atr:.2f} ATR away (cap {config.max_stop_atr}): a late entry")
    stop = ltp - direction * risk

    # Targets and reward to risk.
    t1, t1_basis, t2, t2_basis = _targets(quote, direction, ltp, risk, atr, used, config)
    rr = direction * (t1 - ltp) / risk
    rr2 = direction * (t2 - ltp) / risk
    row.update({
        "stop_loss": _r(stop), "stop_basis": stop_basis, "target_1": _r(t1), "target_1_basis": t1_basis,
        "target_2": _r(t2), "target_2_basis": t2_basis, "risk_pct": _r(risk / ltp * 100.0),
        "rr_ratio": _r(rr), "rr_ratio_t2": _r(rr2),
    })
    needed = config.covering_min_rr if kind == "covering" else config.min_rr
    if rr < needed:
        what = f"{buildup.replace('_', ' ')} needs" if kind == "covering" else "needs"
        raise Rejected(f"Reward to risk {rr:.2f} to {t1_basis}; {what} {needed}")

    # Scores.
    momentum = _momentum_quality(ev, kind, oi_change, fresh, config)
    entry_risk = _entry_risk_quality(ev, rr, stop_basis, config)
    mult = config.covering_mult if kind == "covering" else config.neutral_mult if kind == "neutral" else 1.0
    score = (config.momentum_share * momentum + (1.0 - config.momentum_share) * entry_risk) * mult
    row.update({"momentum_quality": _r(momentum, 1), "entry_risk_quality": _r(entry_risk, 1), "score": _r(score, 1)})
    if plan.setup_type == "MOMENTUM_EXPANSION" and score < config.expansion_min_score:
        raise Rejected(f"Expansion score {score:.1f} is under {config.expansion_min_score}")
    if score < config.min_score:
        raise Rejected(f"Score {score:.1f} is under {config.min_score}")

    # The worst fill inside the zone still clears the reward-to-risk gate.
    chase = max(0.0, min(0.15 * risk, (direction * (t1 - ltp) - needed * risk) / (1.0 + needed)))
    zone = sorted((ltp - direction * 0.25 * risk, ltp + direction * chase))
    row.update({
        "status": "qualified", "horizon": "intraday",
        "entry_zone": {"low": _r(zone[0]), "high": _r(zone[1])},
        "invalidation_reason": plan.invalidation.replace("the stop", f"the stop ({stop:.2f})"),
    })
    return direction


# ------------------------------------------------------------------- board


def rank_momentum_rr(
    quotes: Sequence[dict[str, Any]],
    *,
    progress: float,
    now: float | None = None,
    config: MomentumConfig | None = None,
) -> list[dict[str, Any]]:
    """Every F&O stock evaluated: qualified rows by score, then the rejected ones with their reasons."""
    config = config or get_config()
    nifty, sectors = _market_moves(quotes)
    rows: list[dict[str, Any]] = []
    for quote in quotes:
        if not quote.get("ltp"):
            continue
        row = evaluate(
            quote, progress=progress, now=now, config=config,
            nifty_change_pct=nifty, sector_change_pct=sectors.get(str(quote.get("sector"))),
        )
        if row is not None:
            rows.append(row)
    rows.sort(key=lambda row: (row["status"] != "qualified", row["horizon"] != "intraday", -(row["score"] or 0.0), str(row["symbol"])))
    return rows
