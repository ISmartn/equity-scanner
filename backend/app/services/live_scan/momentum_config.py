"""Every threshold of the asymmetric momentum board, in one immutable object.

The JSON file overrides any subset of the fields. The loaded config is swapped
as one reference, never mutated, so the ranker thread reads it without a lock.
A backtest passes its own ``MomentumConfig`` straight to ``momentum_rr``.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any

CONFIG_ENV = "MOMENTUM_RR_CONFIG"
DEFAULT_PATH = Path(__file__).resolve().parents[3] / "config" / "momentum_rr.json"


@dataclass(frozen=True, slots=True)
class MomentumConfig:
    version: str = "2026-12-02.1"

    # Universe and session. Minutes are counted from the 09:15 open.
    min_price: float = 100.0
    max_tick_age_sec: float = 30.0
    min_session_bars: int = 20
    entry_start_minute: int = 20
    entry_cutoff_minute: int = 315

    # Liquidity.
    max_spread_pct: float = 0.15
    max_fut_spread_pct: float = 0.10
    min_turnover_cr: float = 50.0

    # Extension, in daily ATR.
    max_vwap_ext_atr: float = 1.25
    full_marks_ext_atr: float = 0.5
    max_range_used_atr: float = 1.6

    # Futures open interest. The day floors match the order-flow daily reading.
    oi_price_floor_pct: float = 0.5
    oi_floor_pct: float = 2.0
    oi_fresh_bars: int = 15
    oi_fresh_floor_pct: float = 0.3
    covering_mult: float = 0.6
    covering_min_rr: float = 2.5
    neutral_mult: float = 0.75

    # Participation and order flow.
    min_rvol: float = 1.5
    min_rvol_sustained: float = 1.2
    sustained_bars: int = 5
    flow_bars: int = 15
    min_delta_ratio: float = 0.10
    persistence_bars: int = 10
    min_delta_persistence: float = 0.6
    vwap_hold_bars: int = 15
    min_vwap_hold: float = 0.7

    # Stops. The floor is checked before the reward-to-risk gate: a stop inside
    # the noise makes any target look like a large multiple of the risk.
    atr5_period: int = 14
    min_stop_atr5: float = 1.5
    min_stop_pct: float = 0.25
    min_stop_spreads: float = 4.0
    max_stop_atr: float = 0.6
    stop_buffer_atr5: float = 0.25

    # Targets.
    min_rr: float = 2.0
    rr_score_cap: float = 4.0
    # Names that clear the RVOL gate run wider than an average day; at 1.0 a
    # pullback could not reach 2R once the stop sits at the noise floor.
    day_range_budget_atr: float = 1.5
    t2_extension_atr: float = 1.5

    # Setups.
    pullback_lookback: int = 5
    pullback_touch_atr: float = 0.15
    breakout_lookback: int = 10
    breakout_max_past_atr: float = 0.25
    breakout_min_burst: float = 1.5
    expansion_min_ext_atr: float = 0.5
    expansion_min_score: float = 70.0
    pivot_lookback: int = 30
    pivot_wing: int = 2
    efficiency_bars: int = 60

    # Scoring. Momentum weights add to 100, entry-risk weights add to 100.
    w_oi: float = 25.0
    w_volume: float = 20.0
    w_flow: float = 20.0
    w_trend: float = 20.0
    w_rs: float = 15.0
    w_extension: float = 35.0
    w_rr: float = 30.0
    w_stop: float = 20.0
    w_liquidity: float = 15.0
    momentum_share: float = 0.55
    min_score: float = 60.0
    rs_full_marks_atr: float = 0.5
    noise_floor_stop_quality: float = 0.6

    # Swing plan (2 to 5 sessions), on daily structure.
    swing_enabled: bool = True
    swing_min_stop_atr: float = 0.8
    swing_max_stop_atr: float = 2.0
    swing_t1_atr: float = 2.0
    swing_t2_atr: float = 3.5
    swing_min_rr: float = 2.0
    swing_min_efficiency: float = 0.2
    swing_rollover_days: int = 2


_FIELD_TYPES = {item.name: item.type for item in fields(MomentumConfig)}
_CASTS = {"float": float, "int": int, "bool": bool, "str": str}


def config_from_dict(overrides: dict[str, Any], base: MomentumConfig | None = None) -> MomentumConfig:
    """Apply ``overrides`` to ``base``. Unknown keys raise so a typo cannot silently fall back."""
    unknown = sorted(set(overrides) - set(_FIELD_TYPES))
    if unknown:
        raise ValueError(f"Unknown momentum config keys: {', '.join(unknown)}")
    values: dict[str, Any] = {}
    for key, value in overrides.items():
        cast = _CASTS[str(_FIELD_TYPES[key])]
        if cast is bool and not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        values[key] = cast(value)
    return replace(base or MomentumConfig(), **values)


def load_config(path: str | Path | None = None) -> MomentumConfig:
    """The JSON at ``path``, else ``$MOMENTUM_RR_CONFIG``, else the shipped file. Missing file: defaults."""
    target = Path(path or os.getenv(CONFIG_ENV) or DEFAULT_PATH)
    if not target.exists():
        return MomentumConfig()
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{target} must hold one JSON object")
    data = {key: value for key, value in data.items() if not key.startswith("_")}
    return config_from_dict(data)


def config_dict(config: MomentumConfig) -> dict[str, Any]:
    return asdict(config)


_current = MomentumConfig()


def get_config() -> MomentumConfig:
    return _current


def set_config(config: MomentumConfig) -> None:
    global _current
    _current = config


def reload_config(path: str | Path | None = None) -> MomentumConfig:
    config = load_config(path)
    set_config(config)
    return config
