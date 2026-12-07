"""Recreate past scanner runs from stored daily candles, for outcome statistics.

Each ticker's whole history is read once and the live per-ticker scan
(``engine._scan_ticker``) is replayed over it date by date, so history
signals come from the same detectors, gates and scores as a live run. Market
context and F&O metrics only exist from mid-2026; earlier dates get neutral
overlays.
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import os
from bisect import bisect_right
from typing import Any, Callable

from ...db.store import TimelineStore, get_store
from .context import MarketContext, load_market_context
from .engine import MIN_BARS, SCANNER_ENGINE_VERSION, _scan_ticker
from .fo_sync import finalize_signals_with_fo_data

logger = logging.getLogger(__name__)

HISTORY_ENGINE_VERSION = f"{SCANNER_ENGINE_VERSION}+history"
DATES_PER_CHUNK = 60

ProgressCallback = Callable[[dict[str, Any]], None]


class _CandleWindow:
    """Stands in for TimelineStore inside ``_scan_ticker``: serves one ticker's history as of a date."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.dates = [str(r["date"]) for r in rows]

    def get_recent_candles_for_scan(
        self, ticker: str, *, limit: int = 280, as_of_date: str | None = None, **_: Any
    ) -> list[dict[str, Any]]:
        end = bisect_right(self.dates, as_of_date) if as_of_date else len(self.rows)
        return self.rows[max(0, end - limit) : end]


# Read by forked workers; set by the parent before each pool starts.
_fundamentals: dict[str, Any] = {}
_contexts: dict[str, MarketContext] = {}


def _scan_ticker_history(job: tuple[dict[str, Any], list[str]]) -> list[dict[str, Any]]:
    meta, dates = job
    rows = get_store().get_recent_candles_for_scan(
        meta["ticker"],
        limit=100_000,
        as_of_date=dates[-1],
        instrument_token=meta["instrument_token"],
    )
    if len(rows) < MIN_BARS:
        return []
    window = _CandleWindow(rows)
    first_eligible = window.dates[MIN_BARS - 1]
    present = set(window.dates)
    signals: list[dict[str, Any]] = []
    for scan_date in dates:
        if scan_date < first_eligible or scan_date not in present:
            continue
        result = _scan_ticker(
            meta,
            scan_date=scan_date,
            run_id=0,
            db=window,  # type: ignore[arg-type]
            fundamentals_index=_fundamentals,
            market_ctx=_contexts[scan_date],
        )
        signals.extend(result.signals)
    return signals


def missing_scan_dates(
    store: TimelineStore,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[str]:
    """Candle dates with enough history to scan and no completed scanner run."""
    with store.connection() as conn:
        dates = [
            r["trade_date"]
            for r in conn.execute("SELECT DISTINCT trade_date FROM daily_candles ORDER BY trade_date")
        ]
        scanned = {
            r["trade_date"]
            for r in conn.execute("SELECT DISTINCT trade_date FROM scanner_runs WHERE status = 'completed'")
        }
    eligible = dates[MIN_BARS - 1 :]
    return [
        d
        for d in eligible
        if d not in scanned and (not date_from or d >= date_from) and (not date_to or d <= date_to)
    ]


def backfill_scanner_history(
    *,
    store: TimelineStore | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    workers: int | None = None,
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Scan every unscanned candle date, a chunk of dates at a time; finished chunks survive a stop."""
    global _fundamentals, _contexts
    db = store or get_store()
    dates = missing_scan_dates(db, date_from=date_from, date_to=date_to)
    if not dates:
        return {"dates_scanned": 0, "alerts": 0}

    tickers = db.list_scan_eligible_tickers(min_bars=MIN_BARS)
    _fundamentals = db.load_fundamentals_index()
    procs = workers or max(1, (os.cpu_count() or 2) - 2)
    ctx = mp.get_context("fork")
    total_alerts = 0

    for start in range(0, len(dates), DATES_PER_CHUNK):
        chunk = dates[start : start + DATES_PER_CHUNK]
        _contexts = {d: load_market_context(db, d) for d in chunk}
        by_date: dict[str, list[dict[str, Any]]] = {d: [] for d in chunk}
        with ctx.Pool(procs) as pool:
            jobs = ((meta, chunk) for meta in tickers)
            for done, signals in enumerate(pool.imap_unordered(_scan_ticker_history, jobs, chunksize=8), 1):
                for signal in signals:
                    by_date[signal["trade_date"]].append(signal)
                if on_progress and done % 250 == 0:
                    on_progress(
                        {
                            "chunk_from": chunk[0],
                            "chunk_to": chunk[-1],
                            "tickers_done": done,
                            "tickers_total": len(tickers),
                        }
                    )

        for scan_date in chunk:
            signals, _rejected = finalize_signals_with_fo_data(db, scan_date, by_date[scan_date])
            db.delete_scanner_data_for_date(scan_date)
            run_id = db.create_scanner_run(scan_date, engine_version=HISTORY_ENGINE_VERSION)
            for signal in signals:
                signal["run_id"] = run_id
            db.insert_pattern_signals(signals)
            db.finish_scanner_run(
                run_id,
                symbols_scanned=len(tickers),
                alerts_count=len(signals),
                status="completed",
                engine_version=HISTORY_ENGINE_VERSION,
            )
            total_alerts += len(signals)
        if on_progress:
            on_progress(
                {
                    "chunk_from": chunk[0],
                    "chunk_to": chunk[-1],
                    "dates_done": start + len(chunk),
                    "dates_total": len(dates),
                    "alerts": total_alerts,
                }
            )

    return {"dates_scanned": len(dates), "alerts": total_alerts, "engine_version": HISTORY_ENGINE_VERSION}
