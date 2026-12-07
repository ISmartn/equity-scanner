"""Order Flow index tape: index futures from the dump, delta, divergence, the volume profile, the tape log. Offline."""

from __future__ import annotations

import datetime as dt
from collections import deque

import pytest

from app.services.live_scan.state import LiveBook, MinuteBar
from app.services.live_scan.universe import select_front_futures, select_index_futures
from app.services.order_flow.provider import parse_candles
from app.services.order_flow.session import IST
from app.services.order_flow.signal_log import SignalLog
from app.services.order_flow.tape import (
    bar_epoch_ms,
    book_reading,
    divergence,
    profile_step,
    tape_reading,
    tape_rows,
    volume_profile,
)


def _expiry_ms(year: int, month: int, day: int) -> int:
    return int(dt.datetime(year, month, day, 15, 30, tzinfo=IST).timestamp() * 1000)


def _future(symbol: str, key: str, expiry: int, kind: str = "INDEX") -> dict:
    return {
        "instrument_key": key,
        "segment": "NSE_FO",
        "instrument_type": "FUT",
        "underlying_symbol": symbol,
        "underlying_type": kind,
        "expiry": expiry,
        "weekly": False,
    }


DUMP = [
    _future("NIFTY", "NSE_FO|3", _expiry_ms(2027, 2, 23)),
    _future("NIFTY", "NSE_FO|1", _expiry_ms(2026, 12, 29)),
    _future("NIFTY", "NSE_FO|2", _expiry_ms(2027, 1, 25)),
    _future("NIFTY", "NSE_FO|0", _expiry_ms(2026, 11, 24)),  # expired
    _future("BANKNIFTY", "NSE_FO|11", _expiry_ms(2026, 12, 29)),
    _future("RELIANCE", "NSE_FO|21", _expiry_ms(2026, 12, 29), kind="EQUITY"),
]


def test_index_futures_are_every_listed_month_nearest_first() -> None:
    chosen = select_index_futures(DUMP, {"NIFTY", "BANKNIFTY", "RELIANCE"}, dt.date(2026, 12, 7))
    assert [c.instrument_key for c in chosen["NIFTY"]] == ["NSE_FO|1", "NSE_FO|2", "NSE_FO|3"]
    assert [c.expiry for c in chosen["NIFTY"]] == ["2026-12-29", "2027-01-25", "2027-02-23"]
    assert [c.instrument_key for c in chosen["BANKNIFTY"]] == ["NSE_FO|11"]
    assert "RELIANCE" not in chosen


def test_stock_futures_still_skip_index_rows() -> None:
    chosen = select_front_futures(DUMP, {"NIFTY", "RELIANCE"}, dt.date(2026, 12, 7))
    assert set(chosen) == {"RELIANCE"}


def test_candles_keep_high_low_and_volume_for_the_profile() -> None:
    payload = {"data": {"candles": [["2026-12-07T09:15:00+05:30", 26000, 26010, 25990, 26005, 1200, 1_500_000]]}}
    (candle,) = parse_candles(payload)
    assert (candle["close"], candle["oi"], candle["high"], candle["low"], candle["volume"]) == (26005, 1_500_000, 26010, 25990, 1200)


def test_bar_minutes_map_to_ist_clock() -> None:
    at = bar_epoch_ms("2026-12-07", 0)
    assert dt.datetime.fromtimestamp(at / 1000, IST).strftime("%H:%M") == "09:15"
    assert bar_epoch_ms("2026-12-07", 15) - at == 15 * 60_000


def _bar(index: int, close: float, volume: int, delta: int, oi: float = 1e6) -> MinuteBar:
    return MinuteBar(index=index, open=close, high=close + 1, low=close - 1, close=close, volume=volume, vwap=close, delta=delta, oi=oi)


def test_tape_reading_sums_delta_and_cumulative_delta() -> None:
    bars = [_bar(i, 26000 + i, 100, 40 if i % 2 else -10) for i in range(20)]
    rows = tape_rows("2026-12-07", bars)
    reading = tape_reading(rows)
    assert reading is not None
    assert reading["minutes"] == 20
    assert reading["cvd"] == sum(40 if i % 2 else -10 for i in range(20))
    last15 = [40 if i % 2 else -10 for i in range(5, 20)]
    assert reading["delta15"] == sum(last15)
    assert reading["deltaRatio15"] == pytest.approx(sum(last15) / 1500)
    assert reading["buyShare15"] == pytest.approx(sum(1 for d in last15 if d > 0) / 15)
    assert reading["bars"][-1][4] == reading["cvd"]
    assert tape_reading([]) is None


def test_divergence_is_a_rise_on_net_selling_or_a_fall_on_net_buying() -> None:
    rising_on_selling = tape_rows("2026-12-07", [_bar(i, 26000 + 2 * i, 100, -30) for i in range(30)])
    assert divergence(rising_on_selling)["kind"] == "bearish"
    falling_on_buying = tape_rows("2026-12-07", [_bar(i, 26000 - 2 * i, 100, 30) for i in range(30)])
    assert divergence(falling_on_buying)["kind"] == "bullish"
    agreeing = tape_rows("2026-12-07", [_bar(i, 26000 + 2 * i, 100, 30) for i in range(30)])
    assert divergence(agreeing) is None
    too_short = tape_rows("2026-12-07", [_bar(i, 26000 + 2 * i, 100, -30) for i in range(5)])
    assert divergence(too_short) is None


def test_book_reading_needs_both_sides() -> None:
    assert book_reading({"tbq": 0, "tsq": 100}) is None
    book = book_reading({"tbq": 300, "tsq": 100, "bid": 1, "ask": 2})
    assert book["imbalance"] == 0.5


