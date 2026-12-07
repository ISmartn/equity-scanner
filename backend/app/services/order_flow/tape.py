"""The index tape: what the article's order-flow charts read, from the feed the lab already has.

Three readings, each descriptive (the board does not trade on them; they are
shown and logged with each trigger so a backtest can test them first):

- Delta. Buy-initiated minus sell-initiated volume per minute of the near-month
  future, from the live scan's full-mode feed (``live_scan/state.py``). The
  feed has no aggressor flag, so a print at or through the ask counts as a buy,
  at or through the bid as a sell, else the tick rule. It is an estimate.
  Cumulative delta adds it from the first bar the feed saw, and a divergence is
  the price moving one way over the last ``DIVERGENCE_MINUTES`` while the
  delta moved clearly the other.
- Book. Total quantity bid against total offered across the feed's depth (the
  exchange's ``tbq`` / ``tsq``): ``(bid - offer) / (bid + offer)``.
- Volume profile. The near month's 1-minute candles, each candle's volume
  spread evenly over the price bins its high-low range touches. The point of
  control is the heaviest bin; the value area grows from it, the heavier
  neighbour first, until it holds ``VALUE_AREA`` of the volume.
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any, Iterable

from ..live_scan.clocks import IST_OFFSET_SEC, open_minute_for_absolute

TAPE_MINUTES = 15
DIVERGENCE_MINUTES = 30
# A divergence needs the price to have moved this much (%) and the delta to lean this share of the volume the other way.
DIVERGENCE_MIN_MOVE_PCT = 0.05
DIVERGENCE_MIN_DELTA_SHARE = 0.10
MIN_DIVERGENCE_BARS = 10
VALUE_AREA = 0.70
# About this many bins across the price: Nifty near 26000 gets 5-point bins, Bank Nifty near 59000 10-point.
_BIN_SHARE = 0.0002
_NICE_STEPS = (0.05, 0.1, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50, 100, 200, 250, 500)


def bar_epoch_ms(session: str, index: int) -> float:
    """Epoch ms a sealed bar starts at: ``index`` minutes after the session's open on ``session`` (IST)."""
    day = date.fromisoformat(session).toordinal() - date(1970, 1, 1).toordinal()
    minute_of_day = open_minute_for_absolute(day * 1440) + index
    return float((day * 86400 + minute_of_day * 60 - IST_OFFSET_SEC) * 1000)


def tape_rows(session: str, bars: Iterable[Any]) -> list[list[float]]:
    """The hub's sealed bars as ``[at, open, high, low, close, volume, delta, oi]``, oldest first."""
    rows = [
        [bar_epoch_ms(session, bar.index), bar.open, bar.high, bar.low, bar.close, float(bar.volume), float(bar.delta), bar.oi]
        for bar in bars
        if bar.close > 0
    ]
    rows.sort(key=lambda row: row[0])
    return rows


def _sign(value: float) -> int:
    return 0 if abs(value) < 1e-12 else (1 if value > 0 else -1)


def tape_reading(rows: list[list[float]]) -> dict[str, Any] | None:
    """Delta over the last ``TAPE_MINUTES``, cumulative delta and the divergence, from ``tape_rows``. None without bars."""
    if not rows:
        return None
    cvd = 0.0
    series: list[list[float]] = []
    for at, _open, _high, _low, close, volume, delta, _oi in rows:
        cvd += delta
        series.append([at, close, volume, delta, cvd])
    recent = rows[-TAPE_MINUTES:]
    volume = sum(row[5] for row in recent)
    delta = sum(row[6] for row in recent)
    traded = [row for row in recent if row[5] > 0]
    buying = sum(1 for row in traded if row[6] > 0)
    return {
        "bars": series,
        "cvd": cvd,
        "minutes": len(rows),
        "delta15": delta,
        "volume15": volume,
        "deltaRatio15": delta / volume if volume > 0 else None,
        "buyShare15": buying / len(traded) if traded else None,
        "divergence": divergence(rows),
    }


