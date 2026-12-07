"""Order Flow backtest, Phase 3: candidate upgrades, tested out of sample.

Each candidate answers one failure mode of backtest_report.md, and each is a
simple rule with an economic reason. Rules with no free parameter are fixed
in advance. The one with a parameter (E2) picks it on the training window
only. Nothing here changes the board's code: the rules are applied to the
board's own trigger stream (triggers.jsonl) in the backtest's simulator.

  E1  Roll a replaced zone. When a newer zone on the same side replaces a
      trigger, the board closes it and raises a new one: one move traded as
      several 1–3 minute round trips. E1 holds the position through the
      replacement and exits on the board's first decision that is not a
      replacement.                                         (failure: churn)
  E2  Stop outside the noise. Skip a trigger whose stop (the zone's far edge)
      is closer than k × ATR(14) of 1-minute closes; k is chosen on the
      training window from {0.5, 1, 1.5, 2, 3}.   (failure: stopped / bad entry)
  E3  No new entries at or after 14:30 IST.           (failure: late session)
  E4  Momentum now. Enter only when the last 15 bars moved the trade's way:
      the zone can be any earlier stretch of the day.  (failure: bad entry)
  E5  Breakeven stop. Once a close reaches +1 R, the stop moves to the entry.
                                               (failure: good entry, bad exit)

Validation: a chronological 70/30 split of the baseline's trades by signal
time (in sample / out of sample), and a walk-forward by session (train on
every earlier session, test on the next). An upgrade survives when, out of
sample, it raises both expectancy in R and profit factor over the baseline,
keeps at least 20 % of the trades, and beats the baseline's expectancy in at
least two of the three walk-forward test sessions.

Run: backend/.venv/bin/python backend/scripts/validate_order_flow_enhancements.py
"""
from __future__ import annotations

import copy
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_order_flow as bt  # noqa: E402
from analyze_backtest import fmt_pf, metrics  # noqa: E402

OUT = bt.OUT_DIR / "enhancement_report.md"
E2_GRID = [0.5, 1.0, 1.5, 2.0, 3.0]
LATE_ENTRY = 14 * 60 + 30


@dataclass
class Variant:
    name: str
    roll: bool = False
    min_stop_atr: float | None = None
    """None: off. 'fit' is resolved per training window."""
    fit_stop_atr: bool = False
    no_entry_after: int | None = None
    momentum: bool = False
    breakeven_r: float | None = None
    picked: dict = field(default_factory=dict)


# ── Chains and filters ────────────────────────────────────────────────────


def chains_of(triggers: list[dict], roll: bool) -> list[list[dict]]:
    """Triggers as positions. Without roll each is its own; with roll, a trigger the board closed as replaced
    is joined to the next trigger of the same stock and side raised by the time of that close."""
    if not roll:
        return [[t] for t in triggers]
    by_key: dict[tuple, list[dict]] = {}
    for t in triggers:
        by_key.setdefault((t["session"], t["symbol"], t["kind"]), []).append(t)
    chains = []
    for items in by_key.values():
        items.sort(key=lambda t: t["seenAt"])
        used = set()
        for i, head in enumerate(items):
            if head["id"] in used:
                continue
            chain = [head]
            used.add(head["id"])
            cur, j = head, i + 1
            while cur.get("outcome") == "replaced" and cur.get("decision") == "closed" and cur.get("closedBy") == "call":
                nxt = None
                while j < len(items):
                    cand = items[j]
                    j += 1
                    if cand["id"] in used:
                        continue
                    if cand["seenAt"] <= cur["decidedAt"] + bt.MINUTE:
                        nxt = cand
                    break
                if nxt is None:
                    break
                chain.append(nxt)
                used.add(nxt["id"])
                cur = nxt
            chains.append(chain)
    return chains


def passes(trig: dict, feats: pd.DataFrame, v: Variant) -> bool:
    if trig.get("decision") == "missed":
        return False
    if trig["id"] not in feats.index:
        return False
    f = feats.loc[trig["id"]]
    if v.no_entry_after is not None and f["minute_of_day"] >= v.no_entry_after:
        return False
    if v.momentum and not (f["ret15_dir_pct"] > 0):
        return False
    if v.min_stop_atr is not None and not (f["stop_dist_atr"] >= v.min_stop_atr):
        return False
    return True


def positions(triggers: list[dict], feats: pd.DataFrame, v: Variant) -> list[dict]:
    """One synthetic trigger per position: entered on the chain's first link that passes, closed on the chain's last decision."""
    out = []
    for chain in chains_of(triggers, v.roll):
        for k, link in enumerate(chain):
            if passes(link, feats, v):
                last = chain[-1]
                # A replacement that was itself missed was never in play: the position ends on the link before it.
                if last.get("decision") == "missed" and len(chain) > k + 1:
                    last = chain[-2]
                pos = copy.copy(link)
                for key in ("decision", "decidedAt", "decidedPrice", "closedBy", "outcome", "state", "hold"):
                    pos[key] = last.get(key)
                pos["rolled"] = len(chain) - 1 - k
                out.append(pos)
                break
    return out


