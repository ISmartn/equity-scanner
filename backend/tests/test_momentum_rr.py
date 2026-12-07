"""Asymmetric momentum board: setups that must pass, chases and covering spikes that must not."""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any

import pytest

from app.db.store import TimelineStore
from app.services.live_scan.clocks import IST
from app.services.live_scan.context import SymbolContext
from app.services.live_scan.hub import LiveScanHub
from app.services.live_scan.momentum_config import (
    DEFAULT_PATH,
    MomentumConfig,
    config_from_dict,
    load_config,
)
from app.services.live_scan.momentum_rr import _entry_risk_quality, _Eval, atr_5m, evaluate, rank_momentum_rr
from app.services.live_scan.state import LiveBook, MinuteBar
from app.services.live_scan.writer import LiveScanWriter

CASH = "NSE_EQ|INE002A01018"
FUT = "NSE_FO|61697"
PROGRESS = 0.18
NIFTY = 0.2


def _epoch(hour: int, minute: int, second: int = 0) -> float:
    return datetime(2026, 11, 5, hour, minute, second, tzinfo=IST).timestamp()


def _session_bars(*, rise: int = 45, pull: int = 20, start: float = 1000.5, top: float = 1021.5,
                  low_close: float = 1011.7, vwap_from: float = 1003.0, vwap_to: float = 1011.0,
                  rise_delta: float = 0.3, pull_delta: float = 0.2, oi_from: float = 0.0, oi_to: float = 0.0) -> list[MinuteBar]:
    """A morning trend to ``top``, a quiet pullback towards VWAP, and a bounce on the last bar."""
    n = rise + pull
    closes = [start + (top - start) * i / (rise - 1) for i in range(rise)]
    closes += [top - (top - low_close) * (i + 1) / (pull - 1) for i in range(pull - 1)]
    bars: list[MinuteBar] = []
    prev = start - 0.5
    for i, close in enumerate(closes):
        pulling = i >= rise
        volume = 9_000 if pulling else 12_000
        share = pull_delta if pulling else rise_delta
        if pulling and i % 4 == 0:
            share = -0.05
        bars.append(MinuteBar(
            index=i, open=prev, high=max(prev, close) + 0.2, low=min(prev, close) - 0.2, close=close,
            volume=volume, vwap=vwap_from + (vwap_to - vwap_from) * i / (n - 1), delta=int(volume * share),
            oi=oi_from + (oi_to - oi_from) * i / (n - 1) if oi_to else 0.0,
        ))
        prev = close
    bars.append(MinuteBar(index=n - 1, open=1011.6, high=1012.7, low=1011.2, close=1012.5, volume=15_000,
                          vwap=vwap_to, delta=6_000, oi=oi_to))
    return bars


def _quote(**overrides: Any) -> dict[str, Any]:
    """A fresh long build-up bouncing off VWAP with the day's high 2R+ away."""
    bars = _session_bars()
    fut_bars = [bar._replace(close=bar.close + 2.5, oi=1_000_000 + 60_000 * i / len(bars)) for i, bar in enumerate(bars)]
    quote: dict[str, Any] = {
        "symbol": "ACME", "company_name": "Acme Power", "sector": "Power", "kind": "equity", "segment": "fno",
        "ltp": 1012.5, "prev_close": 1000.0, "atp": 1011.0, "day_open": 1000.5, "day_high": 1021.7, "day_low": 999.8,
        "vtt": 1_000_000, "avg_volume_20": 2_000_000, "atr_pct": 2.0,
        "sma20": 960.0, "trend_20_pct": 6.0, "efficiency_20": 0.4,
        "prior_high": 1030.0, "prior_low": 985.0, "high_20": 1050.0, "low_20": 930.0,
        "swing_high_5": 1025.0, "swing_low_5": 975.0, "coil_high": None, "coil_low": None,
        "orb_high": 1004.0, "orb_locked": True,
        "spread_pct": 0.03, "fut_spread_pct": 0.02,
        "fut_ltp": 1015.0, "fut_prev_close": 1003.0, "fut_oi": 1_060_000, "fut_poi": 1_000_000, "days_to_expiry": 15,
        "tbq": 130_000, "tsq": 100_000,
        "bars": tuple(bars), "fut_bars": tuple(fut_bars),
        "minute_history": [bar.volume for bar in bars[-20:]], "minute_weights": [1.0] * 20,
        "last_tick_at": None, "fo_ban": False,
    }
    quote.update(overrides)
    return quote


def _eval(quote: dict[str, Any], config: MomentumConfig | None = None, now: float | None = None) -> dict[str, Any]:
    row = evaluate(quote, progress=PROGRESS, now=now, config=config or MomentumConfig(), nifty_change_pct=NIFTY)
    assert row is not None
    return row


# ------------------------------------------------------------ required cases