def divergence(rows: list[list[float]], minutes: int = DIVERGENCE_MINUTES) -> dict[str, Any] | None:
    """Price one way over the last ``minutes``, delta clearly the other; None when they agree or either is too small.

    ``kind`` is ``bearish`` for a rise on net selling, ``bullish`` for a fall on net buying.
    """
    window = rows[-minutes:]
    if len(window) < MIN_DIVERGENCE_BARS:
        return None
    start = window[0][1] or window[0][4]
    end = window[-1][4]
    if not start > 0:
        return None
    move_pct = (end - start) / start * 100.0
    volume = sum(row[5] for row in window)
    delta = sum(row[6] for row in window)
    if volume <= 0 or abs(move_pct) < DIVERGENCE_MIN_MOVE_PCT:
        return None
    share = delta / volume
    if abs(share) < DIVERGENCE_MIN_DELTA_SHARE or _sign(share) == _sign(move_pct):
        return None
    return {
        "kind": "bearish" if move_pct > 0 else "bullish",
        "minutes": len(window),
        "priceChangePct": round(move_pct, 3),
        "deltaRatio": round(share, 3),
    }


def book_reading(near: dict[str, Any]) -> dict[str, Any] | None:
    """Total bid against total offer on the near month; None before the feed has sent both."""
    tbq = float(near.get("tbq") or 0.0)
    tsq = float(near.get("tsq") or 0.0)
    if not (tbq > 0 and tsq > 0):
        return None
    return {
        "bidQty": tbq,
        "askQty": tsq,
        "imbalance": round((tbq - tsq) / (tbq + tsq), 4),
        "bid": near.get("bid") or None,
        "ask": near.get("ask") or None,
        "topBidQty": near.get("bid_qty") or None,
        "topAskQty": near.get("ask_qty") or None,
    }


def profile_step(price: float) -> float:
    """A round bin size near ``price × _BIN_SHARE``."""
    target = price * _BIN_SHARE
    if not target > 0:
        return 1.0
    return min(_NICE_STEPS, key=lambda step: abs(math.log(step / target)))


def volume_profile(candles: list[dict[str, Any]], step: float | None = None) -> dict[str, Any] | None:
    """Point of control and value area from 1-minute ``{high, low, close, volume}`` candles; None without volume."""
    traded = [c for c in candles if (c.get("volume") or 0) > 0 and (c.get("close") or 0) > 0]
    if not traded:
        return None
    step = step or profile_step(traded[-1]["close"])
    bins: dict[int, float] = {}
    for candle in traded:
        high = float(candle.get("high") or candle["close"])
        low = float(candle.get("low") or candle["close"])
        first = math.floor(min(low, high) / step)
        last = math.floor(max(low, high) / step)
        share = float(candle["volume"]) / (last - first + 1)
        for index in range(first, last + 1):
            bins[index] = bins.get(index, 0.0) + share
    total = sum(bins.values())
    last_close = traded[-1]["close"]
    poc = max(bins, key=lambda index: (bins[index], -abs((index + 0.5) * step - last_close)))
    low_index = high_index = poc
    held = bins[poc]
    while held < total * VALUE_AREA:
        below = bins.get(low_index - 1, 0.0) if low_index - 1 >= min(bins) else -1.0
        above = bins.get(high_index + 1, 0.0) if high_index + 1 <= max(bins) else -1.0
        if below < 0 and above < 0:
            break
        if above >= below:
            high_index += 1
            held += max(above, 0.0)
        else:
            low_index -= 1
            held += max(below, 0.0)
    return {
        "step": step,
        "poc": round((poc + 0.5) * step, 2),
        "vah": round((high_index + 1) * step, 2),
        "val": round(low_index * step, 2),
        "volume": total,
        "bins": [[round(index * step, 2), round(bins[index], 1)] for index in sorted(bins)],
    }
