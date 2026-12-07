"""Historical first-hit rates for scanner alerts (version 1: empirical buckets, no model).

An alert is bucketed by pattern × status (trigger / setup) × score band, and
gets the share of past alerts in that bucket whose price reached
+2×ATR before −1×ATR within 20 sessions (see ``analysis.compute_first_hit``).
A bucket with too few past alerts falls back to pattern × status, then to the
pattern alone. Only alerts at least ``LOOKBACK_GAP_DAYS`` older than the viewed
date count, so a past date never sees outcomes that were not known yet.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from ...cache import get_cached, set_cache
from ...db.store import TimelineStore
from .analysis import FIRST_HIT_HORIZON, FIRST_HIT_STOP_ATR, FIRST_HIT_TARGET_ATR

MIN_SAMPLE = 30
LOOKBACK_GAP_DAYS = 31
CACHE_TTL_SECONDS = 600

_BAND_SQL = """
    CASE
        WHEN ps.score >= 100 THEN '100'
        WHEN ps.score >= 90 THEN '90-99'
        WHEN ps.score >= 80 THEN '80-89'
        ELSE '<80'
    END
"""


def score_band(score: float) -> str:
    if score >= 100:
        return "100"
    if score >= 90:
        return "90-99"
    if score >= 80:
        return "80-89"
    return "<80"


def _status(triggered: bool) -> str:
    return "trigger" if triggered else "setup"


def _bucket_counts(store: TimelineStore, cutoff: str) -> dict[tuple, list[int]]:
    """[up, down, total] per (pattern,), (pattern, status) and (pattern, status, band)."""
    with store.connection() as conn:
        rows = conn.execute(
            f"""
            SELECT ps.pattern_type AS pattern, ps.triggered_today AS triggered, {_BAND_SQL} AS band,
                   SUM(o.first_hit = 'up') AS up, SUM(o.first_hit = 'down') AS down, COUNT(*) AS n
            FROM signal_outcomes o
            JOIN pattern_signals ps ON ps.id = o.signal_id
            WHERE o.first_hit IS NOT NULL AND o.trade_date <= ?
            GROUP BY 1, 2, 3
            """,
            (cutoff,),
        ).fetchall()
    counts: dict[tuple, list[int]] = {}
    for r in rows:
        status = _status(bool(r["triggered"]))
        for key in ((r["pattern"],), (r["pattern"], status), (r["pattern"], status, r["band"])):
            acc = counts.setdefault(key, [0, 0, 0])
            acc[0] += int(r["up"])
            acc[1] += int(r["down"])
            acc[2] += int(r["n"])
    return counts


def load_odds_table(store: TimelineStore, trade_date: str) -> dict[tuple, list[int]]:
    cutoff = (date.fromisoformat(trade_date) - timedelta(days=LOOKBACK_GAP_DAYS)).isoformat()
    key = f"scanner:odds:{cutoff}"
    cached = get_cached(key)
    if cached is None:
        cached = _bucket_counts(store, cutoff)
        set_cache(key, cached, CACHE_TTL_SECONDS)
    return cached


def odds_for_signal(table: dict[tuple, list[int]], row: dict[str, Any]) -> dict[str, Any] | None:
    pattern = row["pattern_type"]
    status = _status(bool(row.get("triggered_today")))
    band = score_band(float(row["score"]))
    levels = (
        ((pattern, status, band), "pattern_status_score"),
        ((pattern, status), "pattern_status"),
        ((pattern,), "pattern"),
    )
    for key, basis in levels:
        counts = table.get(key)
        if counts and counts[2] >= MIN_SAMPLE:
            up, down, n = counts
            return {
                "up_pct": round(up / n * 100, 1),
                "down_pct": round(down / n * 100, 1),
                "none_pct": round((n - up - down) / n * 100, 1),
                "sample": n,
                "basis": basis,
                "status": status,
                "score_band": band,
                "target_atr": FIRST_HIT_TARGET_ATR,
                "stop_atr": FIRST_HIT_STOP_ATR,
                "horizon": FIRST_HIT_HORIZON,
            }
    return None