def simulate(triggers: list[dict], feats: pd.DataFrame, v: Variant, breadth, bars_cache: dict) -> pd.DataFrame:
    cfg = bt.Config()
    if v.breakeven_r is not None:
        cfg.exits = bt.ExitOverrides(breakeven_at_r=v.breakeven_r)
    rows = []
    for pos in sorted(positions(triggers, feats, v), key=lambda x: (x["seenAt"], x["symbol"])):
        bars = bars_cache.get(pos["session"])
        if bars is None:
            bars = bars_cache[pos["session"]] = bt.SessionBars(pos["session"])
            bars.square_off_ms = bt.ms_at(pos["session"], cfg.execution.square_off)
        row = bt.simulate_trade(pos, bars, cfg, breadth.get(pos["session"]))
        if row:
            row["rolled"] = pos.get("rolled", 0)
            rows.append(row)
    return pd.DataFrame(rows)


# ── Validation ────────────────────────────────────────────────────────────


def fit_stop_atr(train: list[dict], feats: pd.DataFrame, v: Variant, breadth, cache) -> float:
    """The k with the best training expectancy in R among those keeping at least 30 % of the training trades."""
    base_n = len(simulate(train, feats, replace(v, min_stop_atr=None), breadth, cache))
    best, best_k = -np.inf, E2_GRID[0]
    for k in E2_GRID:
        t = simulate(train, feats, replace(v, min_stop_atr=k), breadth, cache)
        if len(t) < 0.3 * base_n or t.empty:
            continue
        m = metrics(t)
        if m["expectancy_r"] > best:
            best, best_k = m["expectancy_r"], k
    return best_k


def resolve(v: Variant, train: list[dict], feats, breadth, cache) -> Variant:
    if not v.fit_stop_atr:
        return v
    k = fit_stop_atr(train, feats, v, breadth, cache)
    return replace(v, min_stop_atr=k, picked={"k": k})


def row(label: str, m: dict) -> str:
    if not m["trades"]:
        return f"| {label} | 0 | — | — | — | — | — | — |"
    return f"| {label} | {m['trades']} | {m['win_rate']:.1f} | {fmt_pf(m['profit_factor'])} | {m['expectancy']:+,.0f} | {m['expectancy_r']:+.3f} | {m['net']:+,.0f} | {m['max_dd']:,.0f} |"