def test_fresh_long_buildup_pullback_with_room_passes():
    row = _eval(_quote())
    assert row["status"] == "qualified", row["reject_reasons"]
    assert row["horizon"] == "intraday"
    assert row["direction"] == "long"
    assert row["setup_type"] == "VWAP_PULLBACK"
    assert row["oi_buildup_type"] == "long_buildup"
    assert row["rr_ratio"] >= 2.0
    assert row["stop_loss"] < row["entry_zone"]["low"] < row["entry_zone"]["high"] < row["target_1"] < row["target_2"]
    assert row["target_1_basis"] == "day_high"
    assert row["invalidation_reason"] and "VWAP" in row["invalidation_reason"]
    assert 60.0 <= row["score"] <= 100.0
    assert row["momentum_quality"] is not None and row["entry_risk_quality"] is not None
    # The worst fill in the zone still clears the reward-to-risk gate.
    worst = row["entry_zone"]["high"]
    assert (row["target_1"] - worst) / (worst - row["stop_loss"]) >= 2.0 - 1e-6


def test_stock_far_from_vwap_is_rejected():
    row = _eval(_quote(ltp=1052.0, day_high=1052.0))
    assert row["status"] == "rejected"
    assert row["features"]["ext_vwap_atr"] > 1.25
    assert any(reason.startswith("Extended") for reason in row["reject_reasons"])


def test_extension_inside_the_cap_is_penalised():
    config = MomentumConfig()

    def extension_points(ext: float) -> float:
        ev = _Eval(features={"ext_vwap_atr": ext, "spread_pct": 0.03, "fut_spread_pct": 0.02})
        _entry_risk_quality(ev, 2.5, "vwap", config)
        return ev.components["extension"]

    assert extension_points(0.3) == pytest.approx(config.w_extension)
    assert extension_points(1.0) < extension_points(0.8) < extension_points(0.3)
    assert extension_points(1.25) == pytest.approx(0.0)


def test_short_covering_spike_with_poor_reward_to_risk_is_rejected():
    row = _eval(_quote(fut_oi=940_000))
    assert row["oi_buildup_type"] == "short_covering"
    assert row["status"] == "rejected"
    assert 2.0 <= row["rr_ratio"] < 2.5
    assert any("short covering needs 2.5" in reason for reason in row["reject_reasons"])


def test_short_covering_with_room_ranks_below_fresh_buildup():
    room = {"day_high": 1025.0}
    fresh = _quote(symbol="FRESH", **room)
    covering = _quote(symbol="COVER", fut_oi=940_000, **room)
    fresh_row = _eval(fresh)
    covering_row = _eval(covering)
    assert fresh_row["status"] == "qualified", fresh_row["reject_reasons"]
    assert covering_row["rr_ratio"] >= 2.5
    assert covering_row["score"] < 0.7 * fresh_row["score"]
    ranked = rank_momentum_rr([covering, fresh], progress=PROGRESS, config=MomentumConfig())
    assert [row["symbol"] for row in ranked][0] == "FRESH"


# ---------------------------------------------------------------- guardrails


def test_ban_list_and_wide_spread_are_rejected():
    banned = _eval(_quote(fo_ban=True))
    assert banned["status"] == "rejected" and "ban" in banned["reject_reasons"][0]
    assert banned["swing"] is None
    wide = _eval(_quote(spread_pct=0.4))
    assert wide["status"] == "rejected" and "spread" in wide["reject_reasons"][0]
    thin = _eval(_quote(avg_volume_20=100_000))
    assert thin["status"] == "rejected" and "turnover" in thin["reject_reasons"][0]


def test_opposing_futures_buildup_is_rejected():
    row = _eval(_quote(fut_ltp=990.0))
    assert row["oi_buildup_type"] == "short_buildup"
    assert row["status"] == "rejected"


def test_single_minute_spike_is_not_sustained_volume():
    quiet = [1_000] * 19 + [60_000]
    row = _eval(_quote(minute_history=quiet))
    assert row["status"] == "rejected"
    assert any("Sustained RVOL" in reason for reason in row["reject_reasons"])


def test_tight_structure_is_widened_to_the_noise_floor_before_reward_to_risk():
    config = MomentumConfig()
    quote = _quote()
    row = _eval(quote, config)
    atr5 = atr_5m(list(quote["bars"]), config.atr5_period)
    risk = quote["ltp"] - row["stop_loss"]
    # VWAP sits 1.5 below the price: the structural stop would have been about 2 points.
    assert row["stop_basis"] == "noise_floor"
    assert risk >= config.min_stop_atr5 * atr5 - 0.01
    assert row["rr_ratio"] == pytest.approx((row["target_1"] - quote["ltp"]) / risk, abs=0.01)


def test_stop_wider_than_the_cap_is_a_late_entry():
    row = _eval(_quote(), config_from_dict({"max_stop_atr": 0.1}))
    assert row["status"] == "rejected"
    assert any("late entry" in reason for reason in row["reject_reasons"])


def test_entry_window_and_stale_print():
    after_cutoff = _epoch(14, 45)
    row = _eval(_quote(last_tick_at=after_cutoff), now=after_cutoff)
    assert "Outside the intraday entry window" in row["reject_reasons"]
    stale = _eval(_quote(last_tick_at=_epoch(11, 0)), now=_epoch(11, 5))
    assert stale["reject_reasons"] == ["No fresh print"]


# --------------------------------------------------------------------- swing