def test_profile_step_is_round_and_scales_with_price() -> None:
    assert profile_step(26000) == 5
    assert profile_step(59000) == 10
    assert profile_step(0) == 1.0


def test_volume_profile_point_of_control_and_value_area() -> None:
    candles = [
        {"close": 100.0, "high": 100.0, "low": 100.0, "volume": 10},
        {"close": 101.0, "high": 101.0, "low": 101.0, "volume": 70},
        {"close": 102.0, "high": 102.0, "low": 102.0, "volume": 15},
        {"close": 103.0, "high": 103.0, "low": 103.0, "volume": 5},
    ]
    profile = volume_profile(candles, step=1.0)
    assert profile["poc"] == 101.5
    # The point of control alone holds 70% of the volume, so the value area is its one bin.
    assert profile["val"] == 101.0 and profile["vah"] == 102.0
    wider = volume_profile([{**c, "volume": v} for c, v in zip(candles, (10, 40, 30, 20))], step=1.0)
    # 40 at 101, then the heavier neighbour 102 (30) makes 70.
    assert (wider["val"], wider["vah"]) == (101.0, 103.0)
    assert profile["volume"] == 100
    assert volume_profile([{"close": 1.0, "volume": 0}]) is None


def test_volume_profile_spreads_a_candle_over_its_range() -> None:
    profile = volume_profile([{"close": 101.0, "high": 102.9, "low": 100.0, "volume": 30}], step=1.0)
    assert [row[1] for row in profile["bins"]] == [10.0, 10.0, 10.0]


def test_tape_log_merges_by_minute(tmp_path) -> None:
    log = SignalLog(tmp_path)
    log.put_tape("2026-12-07", "NIFTY", [[1, 0, 0, 0, 10, 5, 1, 0], [2, 0, 0, 0, 11, 5, 2, 0]])
    # A restarted feed sends only its later minutes: the earlier ones stay.
    log.put_tape("2026-12-07", "NIFTY", [[2, 0, 0, 0, 11, 6, 3, 0], [3, 0, 0, 0, 12, 5, -1, 0]])
    assert log.read_tape("2026-12-07", "NIFTY") == [
        [1, 0, 0, 0, 10, 5, 1, 0],
        [2, 0, 0, 0, 11, 6, 3, 0],
        [3, 0, 0, 0, 12, 5, -1, 0],
    ]
    assert log.read_tape("2026-12-07", "BANKNIFTY") == []


def test_tape_futures_tick_and_seal_but_stay_off_the_boards() -> None:
    book = LiveBook({}, tape_futures=[("NIFTY", "NSE_FO|1")])
    assert book.instrument_keys == ["NSE_FO|1"]
    assert book.export_quotes() == []
    assert book.counts(fresh_after=0)["symbols"] == 0
    assert isinstance(book._by_key["NSE_FO|1"].bars, deque) and book._by_key["NSE_FO|1"].bars.maxlen >= 375


def test_tape_future_ticks_seal_into_bars_with_delta() -> None:
    book = LiveBook({}, tape_futures=[("NIFTY", "NSE_FO|1")])

    def tick(minute: int, second: int, ltp: float, vtt: int, bid: float, ask: float):
        at = dt.datetime(2026, 12, 7, 10, minute, second, tzinfo=IST)
        parsed = {"ltp": ltp, "vtt": vtt, "bid": bid, "ask": ask, "bid_qty": 650, "ask_qty": 325, "tbq": 90_000, "tsq": 60_000, "oi": 12e6}
        return book.apply("NSE_FO|1", parsed, at)

    tick(0, 1, 26000.0, 10_000, 25999.5, 26000.0)
    tick(0, 20, 26001.0, 10_650, 26000.5, 26001.0)  # 650 at the ask: bought
    tick(0, 40, 26000.0, 10_975, 26000.0, 26000.5)  # 325 at the bid: sold
    tick(1, 5, 26000.5, 11_000, 26000.0, 26000.5)  # the next minute seals 10:00
    state = book.view()["NSE_FO|1"]
    (bar,) = state.bars
    assert (bar.volume, bar.delta, bar.oi) == (975, 650 - 325, 12e6)
    assert state.tbq == 90_000 and state.tsq == 60_000
    rows = tape_rows("2026-12-07", state.bars)
    assert dt.datetime.fromtimestamp(rows[0][0] / 1000, IST).strftime("%H:%M") == "10:00"
    assert tape_reading(rows)["cvd"] == 325


def test_tape_route_is_index_only_and_off_without_the_feed(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from app.main import app
    from app.routes import order_flow as routes

    class NoHub:
        def index_tape(self, _symbol):
            return None

    class Collector:
        @staticmethod
        def now_ms() -> float:
            return dt.datetime(2026, 12, 7, 11, 0, tzinfo=IST).timestamp() * 1000

        async def futures_for(self, _symbol, _session):
            return {"months": [{"candles": [{"close": 26000.0, "high": 26004.0, "low": 25996.0, "volume": 100}]}]}

    monkeypatch.setattr(routes, "get_signal_log", lambda: SignalLog(tmp_path))
    monkeypatch.setattr(routes, "get_live_scan_hub", lambda: NoHub())
    monkeypatch.setattr(routes, "get_collector", lambda: Collector())
    client = TestClient(app)
    assert client.get("/api/order-flow/tape/RELIANCE").status_code == 404
    body = client.get("/api/order-flow/tape/nifty").json()
    assert body["symbol"] == "NIFTY" and body["feed"] == "off" and body["tape"] is None and body["book"] is None
    assert body["note"] and body["profile"]["poc"] > 0