def main() -> None:
    triggers = bt.load_triggers(bt.OUT_DIR / "triggers.jsonl")
    breadth = bt.load_breadth(bt.OUT_DIR / "breadth.json")
    feats = pd.read_csv(bt.OUT_DIR / "backtest_trades.csv").set_index("id")
    cache: dict = {}

    # The 70/30 split: by the signal time of the baseline's trades.
    order = np.sort(np.array([t["seenAt"] for t in triggers if t["id"] in feats.index]))
    cutoff = int(order[int(len(order) * 0.7)])
    is_trig = [t for t in triggers if t["seenAt"] < cutoff]
    oos_trig = [t for t in triggers if t["seenAt"] >= cutoff]
    sessions = sorted({t["session"] for t in triggers})

    singles = [
        Variant("Baseline (the board as it runs)"),
        Variant("E1 roll a replaced zone", roll=True),
        Variant("E2 stop ≥ k × ATR (k fit in sample)", fit_stop_atr=True),
        Variant("E3 no entries from 14:30", no_entry_after=LATE_ENTRY),
        Variant("E4 last 15 bars the trade's way", momentum=True),
        Variant("E5 breakeven stop at +1 R", breakeven_r=1.0),
    ]
    flags = {"E1": dict(roll=True), "E2": dict(fit_stop_atr=True), "E3": dict(no_entry_after=LATE_ENTRY), "E4": dict(momentum=True), "E5": dict(breakeven_r=1.0)}

    results = []
    oos_frames: dict[str, pd.DataFrame] = {}
    for v in singles:
        rv = resolve(v, is_trig, feats, breadth, cache)
        ins = metrics(simulate(is_trig, feats, rv, breadth, cache))
        oos_t = simulate(oos_trig, feats, rv, breadth, cache)
        oos = metrics(oos_t)
        oos_frames[v.name] = oos_t
        wf = []
        for i in range(1, len(sessions)):
            train = [t for t in triggers if t["session"] in sessions[:i]]
            test = [t for t in triggers if t["session"] == sessions[i]]
            fv = resolve(v, train, feats, breadth, cache)
            wf.append((sessions[i], metrics(simulate(test, feats, fv, breadth, cache)), fv.picked))
        results.append((rv, ins, oos, wf))
        print(f"{v.name}: IS {ins['expectancy_r']:+.3f}R n={ins['trades']} | OOS {oos['expectancy_r']:+.3f}R n={oos['trades']} {rv.picked or ''}")

    base_is, base_oos, base_wf = results[0][1], results[0][2], results[0][3]

    def survives(ins, oos, wf) -> tuple[bool, str]:
        better_oos = oos["trades"] >= 0.2 * base_oos["trades"] and oos["expectancy_r"] > base_oos["expectancy_r"] and oos["profit_factor"] > base_oos["profit_factor"]
        wins = sum(1 for (s, m, _), (_, b, _) in zip(wf, base_wf) if m["trades"] and m["expectancy_r"] > b["expectancy_r"])
        return better_oos and wins >= 2, f"{wins}/{len(wf)}"

    survivors = []
    verdicts = {}
    for v, ins, oos, wf in results[1:]:
        ok, wf_score = survives(ins, oos, wf)
        verdicts[v.name] = (ok, wf_score)
        if ok:
            survivors.append(v.name.split()[0])

    combos = []
    if survivors:
        combos.append(("Survivors combined: " + " + ".join(survivors), {k: val for s in survivors for k, val in flags[s].items()}))
    combos.append(("All five combined", {k: val for f in flags.values() for k, val in f.items()}))
    combo_results = []
    for name, kw in combos:
        v = Variant(name, **kw)
        rv = resolve(v, is_trig, feats, breadth, cache)
        ins = metrics(simulate(is_trig, feats, rv, breadth, cache))
        oos_t = simulate(oos_trig, feats, rv, breadth, cache)
        oos = metrics(oos_t)
        oos_frames[name] = oos_t
        wf = []
        for i in range(1, len(sessions)):
            train = [t for t in triggers if t["session"] in sessions[:i]]
            test = [t for t in triggers if t["session"] == sessions[i]]
            fv = resolve(v, train, feats, breadth, cache)
            wf.append((sessions[i], metrics(simulate(test, feats, fv, breadth, cache)), fv.picked))
        combo_results.append((rv, ins, oos, wf))
        verdicts[name] = survives(ins, oos, wf)
        print(f"{name}: IS {ins['expectancy_r']:+.3f}R n={ins['trades']} | OOS {oos['expectancy_r']:+.3f}R n={oos['trades']} {rv.picked or ''}")

    lines = ["# Order Flow: candidate upgrades, in and out of sample", ""]
    lines += [f"In sample: signals before {bt.ist(cutoff):%d %b %H:%M} IST (70 % of the baseline's trades). Out of sample: the rest ({bt.ist(cutoff):%d %b %H:%M} to the end of {sessions[-1]}, a session still in progress when exported). "
              "Same fills and costs as the backtest. Walk-forward: train on every earlier session, test on the next.", ""]
    head = "| Variant | Trades | Win % | PF | Exp. ₹ | Exp. R | Net ₹ | Max DD ₹ |\n|---|---:|---:|---:|---:|---:|---:|---:|"
    for title, idx in (("In sample", 1), ("Out of sample", 2)):
        lines += [f"## {title}", "", head]
        for v, *ms in results + combo_results:
            lines.append(row(v.name + (f" (k = {v.picked['k']})" if v.picked else ""), ms[idx - 1]))
        lines.append("")
    lines += ["## Walk-forward: expectancy in R per test session (trades)", "",
              "| Variant | " + " | ".join(s for s in sessions[1:]) + " | Beats baseline | Survives |", "|---|" + "---:|" * (len(sessions) - 1) + "---:|:---:|"]
    for v, ins, oos, wf in results + combo_results:
        cells = " | ".join(f"{m['expectancy_r']:+.3f} ({m['trades']})" + (f" k={p['k']}" if p else "") if m["trades"] else "—" for _, m, p in wf)
        ok, score = verdicts.get(v.name, (None, "—"))
        lines.append(f"| {v.name} | {cells} | {score if v.name != results[0][0].name else '—'} | {'' if ok is None else ('**yes**' if ok else 'no')} |")
    lines.append("")
    side_pct = 2 * bt.Costs().side_bps / 100
    lines += ["## Out of sample, per trade in % of the price: is there edge before costs?", "",
              "R divides by the stop distance, so a filter that drops tight stops improves R by construction. These columns do not: "
              "the average trade's net % after everything, after spread and slippage only, and before any friction.", "",
              "| Variant | Trades | Net % | After spread and slippage % | Before costs % | Median hold min |", "|---|---:|---:|---:|---:|---:|"]
    for name, t in oos_frames.items():
        if t.empty:
            continue
        gross = t.gross_pnl / (t.entry_price * t.lot) * 100
        lines.append(f"| {name} | {len(t)} | {t.net_pnl_pct.mean():+.4f} | {gross.mean():+.4f} | {gross.mean() + side_pct:+.4f} | {t.hold_min.median():.0f} |")
    lines.append("")
    print("\n".join(lines))
    OUT.write_text("\n".join(lines) + "\n")
    print(f"\n-> {OUT}")


if __name__ == "__main__":
    main()
