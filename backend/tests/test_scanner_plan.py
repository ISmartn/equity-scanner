from __future__ import annotations

import pytest

from app.services.scanner.plan import build_trade_plan


def _candles(n: int = 20, price: float = 100.0, spread: float = 2.0) -> list[dict]:
    """Flat bars with a true range of ``spread`` (so ATR == spread)."""
    return [
        {"date": f"2026-01-{i + 1:02d}", "open": price, "high": price + spread / 2, "low": price - spread / 2, "close": price}
        for i in range(n)
    ]


def _signal(candles: list[dict], pattern: str, triggered: bool, **details) -> dict:
    return {"trade_date": candles[-1]["date"], "pattern_type": pattern, "triggered_today": triggered, "details": details}


def test_trigger_enters_at_close_with_structure_stop_and_2r_3r() -> None:
    candles = _candles()
    candles[-3]["low"] = 97.0
    plan = build_trade_plan(_signal(candles, "vcp", True, pivot_high=100.5), candles)
    assert plan["entry"] == 100.0 and plan["entry_type"] == "close"
    assert plan["stop"] == pytest.approx(97.0 - 0.1 * plan["atr"], abs=0.01)
    assert plan["stop_basis"] == "below 5-day low"
    risk = plan["entry"] - plan["stop"]
    assert [t["price"] for t in plan["targets"]] == [pytest.approx(100 + 2 * risk, abs=0.02), pytest.approx(100 + 3 * risk, abs=0.02)]


def test_setup_is_a_buy_stop_above_the_pivot() -> None:
    candles = _candles()
    candles[-2]["low"] = 96.0
    plan = build_trade_plan(_signal(candles, "darvas_pre_setup", False, pivot_high_20d=102.0), candles)
    assert plan["entry_type"] == "buy_stop"
    assert plan["entry"] == pytest.approx(102.1, abs=0.01)
    assert plan["entry_basis"] == "buy-stop above 20-day high"


def test_stop_is_widened_to_one_atr_and_capped_at_two_and_a_half() -> None:
    candles = _candles(spread=1.0)
    candles[-1]["low"] = 98.5
    normal = build_trade_plan(_signal(candles, "pocket_pivot", True), candles)
    assert normal["stop_basis"] == "below signal-day low"
    assert 1.0 < normal["risk_atr"] < 2.5

    candles = _candles()
    widened = build_trade_plan(_signal(candles, "pocket_pivot", True), candles)
    assert widened["risk_atr"] == pytest.approx(1.0)
    assert widened["stop_basis"].startswith("1×ATR")

    candles[-1]["low"] = 90.0
    capped = build_trade_plan(_signal(candles, "pocket_pivot", True), candles)
    assert capped["stop"] == pytest.approx(capped["entry"] - 2.5 * capped["atr"], abs=0.02)
    assert capped["stop_basis"].startswith("2.5×ATR cap")


def test_pole_flag_second_target_uses_measured_move_when_farther() -> None:
    candles = _candles()
    plan = build_trade_plan(
        _signal(candles, "pole_flag", False, flag_high=101.0, flag_low=97.0, target_price=125.0), candles
    )
    assert plan["targets"][1]["basis"] == "measured move"
    assert plan["targets"][1]["price"] == 125.0


def test_no_plan_without_enough_bars_or_a_date_mismatch() -> None:
    candles = _candles(10)
    assert build_trade_plan(_signal(candles, "vcp", True), candles) is None
    candles = _candles()
    signal = _signal(candles, "vcp", True)
    signal["trade_date"] = "2026-02-01"
    assert build_trade_plan(signal, candles) is None
