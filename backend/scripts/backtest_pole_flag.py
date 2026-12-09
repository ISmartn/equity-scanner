"""Walk-forward backtest of the ``pole_flag`` scanner pattern over stored daily candles.

Replays the detector bar by bar per ticker with the live scanner's liquidity, hard
extension and quality gates (F&O overlay is skipped: no historical snapshots), then
scores each signal three ways:

- 5d / 10d / 20d close-to-close return from the signal close
- ATR first hit: +2×ATR before −1×ATR within 20 sessions (same as scanner odds)
- Flag first hit: measured-move target before flag-low stop within 20 sessions

A baseline of every 5th liquid ticker-day gives the unconditional market rates.

Usage: .venv/bin/python scripts/backtest_pole_flag.py [--from 2022-07-01] [--workers 12]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import median
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.store import get_store  # noqa: E402
from app.services.scanner.analysis import (  # noqa: E402
    ATR_PERIOD,
    FIRST_HIT_HORIZON,
    compute_first_hit,
    compute_forward_performance,
)
from app.services.scanner.engine import HISTORY_BARS, MIN_BARS  # noqa: E402
from app.services.scanner.filters import evaluate_liquidity  # noqa: E402
from app.services.scanner.patterns import score_pole_flag  # noqa: E402
from app.services.scanner.quality import compute_quality_metrics, passes_quality_gates  # noqa: E402
from app.services.scanner.scoring import passes_hard_extension_gate  # noqa: E402
from app.services.scanner.timing import compute_pre_20d_return_pct  # noqa: E402

BASELINE_EVERY = 5
EPISODE_GAP_BARS = 10
OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "pole_flag_backtest"


def _flag_first_hit(future: list[dict[str, Any]], stop: float, target: float) -> str:
    for bar in future[:FIRST_HIT_HORIZON]:
        hit_stop = float(bar["low"]) <= stop
        hit_target = float(bar["high"]) >= target
        if hit_stop and hit_target:
            return "up" if float(bar["open"]) >= target else "down"
        if hit_stop:
            return "down"
        if hit_target:
            return "up"
    return "none"


def _outcomes(candles: list[dict[str, Any]], i: int) -> dict[str, Any]:
    entry_date = str(candles[i]["date"])
    entry_close = float(candles[i]["close"])
    perf = compute_forward_performance(
        candles[i : i + FIRST_HIT_HORIZON + 1], entry_date=entry_date, entry_close=entry_close
    )
    hit = compute_first_hit(
        candles[max(0, i - ATR_PERIOD - 1) : i + FIRST_HIT_HORIZON + 1],
        entry_date=entry_date,
        entry_close=entry_close,
    )
    return {
        "r5": perf["return_5d_pct"],
        "r10": perf["return_10d_pct"],
        "r20": perf["return_20d_pct"],
        "atr_hit": hit["first_hit"],
    }


def _scan_ticker(args: tuple[str, str, str]) -> tuple[list[dict], list[dict]]:
    ticker, date_from, date_to = args
    candles = get_store().get_candles_for_ticker(ticker)
    if len(candles) < MIN_BARS + FIRST_HIT_HORIZON:
        return [], []
    frame = pd.DataFrame(candles)
    dates = [str(c["date"]) for c in candles]
    signals: list[dict] = []
    baseline: list[dict] = []
    last_signal_i = -10_000

    for i in range(MIN_BARS - 1, len(candles) - FIRST_HIT_HORIZON):
        if not (date_from <= dates[i] <= date_to):
            continue
        df = frame.iloc[max(0, i + 1 - HISTORY_BARS) : i + 1].reset_index(drop=True)

        if i % BASELINE_EVERY == 0 and evaluate_liquidity(df)["pass"]:
            baseline.append({"date": dates[i], **_outcomes(candles, i)})

        hit = score_pole_flag(df)
        if hit is None or not evaluate_liquidity(df)["pass"]:
            continue
        pre_20d = compute_pre_20d_return_pct(df)
        if not passes_hard_extension_gate(
            pattern_type=hit.pattern_type, pre_20d_return_pct=pre_20d, details=hit.details
        ):
            continue
        keep, _ = passes_quality_gates(
            pattern_type=hit.pattern_type,
            triggered_today=hit.triggered_today,
            metrics=compute_quality_metrics(df),
            details=hit.details,
        )
        if not keep:
            continue

        d = hit.details
        signals.append(
            {
                "ticker": ticker,
                "date": dates[i],
                "status": "trigger" if hit.triggered_today else "setup",
                "score": hit.score,
                "new_episode": i - last_signal_i > EPISODE_GAP_BARS,
                "pole_pct": d["pole_pct"],
                "retrace_pct": d["flag_retrace_pct"],
                "volume_contracting": d["volume_contracting"],
                "flag_hit": _flag_first_hit(candles[i + 1 :], d["stop_price"], d["target_price"]),
                **_outcomes(candles, i),
            }
        )
        last_signal_i = i
    return signals, baseline


def _stats(rows: list[dict]) -> dict[str, Any]:
    out: dict[str, Any] = {"n": len(rows)}
    for key in ("r5", "r10", "r20"):
        vals = [r[key] for r in rows if r.get(key) is not None]
        if vals:
            out[f"win_{key}"] = round(sum(v > 0 for v in vals) / len(vals) * 100, 1)
            out[f"avg_{key}"] = round(sum(vals) / len(vals), 2)
            out[f"med_{key}"] = round(median(vals), 2)
    for key in ("atr_hit", "flag_hit"):
        vals = [r[key] for r in rows if r.get(key) is not None]
        if vals:
            out[f"{key}_up"] = round(sum(v == "up" for v in vals) / len(vals) * 100, 1)
            out[f"{key}_down"] = round(sum(v == "down" for v in vals) / len(vals) * 100, 1)
    return out


def _band(score: float) -> str:
    return "100" if score >= 100 else "90-99" if score >= 90 else "80-89"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--from", dest="date_from", default="2022-07-01")
    parser.add_argument("--to", dest="date_to", default="9999-12-31")
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()

    tickers = [m["ticker"] for m in get_store().list_scan_eligible_tickers(min_bars=MIN_BARS)]
    jobs = [(t, args.date_from, args.date_to) for t in tickers]
    signals: list[dict] = []
    baseline: list[dict] = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for n, (sig, base) in enumerate(pool.map(_scan_ticker, jobs, chunksize=8), 1):
            signals.extend(sig)
            baseline.extend(base)
            if n % 200 == 0:
                print(f"  {n}/{len(jobs)} tickers, {len(signals)} signals", file=sys.stderr)

    groups: dict[str, list[dict]] = defaultdict(list)
    for s in signals:
        groups["all"].append(s)
        groups[f"status={s['status']}"].append(s)
        groups[f"score={_band(s['score'])}"].append(s)
        groups[f"year={s['date'][:4]}"].append(s)
        if s["new_episode"]:
            groups["first_signal_per_flag"].append(s)
            groups[f"first_signal_per_flag,status={s['status']}"].append(s)
        groups[f"volume_contracting={s['volume_contracting']}"].append(s)
        groups["retrace<=38%" if s["retrace_pct"] <= 38.2 else "retrace>38%"].append(s)

    report = {
        "range": [args.date_from, args.date_to],
        "tickers": len(tickers),
        "baseline_liquid_ticker_days": _stats(baseline),
        "baseline_by_year": {
            year: _stats([b for b in baseline if b["date"].startswith(year)])
            for year in sorted({b["date"][:4] for b in baseline})
        },
        "groups": {k: _stats(v) for k, v in sorted(groups.items())},
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "report.json").write_text(json.dumps(report, indent=2))
    pd.DataFrame(signals).to_csv(OUT_DIR / "signals.csv", index=False)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
