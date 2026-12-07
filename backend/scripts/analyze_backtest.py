"""Order Flow backtest, Phase 2: why triggers win or lose.

Reads backend/data/order_flow_backtest/backtest_trades.csv (written by
backtest_order_flow.py) and writes backtest_report.md beside it: the core
metrics, winners against losers by time of day, entry feature, regime and
excursion, and the recurring failure modes ranked by the rupees they cost.

Every feature bucketed here was known at the trigger (see the backtest's
docstring). Bucket edges are quantiles of the whole sample: fine for a
diagnosis, not for a rule. Phase 3 re-derives any threshold it uses from the
in-sample window only.

Run: backend/.venv/bin/python backend/scripts/analyze_backtest.py
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT_DIR = Path(__file__).resolve().parents[2] / "backend/data/order_flow_backtest"

SESSION_BUCKETS = [
    (9 * 60 + 15, 9 * 60 + 45, "09:15–09:45 opening"),
    (9 * 60 + 45, 11 * 60, "09:45–11:00 morning"),
    (11 * 60, 13 * 60 + 30, "11:00–13:30 midday"),
    (13 * 60 + 30, 14 * 60 + 30, "13:30–14:30 afternoon"),
    (14 * 60 + 30, 15 * 60 + 30, "14:30–15:30 closing"),
]

NUMERIC_FEATURES = {
    "change_abs_pct": "Day move of the future, % (size)",
    "oi_change_pct": "Day open-interest change, %",
    "hour_change_dir_pct": "Last-hour move, trade's way, %",
    "quarter_change_dir_pct": "Last-15-min move, trade's way, %",
    "quarter_oi_change_pct": "Last-15-min open-interest change, %",
    "oi15_pct": "Open interest over the last 15 bars, %",
    "ret15_dir_pct": "Last 15 bars' move, trade's way, %",
    "strength": "Board strength (0–1)",
    "rank_share": "Rank on its side ÷ side size (low = leader)",
    "checks_share": "Share of checks held",
    "zone_oi_added": "Open interest added in the zone, units",
    "zone_width_pct": "Zone width, % of price",
    "entry_past_zone_pct": "Price past the zone when read, % (chasing > 0)",
    "from_extreme_pct": "Distance from the day's extreme the trade's way, %",
    "stop_dist_pct": "Distance to stop, %",
    "stop_dist_atr": "Distance to stop, in ATR(14) of 1-min closes",
    "reward_risk": "Target distance ÷ stop distance",
    "rv30_pct": "Realised vol, 30 × 1-min returns, %",
    "atr14_pct": "ATR(14) of 1-min closes, % of price",
    "er30": "Efficiency ratio, last 30 bars (1 = straight line)",
    "ret_open_dir_pct": "Move since the session's first bar, trade's way, %",
    "breadth_bias_dir": "Board breadth, trade's way ((bulls − bears) ÷ measured)",
    "market_median_dir_pct": "Median futures move, trade's way, %",
    "sector_change_dir_pct": "Sector median move, trade's way, %",
    "lag_min": "Minutes from the zone's end to the read",
    "pcr": "Put-call open-interest ratio",
}

CATEGORICAL = {
    "direction": "Side",
    "build_up": "Build-up at the trigger",
    "checks_held": "Checks held (count)",
    "featured": "A featured card on the board",
    "has_target": "Has an option-level target",
    "sector_lean_agrees": "Sector leans the trade's way (1) / against (0)",
    "check_fresh": "Check: positions opened with the move",
    "check_spot": "Check: spot moved the same way",
    "check_hour": "Check: last hour agrees",
    "check_options": "Check: option writers agree",
    "check_sector": "Check: sector agrees",
    "exit_reason": "How it ended",
}


# ── Metrics ────────────────────────────────────────────────────────────────


def max_drawdown(pnl: pd.Series) -> float:
    equity = pnl.cumsum()
    return float((equity - equity.cummax()).min()) if len(equity) else 0.0


def metrics(trades: pd.DataFrame) -> dict:
    """Core numbers of a set of trades, the equity curve in exit order."""
    if trades.empty:
        return {"trades": 0, "win_rate": np.nan, "profit_factor": np.nan, "expectancy": np.nan, "expectancy_r": np.nan, "net": 0.0, "max_dd": 0.0, "max_dd_r": 0.0}
    t = trades.sort_values("exit_at")
    pnl = t["net_pnl"]
    wins, losses = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum()
    equity = pnl.cumsum().to_numpy()
    x = np.arange(len(equity))
    r2 = float(np.corrcoef(x, equity)[0, 1] ** 2) if len(equity) > 2 and equity.std() > 0 else np.nan
    sign = np.sign(pnl.to_numpy())
    streak = longest = 0
    for s in sign:
        streak = streak + 1 if s < 0 else 0
        longest = max(longest, streak)
    by_day = t.groupby("session")["net_pnl"].sum()
    return {
        "trades": int(len(t)),
        "win_rate": float((pnl > 0).mean() * 100),
        "profit_factor": float(wins / losses) if losses > 0 else np.inf,
        "expectancy": float(pnl.mean()),
        "expectancy_r": float(t["r_multiple"].mean()),
        "median_r": float(t["r_multiple"].median()),
        "net": float(pnl.sum()),
        "gross": float(t["gross_pnl"].sum()),
        "charges": float(t["charges"].sum()),
        "max_dd": max_drawdown(pnl),
        "max_dd_r": max_drawdown(t["r_multiple"]),
        "equity_r2": r2,
        "longest_losing_run": int(longest),
        "sessions_positive": f"{int((by_day > 0).sum())}/{len(by_day)}",
        "avg_hold_min": float(t["hold_min"].mean()),
    }


def group_table(trades: pd.DataFrame, key: pd.Series | str, label: str, order: list | None = None, min_n: int = 15) -> str:
    keys = trades[key] if isinstance(key, str) else key
    rows = []
    groups = trades.groupby(keys, dropna=False, observed=True)
    names = order if order is not None else sorted(groups.groups.keys(), key=lambda k: (str(type(k)), str(k)))
    for name in names:
        if name not in groups.groups:
            continue
        g = groups.get_group(name)
        if len(g) < min_n:
            continue
        m = metrics(g)
        sess = g.groupby("session")["r_multiple"].mean()
        rows.append(
            f"| {name} | {m['trades']} | {m['win_rate']:.0f} | {fmt_pf(m['profit_factor'])} | {m['expectancy_r']:+.3f} | {m['expectancy']:+,.0f} | {m['net']:+,.0f} "
            f"| {g['mfe_r'].mean():.2f} | {g['mae_r'].mean():.2f} | {int((sess > 0).sum())}/{len(sess)} |"
        )
    head = f"| {label} | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |\n|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"
    return head + "\n" + "\n".join(rows) if rows else "_Too few trades in every group._"


def fmt_pf(pf: float) -> str:
    return "∞" if pf == np.inf else f"{pf:.2f}"


def time_bucket(minute: pd.Series) -> pd.Series:
    out = pd.Series(index=minute.index, dtype=object)
    for lo, hi, name in SESSION_BUCKETS:
        out[(minute >= lo) & (minute < hi)] = name
    return out


def feature_edges(trades: pd.DataFrame, q: int = 5) -> pd.DataFrame:
    """Per numeric feature: rank correlation with R overall and per session, and the quintile spread."""
    rows = []
    for col, label in NUMERIC_FEATURES.items():
        if col not in trades:
            continue
        x = trades[[col, "r_multiple", "session"]].dropna()
        if len(x) < 100 or x[col].nunique() < q:
            continue
        rho = x[col].rank().corr(x["r_multiple"].rank())
        per = x.groupby("session").apply(lambda g: g[col].rank().corr(g["r_multiple"].rank()) if len(g) > 30 else np.nan, include_groups=False).dropna()
        buckets = pd.qcut(x[col], q, labels=False, duplicates="drop")
        means = x.groupby(buckets)["r_multiple"].mean()
        rows.append({
            "feature": col, "label": label, "n": len(x), "rho": rho,
            "same_sign_sessions": f"{int((np.sign(per) == np.sign(rho)).sum())}/{len(per)}",
            "q_low_r": means.iloc[0], "q_high_r": means.iloc[-1], "spread_r": means.iloc[-1] - means.iloc[0],
            "consistent": bool(len(per) >= 3 and (np.sign(per) == np.sign(rho)).all() and abs(rho) >= 0.05),
        })
    return pd.DataFrame(rows).sort_values("rho", key=lambda s: -s.abs())


def quantile_table(trades: pd.DataFrame, col: str, q: int = 5) -> str:
    x = trades.dropna(subset=[col])
    cats = pd.qcut(x[col], q, duplicates="drop")
    labels = cats.cat.categories
    names = {c: f"Q{i + 1} [{c.left:.3g}, {c.right:.3g}]" for i, c in enumerate(labels)}
    return group_table(x, cats.map(names), NUMERIC_FEATURES.get(col, col), order=[names[c] for c in labels])


# ── Failure modes ──────────────────────────────────────────────────────────


def failure_modes(t: pd.DataFrame) -> list[dict]:
    """Recurring patterns among the trades, each with its count, loss rate and net drag. They overlap."""
    churn = t["exit_reason"].eq("board_close:replaced") & (t["hold_min"] <= 3)
    bad_entry = (t["mae5_r"] <= -0.5) & (t["mfe_r"] < 0.25)
    gave_back = (t["mfe_r"] >= 1.0) & (t["r_multiple"] <= 0)
    against_tape = t["breadth_bias_dir"] < -0.2
    chased = t["entry_past_zone_pct"] > t["entry_past_zone_pct"].quantile(0.8)
    turned = t["exit_reason"].eq("board_close:side")
    stopped = t["exit_reason"].isin(["board_close:stop", "continued_stop"])
    late = t["minute_of_day"] >= 14 * 60 + 30
    modes = [
        ("Churn: a newer zone replaces the trigger within 3 minutes and the board closes it; the new zone reopens the same side", churn,
         "The board treats every larger open-interest stretch as a new trigger and closes the old one, so one move is traded as many 1–3 minute round trips: the spread, slippage and charges are paid each time for no change of view."),
        ("Bad entry: −0.5 R or worse within 5 bars and never +0.25 R", bad_entry,
         "The trade was wrong from the fill: a false or exhausted signal."),
        ("Chasing: read in the top fifth of distance past the zone", chased,
         "The price had already run past the zone's band when the trigger was read, so the stop at the far edge is wide and the move is late."),
        ("Against the tape: board breadth leans 20 %+ the other way", against_tape,
         "A stock trigger against the whole market's lean."),
        ("Side turned: the move fell back inside the 0.5 % floor and the board closed it", turned,
         "A trigger raised when the day move barely cleared the floor; a small pull-back flips it to rangebound."),
        ("Good entry, bad exit: reached +1 R and closed at or below 0", gave_back,
         "The idea worked but the exit gave it back: no trailing or profit-taking rule."),
        ("Stopped at the zone's far edge", stopped, "Price closed through the stop."),
        ("Late session: read at or after 14:30", late, "Little time left, and the closing hour's flows."),
    ]
    out = []
    for name, mask, why in modes:
        g = t[mask]
        if g.empty:
            continue
        losers = g[g["net_pnl"] < 0]
        out.append({
            "mode": name, "why": why, "trades": len(g), "share": len(g) / len(t) * 100,
            "loss_rate": (g["net_pnl"] < 0).mean() * 100, "net": g["net_pnl"].sum(), "loser_drag": losers["net_pnl"].sum(),
            "charges": g["charges"].sum(), "exp_r": g["r_multiple"].mean(), "rest_exp_r": t[~mask]["r_multiple"].mean(),
        })
    return sorted(out, key=lambda m: m["net"])


# ── Report ─────────────────────────────────────────────────────────────────


def core_table(label_metrics: list[tuple[str, dict]]) -> str:
    lines = ["| Set | Trades | Win % | PF | Exp. ₹ | Exp. R | Median R | Net ₹ | Gross ₹ | Charges ₹ | Max DD ₹ | Max DD R | Equity R² | Longest losing run | Sessions > 0 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for label, m in label_metrics:
        if not m["trades"]:
            continue
        lines.append(
            f"| {label} | {m['trades']} | {m['win_rate']:.1f} | {fmt_pf(m['profit_factor'])} | {m['expectancy']:+,.0f} | {m['expectancy_r']:+.3f} | {m['median_r']:+.3f} | {m['net']:+,.0f} | {m['gross']:+,.0f} | {m['charges']:,.0f} "
            f"| {m['max_dd']:,.0f} | {m['max_dd_r']:.1f} | {m['equity_r2']:.2f} | {m['longest_losing_run']} | {m['sessions_positive']} |")
    return "\n".join(lines)


def build_report(t: pd.DataFrame, side_bps: float) -> str:
    t = t.copy()
    t["time_bucket"] = time_bucket(t["minute_of_day"])
    w = t["net_pnl"] > 0
    lines: list[str] = ["# Order Flow backtest: success and failure attribution", ""]
    sessions = sorted(t["session"].unique())
    lines += [
        f"Sessions: {', '.join(sessions)} ({len(t)} trades, one lot each). Triggers from the board's own code at the live settings (floor 0.5 %, zone 15 min, stale 60 min), replayed point in time; "
        "fills on the close of the bar after the read, 1 bp slippage and 1 bp half-spread a side, NSE futures charges. R is net P&L over the distance from the fill to the board's stop (floored at 10 bp).",
        "",
        "**Read with care.** Four sessions, one of them still in progress, all in one week: every pattern below is a hypothesis for Phase 3 to test out of sample, not a finding. "
        "Option levels on the first three sessions come from the board's logged readings, not from market files, so the option-writers check is unmeasured there. "
        "The stored bars have no volume, trades or quotes, so order-book delta, bid-ask imbalance, absorption, volume spikes and VWAP cannot be measured; ATR and volatility are from 1-minute closes.",
        "",
        "## 1. Core performance",
        "",
        core_table([("All", metrics(t))] + [(s, metrics(t[t.session == s])) for s in sessions] + [("Buys", metrics(t[t.direction == "buy"])), ("Sells", metrics(t[t.direction == "sell"]))]),
        "",
        f"Costs: the average round trip pays {((t.gross_pnl - t.net_pnl) / (t.entry_price * t.lot) * 100).mean():.3f} % in charges, plus {2 * side_bps:.0f} bp of spread and slippage (already inside gross). "
        f"Before charges the average trade made {(t.gross_pnl / (t.entry_price * t.lot) * 100).mean():+.3f} %; before spread and slippage too, {(t.gross_pnl / (t.entry_price * t.lot) * 100).mean() + 2 * side_bps / 100:+.3f} %.",
        "",
        "## 2. Winners against losers",
        "",
        "### Excursions",
        "",
        "| | Trades | Avg R | Avg MFE R | Avg MAE R | Median hold min | MFE in first 5 bars R | MAE in first 5 bars R |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, g in (("Winners", t[w]), ("Losers", t[~w])):
        lines.append(f"| {name} | {len(g)} | {g.r_multiple.mean():+.2f} | {g.mfe_r.mean():.2f} | {g.mae_r.mean():.2f} | {g.hold_min.median():.0f} | {g.mfe5_r.mean():.2f} | {g.mae5_r.mean():.2f} |")

    lines += ["", "### Time of day (minute the trigger was read, IST)", "", group_table(t, "time_bucket", "Bucket", order=[b[2] for b in SESSION_BUCKETS]), ""]
    lines += ["### How it ended", "", group_table(t, "exit_reason", "Exit"), ""]
    hold = pd.cut(t["hold_min"], [-1, 1, 3, 10, 30, 60, 1000], labels=["≤1", "2–3", "4–10", "11–30", "31–60", ">60"])
    lines += ["### Holding time (minutes)", "", group_table(t, hold, "Hold", order=list(hold.cat.categories)), ""]

    lines += ["### Entry features: which carry edge", "",
              "Rank correlation (Spearman) of each feature with R, across all trades and within each session. "
              "A feature is marked **consistent** when its correlation has the same sign in every session and is at least 0.05 overall; the rest are indistinguishable from noise on this sample. Q1 and Q5 are the lowest and highest fifth.",
              "", "| Feature | n | ρ with R | Same sign, sessions | Q1 exp. R | Q5 exp. R | Q5 − Q1 | Consistent |", "|---|---:|---:|---:|---:|---:|---:|:---:|"]
    edges = feature_edges(t)
    for _, r in edges.iterrows():
        lines.append(f"| {r.label} (`{r.feature}`) | {r.n} | {r.rho:+.3f} | {r.same_sign_sessions} | {r.q_low_r:+.3f} | {r.q_high_r:+.3f} | {r.spread_r:+.3f} | {'**yes**' if r.consistent else ''} |")
    lines.append("")
    for col in edges[edges.consistent]["feature"].tolist()[:8]:
        lines += [f"#### {NUMERIC_FEATURES[col]}", "", quantile_table(t, col), ""]
    lines += ["### Categorical features", ""]
    for col, label in CATEGORICAL.items():
        if col in t and col != "exit_reason":
            lines += [f"#### {label}", "", group_table(t, col, label), ""]

    lines += ["### Market regime", "",
              "Trend is the board's breadth at the trigger, signed the trade's way: with the tape (≥ +0.2), against (≤ −0.2), or mixed. "
              "The stock's own trend is the 30-bar efficiency ratio (≥ 0.35 trending). Volatility is the 30-bar realised vol, high when above the median of all trades.", ""]
    tape = pd.cut(t["breadth_bias_dir"], [-2, -0.2, 0.2, 2], labels=["against the tape", "mixed", "with the tape"])
    lines += [group_table(t, tape, "Market trend", order=list(tape.cat.categories)), ""]
    stock_trend = np.where(t["er30"] >= 0.35, "stock trending", "stock ranging")
    vol = np.where(t["rv30_pct"] > t["rv30_pct"].median(), "high vol", "low vol")
    lines += [group_table(t, pd.Series(stock_trend, index=t.index) + " · " + pd.Series(vol, index=t.index), "Stock trend · volatility"), ""]

    lines += ["### Entry against exit (MFE / MAE)", ""]
    diag = pd.Series("other", index=t.index)
    diag[(t.mfe_r >= 1.0) & (t.r_multiple <= 0)] = "good entry, bad exit (MFE ≥ 1 R, closed ≤ 0)"
    diag[(t.mae5_r <= -0.5) & (t.mfe_r < 0.25)] = "bad entry (−0.5 R within 5 bars, MFE < 0.25 R)"
    diag[(t.r_multiple > 0)] = "winner"
    diag[(t.r_multiple <= 0) & (t.mfe_r.abs() < 0.25) & (t.mae_r > -0.5)] = "flat loser (never moved: costs)"
    lines += [group_table(t, diag, "Diagnosis", min_n=1), ""]

    lines += ["## 3. Top failure modes", "", "Ranked by the net rupees the trades in each pattern lost. Patterns overlap, so the rows do not add up to the total.", ""]
    lines += ["| # | Pattern | Trades | % of all | Loss rate % | Net ₹ | Losers' drag ₹ | Charges ₹ | Exp. R | Exp. R of the rest |", "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    modes = failure_modes(t)
    for i, m in enumerate(modes, 1):
        lines.append(f"| {i} | {m['mode']} | {m['trades']} | {m['share']:.0f} | {m['loss_rate']:.0f} | {m['net']:+,.0f} | {m['loser_drag']:+,.0f} | {m['charges']:,.0f} | {m['exp_r']:+.3f} | {m['rest_exp_r']:+.3f} |")
    lines.append("")
    for i, m in enumerate(modes[:5], 1):
        lines.append(f"{i}. **{m['mode'].split(':')[0]}.** {m['why']}")
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--trades", type=Path, default=OUT_DIR / "backtest_trades.csv")
    p.add_argument("--out", type=Path, default=OUT_DIR / "backtest_report.md")
    args = p.parse_args()
    t = pd.read_csv(args.trades, parse_dates=["entry_at", "exit_at", "signal_at", "triggered_at"])
    cfg = json.loads(args.trades.with_suffix(".config.json").read_text())
    side_bps = cfg["costs"]["slippage_bps"] + cfg["costs"]["half_spread_bps"]
    args.out.write_text(build_report(t, side_bps))
    m = metrics(t)
    print(f"{m['trades']} trades · win {m['win_rate']:.1f}% · PF {fmt_pf(m['profit_factor'])} · exp {m['expectancy_r']:+.3f} R · net ₹{m['net']:,.0f} · max DD ₹{m['max_dd']:,.0f} -> {args.out}")


if __name__ == "__main__":
    main()