def test_swing_plan_is_promoted_when_the_intraday_window_has_closed():
    now = _epoch(15, 5)
    row = _eval(_quote(last_tick_at=now, swing_low_5=995.0, prior_low=998.0), now=now)
    assert row["swing"]["eligible"], row["swing"]
    assert row["status"] == "qualified"
    assert row["horizon"] == "swing"
    assert row["setup_type"] == "DAILY_TREND"
    assert row["rr_ratio"] >= 2.0
    assert row["stop_loss"] < row["ltp"] < row["target_1"] < row["target_2"]


def test_swing_plan_needs_room_to_the_twenty_day_high():
    row = _eval(_quote())
    assert row["swing"]["eligible"] is False
    assert "reward to risk" in row["swing"]["reason"]


# -------------------------------------------------------------------- config


def test_config_override_changes_the_gate():
    strict = config_from_dict({"min_rr": 3.0})
    row = _eval(_quote(), strict)
    assert row["status"] == "rejected"
    assert any("needs 3.0" in reason for reason in row["reject_reasons"])


def test_config_rejects_unknown_keys_and_bad_types():
    with pytest.raises(ValueError):
        config_from_dict({"min_rrr": 3.0})
    with pytest.raises(ValueError):
        config_from_dict({"swing_enabled": "yes"})


def test_config_file_round_trip(tmp_path):
    path = tmp_path / "rr.json"
    path.write_text(json.dumps({"_comment": "tuning run 7", "min_rr": 2.5, "min_rvol": 1.8}))
    config = load_config(path)
    assert (config.min_rr, config.min_rvol, config.max_vwap_ext_atr) == (2.5, 1.8, MomentumConfig().max_vwap_ext_atr)
    assert load_config(tmp_path / "missing.json") == MomentumConfig()


def test_shipped_config_file_loads():
    assert DEFAULT_PATH.exists()
    assert isinstance(load_config(DEFAULT_PATH), MomentumConfig)


# ------------------------------------------------------------ live book feed


def _context() -> SymbolContext:
    return SymbolContext(symbol="RELIANCE", company_name="Reliance", sector="Energy", cash_key=CASH,
                         future_key=FUT, future_expiry="2026-11-23", avg_volume_20=1_000_000,
                         prior_high=100.0, prior_low=90.0, prior_close=98.0, fo_ban=True, swing_low_5=93.0)


def test_live_book_signs_prints_and_keeps_minute_bars():
    book = LiveBook({"RELIANCE": _context()})
    tick = {"prev_close": 98.0}
    book.apply_frame([(CASH, {**tick, "ltp": 100.0, "vtt": 1_000, "bid": 99.9, "ask": 100.1})], _epoch(10, 0, 1))
    book.apply_frame([(CASH, {**tick, "ltp": 100.1, "vtt": 1_100, "bid": 100.0, "ask": 100.2,
                              "bid_qty": 500, "ask_qty": 300, "tbq": 9_000, "tsq": 6_000})], _epoch(10, 0, 10))
    book.apply_frame([(CASH, {**tick, "ltp": 100.0, "vtt": 1_140})], _epoch(10, 0, 20))
    book.apply_frame([(CASH, {**tick, "ltp": 100.0, "vtt": 1_150})], _epoch(10, 1, 2))
    view = book.view()[CASH]
    assert view.bars[-1].delta == 60
    assert view.bars[-1].volume == 140
    assert (view.tbq, view.tsq, view.bid_qty, view.ask_qty) == (9_000, 6_000, 500, 300)
    quote = book.export_quotes()[0]
    assert quote["bars"] is view.bars
    assert quote["fo_ban"] is True and quote["swing_low_5"] == 93.0


def test_bar_tuple_is_rebuilt_once_per_minute_not_per_tick():
    book = LiveBook({"RELIANCE": _context()})
    book.apply_frame([(CASH, {"ltp": 100.0, "vtt": 1_000, "prev_close": 98.0})], _epoch(10, 0, 1))
    book.apply_frame([(CASH, {"ltp": 100.1, "vtt": 1_100, "prev_close": 98.0})], _epoch(10, 1, 1))
    first = book.view()[CASH].bars
    book.apply_frame([(CASH, {"ltp": 100.2, "vtt": 1_200, "prev_close": 98.0})], _epoch(10, 1, 20))
    assert book.view()[CASH].bars is first


def test_hub_serves_the_momentum_rr_boards(tmp_path):
    hub = LiveScanHub(writer=LiveScanWriter(TimelineStore(tmp_path / "rr.db")))
    hub._book = LiveBook({"RELIANCE": _context()})
    book = hub._book
    book.apply_frame([(CASH, {"ltp": 99.5, "vtt": 1_000, "prev_close": 98.0})], time.time())
    hub._publish_once()
    body = json.loads(hub.snapshot_json("all", 50))
    assert body["momentum_rr"] == []
    rejected = json.loads(hub.snapshot_json("momentum_rr_rejected", 50))
    assert rejected["rows"][0]["symbol"] == "RELIANCE"
    assert rejected["rows"][0]["reject_reasons"]
