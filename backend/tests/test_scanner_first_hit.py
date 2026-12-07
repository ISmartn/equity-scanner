from app.services.scanner.analysis import compute_first_hit
from app.services.scanner.odds import odds_for_signal


def _bars(closes, *, start_day=1, spread=1.0, highs=None, lows=None, opens=None):
    bars = []
    for i, close in enumerate(closes):
        bars.append(
            {
                "date": f"2025-01-{start_day + i:02d}",
                "open": opens[i] if opens else close,
                "high": highs[i] if highs else close + spread,
                "low": lows[i] if lows else close - spread,
                "close": close,
            }
        )
    return bars


# 15 flat bars of true range 2 → ATR 2; entry on the 15th at 100.
PAST = _bars([100.0] * 15)
ENTRY = PAST[-1]["date"]


def _run(forward, horizon=20):
    return compute_first_hit(PAST + forward, entry_date=ENTRY, entry_close=100.0, horizon=horizon)


def test_up_when_target_trades_first():
    forward = _bars([101, 102, 103], start_day=16, highs=[101.5, 102.5, 104.5], lows=[100, 101, 102])
    result = _run(forward)
    assert result["first_hit"] == "up"
    assert result["first_hit_day"] == 3
    assert result["atr_pct"] == 2.0
    assert result["target_pct"] == 4.0
    assert result["stop_pct"] == -2.0


def test_down_when_stop_trades_first():
    forward = _bars([99, 98], start_day=16, highs=[100, 99], lows=[98.5, 97.5])
    result = _run(forward)
    assert result["first_hit"] == "down"
    assert result["first_hit_day"] == 2


def test_bar_through_both_levels_counts_down_unless_it_opens_above_target():
    wide = _bars([100], start_day=16, highs=[105], lows=[97])
    assert _run(wide)["first_hit"] == "down"
    gap_up = _bars([104.5], start_day=16, highs=[105], lows=[97], opens=[104.2])
    assert _run(gap_up)["first_hit"] == "up"


def test_none_after_full_window_and_open_before_it():
    quiet = _bars([100.5] * 3, start_day=16, spread=0.5)
    assert _run(quiet, horizon=3)["first_hit"] == "none"
    assert _run(quiet, horizon=5)["first_hit"] is None


def test_odds_fall_back_to_wider_bucket_when_sample_is_small():
    table = {
        ("vcp",): [40, 30, 100],
        ("vcp", "setup"): [20, 15, 50],
        ("vcp", "setup", "90-99"): [5, 3, 10],
    }
    odds = odds_for_signal(table, {"pattern_type": "vcp", "triggered_today": False, "score": 93})
    assert odds["basis"] == "pattern_status"
    assert odds["up_pct"] == 40.0
    assert odds["down_pct"] == 30.0
    assert odds["sample"] == 50
    assert odds_for_signal({}, {"pattern_type": "vcp", "triggered_today": True, "score": 93}) is None
