"""Entry, stop and targets for a scanner alert, from its pattern structure and ATR.

Entry: a triggered alert is taken at the signal close; a setup is a buy-stop just above
the pattern's breakout level. Stop: just under the pattern's own low, widened to at
least ``MIN_RISK_ATR`` and capped at ``MAX_RISK_ATR``. Targets: 2R and 3R (a pole &
flag's second target is its measured move when that is farther).
"""

from __future__ import annotations

from typing import Any

from .analysis import average_true_range

ENTRY_BUFFER_PCT = 0.1
STOP_BUFFER_ATR = 0.1
MIN_RISK_ATR = 1.0
MAX_RISK_ATR = 2.5
TARGET_R = (2.0, 3.0)


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out > 0 else None


def _low(candles: list[dict[str, Any]], bars: int) -> float:
    return min(float(c["low"]) for c in candles[-bars:])


def _high(candles: list[dict[str, Any]], bars: int) -> float:
    return max(float(c["high"]) for c in candles[-bars:])


def _structure(
    pattern: str, details: dict[str, Any], candles: list[dict[str, Any]]
) -> tuple[float, str, float, str]:
    """(breakout level, its name, structural low, its name) for a pattern."""
    last = candles[-1]
    bar_high, bar_low = float(last["high"]), float(last["low"])

    if pattern == "pole_flag":
        high, low = _num(details.get("flag_high")), _num(details.get("flag_low"))
        if high and low:
            return high, "flag high", low, "flag low"
    if pattern == "vcp":
        pivot = _num(details.get("pivot_high"))
        if pivot:
            return pivot, "10-day pivot", _low(candles, 5), "5-day low"
    if pattern == "darvas_pre_setup":
        pivot = _num(details.get("pivot_high_20d"))
        if pivot:
            return pivot, "20-day high", _low(candles, 10), "box low (10-day)"
    if pattern == "tight_range_near_pivot":
        pivot = _num(details.get("pivot_high"))
        window = int(details.get("range_window") or 5)
        if pivot:
            return pivot, "20-day pivot", _low(candles, window), f"{window}-day range low"
    if pattern == "inside_bar_cluster":
        mother_date = str(details.get("mother_date") or "")
        mother = next((c for c in candles if str(c["date"]) == mother_date), None)
        if mother:
            return float(mother["high"]), "mother-bar high", float(mother["low"]), "mother-bar low"
    if pattern == "high_tight_flag":
        return _high(candles, 10), "flag high", _low(candles, 10), "flag low (10-day)"
    return bar_high, "signal-day high", bar_low, "signal-day low"


def build_trade_plan(signal: dict[str, Any], candles: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Plan for one alert; ``candles`` end on the signal date (at least 15 bars)."""
    if len(candles) < 15 or str(candles[-1]["date"]) != str(signal["trade_date"]):
        return None
    atr = average_true_range(candles)
    if not atr:
        return None

    close = float(candles[-1]["close"])
    triggered = bool(signal.get("triggered_today"))
    details = signal.get("details") or {}
    level, level_name, low, low_name = _structure(str(signal["pattern_type"]), details, candles)

    if triggered:
        entry, entry_basis = close, "signal-day close"
    else:
        entry = max(close, level * (1 + ENTRY_BUFFER_PCT / 100))
        entry_basis = f"buy-stop above {level_name}" if entry > close else f"{level_name} already cleared: close"

    stop = low - STOP_BUFFER_ATR * atr
    stop_basis = f"below {low_name}"
    if entry - stop < MIN_RISK_ATR * atr:
        stop, stop_basis = entry - MIN_RISK_ATR * atr, f"{MIN_RISK_ATR:g}×ATR (the {low_name} is too close)"
    elif entry - stop > MAX_RISK_ATR * atr:
        stop, stop_basis = entry - MAX_RISK_ATR * atr, f"{MAX_RISK_ATR:g}×ATR cap (the {low_name} is too far)"
    risk = entry - stop

    targets = [{"price": round(entry + r * risk, 2), "r": r, "basis": f"{r:g}R"} for r in TARGET_R]
    measured = _num(details.get("target_price")) if signal["pattern_type"] == "pole_flag" else None
    if measured and measured > targets[-1]["price"]:
        targets[-1] = {"price": round(measured, 2), "r": round((measured - entry) / risk, 1), "basis": "measured move"}

    return {
        "entry": round(entry, 2),
        "entry_basis": entry_basis,
        "entry_type": "close" if entry == close else "buy_stop",
        "stop": round(stop, 2),
        "stop_basis": stop_basis,
        "risk_pct": round(risk / entry * 100, 2),
        "risk_atr": round(risk / atr, 2),
        "atr": round(atr, 2),
        "targets": targets,
    }
