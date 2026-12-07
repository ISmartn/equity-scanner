#!/usr/bin/env python3
"""Recreate scanner runs for every unscanned candle date (2022 onward), then optionally evaluate outcomes."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.store import get_store
from app.services.scanner.history import backfill_scanner_history, missing_scan_dates
from app.services.scanner.outcomes import evaluate_and_store_outcomes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-date", default=None, help="YYYY-MM-DD inclusive")
    parser.add_argument("--to-date", default=None, help="YYYY-MM-DD inclusive")
    parser.add_argument("--workers", type=int, default=None, help="Processes (default: CPUs - 2)")
    parser.add_argument("--outcomes", action=argparse.BooleanOptionalAction, default=True,
                        help="Evaluate forward outcomes for all signals afterwards (default: on)")
    parser.add_argument("--dry-run", action="store_true", help="List the dates that would be scanned")
    args = parser.parse_args()

    store = get_store()
    if args.dry_run:
        dates = missing_scan_dates(store, date_from=args.from_date, date_to=args.to_date)
        print(f"{len(dates)} dates" + (f": {dates[0]} → {dates[-1]}" if dates else ""))
        return 0

    started = time.perf_counter()

    def progress(update: dict) -> None:
        if "dates_done" in update:
            print(
                f"  ✓ {update['chunk_from']} → {update['chunk_to']}  "
                f"{update['dates_done']}/{update['dates_total']} dates, {update['alerts']} alerts, "
                f"{time.perf_counter() - started:.0f}s",
                flush=True,
            )

    result = backfill_scanner_history(
        store=store,
        date_from=args.from_date,
        date_to=args.to_date,
        workers=args.workers,
        on_progress=progress,
    )
    print(f"History: {result}", flush=True)

    if args.outcomes:
        print("Evaluating outcomes…", flush=True)
        outcome = evaluate_and_store_outcomes(
            store=store,
            on_progress=lambda p: print(f"  outcomes {p['index']}/{p['total']}", flush=True)
            if p["index"] % 20_000 == 1
            else None,
        )
        print(
            f"Outcomes written {outcome['outcomes_written']} / {outcome['signals_considered']} "
            f"(no entry close: {outcome['skipped_no_entry']})",
            flush=True,
        )
    print(f"Done in {time.perf_counter() - started:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
