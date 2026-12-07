"""Order Flow's data, from the lab's own Upstox client and database.

Implements the standalone provider contract (server/providers/types.mjs):

- ``expiries(u)``              live option expiries, from Upstox option contracts
- ``option_chain(u, expiry)``  Upstox put/call chain; spot from the chain, previous close from the lab's daily candles
- ``futures(u, session)``      the near-month future: 1-minute candles (with OI) from Upstox,
                               previous close and OI from Upstox daily candles

A stock's near-month future comes from ``futures_oi_daily``, the lab's stored
F&O snapshot, or from Upstox's instrument dump once the stored contract has
expired; only that one month is read. An NSE index (NIFTY, BANKNIFTY, ...) has
no stored future, so every listed month is read from the dump and the page
adds their open interest together, which cancels a roll into the next month.

Every Upstox call goes through the lab's shared key pool (``upstox_keys``):
split across ``UPSTOX_KEYS`` tokens, each held to its per-second limit.
"""

from __future__ import annotations

import asyncio
import time
from datetime import date, datetime, timedelta
from typing import Any

from ...config import INDEX_INSTRUMENT_KEYS, normalize_symbol, resolve_instrument_key
from ...db.store import get_store
from ..upstox_client import (
    extract_option_expiries,
    get_historical_candles,
    get_intra_day_candles,
    get_option_contracts,
    get_put_call_option_chain,
)
from ..upstox_keys import get_key_pool, upstox_key_count
from .market_file import _finite
from .session import latest_trading_session_date, market_parts

_HISTORY_DAYS = 15


def _num(value: Any) -> float | None:
    return float(value) if _finite(value) else None


def _positive(value: Any) -> float | None:
    number = _num(value)
    return number if number is not None and number > 0 else None


def _rows(payload: Any) -> list[dict[str, Any]]:
    """The list of rows inside an Upstox answer, under ``data`` (possibly nested once)."""
    data = payload.get("data") if isinstance(payload, dict) else payload
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        data = data["data"]
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def _leg(side: dict[str, Any] | None) -> dict[str, Any] | None:
    """One Upstox option side as the contract's leg; None when the side is not listed."""
    if not isinstance(side, dict) or not isinstance(side.get("market_data"), dict):
        return None
    market = side["market_data"]
    greeks = side.get("option_greeks") if isinstance(side.get("option_greeks"), dict) else {}
    ltp = _num(market.get("ltp")) or 0.0
    return {
        "ltp": ltp,
        "prevClose": _positive(market.get("close_price")),
        "oi": _num(market.get("oi")) or 0.0,
        "prevOi": _num(market.get("prev_oi")),
        "volume": _num(market.get("volume")) or 0.0,
        "prevVolume": None,
        "avgPrice": ltp,  # the chain carries no average price
        "iv": _num(greeks.get("iv")),
        "bid": _num(market.get("bid_price")) or 0.0,
        "ask": _num(market.get("ask_price")) or 0.0,
        "bidQty": _num(market.get("bid_qty")) or 0.0,
        "askQty": _num(market.get("ask_qty")) or 0.0,
        "dayHigh": None,
        "dayLow": None,
        "lastTradeAt": None,
        "delta": _num(greeks.get("delta")),
    }


def parse_option_chain(payload: Any, *, expiry: str, at: float, prev_close: float | None) -> dict[str, Any]:
    """Upstox's put/call chain as the contract's OptionChain. Spot is the chain's own underlying price."""
    rows = _rows(payload)
    spot = next((_num(row.get("underlying_spot_price")) for row in rows if _num(row.get("underlying_spot_price"))), None)
    strikes = []
    for row in rows:
        strike = _num(row.get("strike_price"))
        if strike is None:
            continue
        strikes.append({"strike": strike, "call": _leg(row.get("call_options")), "put": _leg(row.get("put_options"))})
    strikes.sort(key=lambda item: item["strike"])
    return {"expiry": expiry, "at": at, "spot": spot or 0.0, "prevClose": prev_close, "atm": None, "strikes": strikes}


def parse_candles(payload: Any) -> list[dict[str, Any]]:
    """Upstox candles ``[time, open, high, low, close, volume, oi]`` as ``{at, close, oi, high, low, volume}``, ascending.

    High, low and volume feed the volume profile; a candle without them still counts for close and open interest.
    """
    candles = None
    if isinstance(payload, dict):
        candles = payload.get("candles") or (payload.get("data") or {}).get("candles")
    out = []
    for candle in candles or []:
        if not isinstance(candle, (list, tuple)) or len(candle) < 7:
            continue
        try:
            at = datetime.fromisoformat(str(candle[0]).replace("Z", "+00:00")).timestamp() * 1000
        except ValueError:
            continue
        close = _num(candle[4])
        oi = _num(candle[6])
        if close is not None and close > 0 and oi is not None:
            high = _positive(candle[2]) or close
            low = _positive(candle[3]) or close
            volume = _num(candle[5]) or 0.0
            out.append({"at": at, "close": close, "oi": oi, "high": max(high, close), "low": min(low, close), "volume": max(volume, 0.0)})
    out.sort(key=lambda c: c["at"])
    return out


def parse_candles_daily(payload: Any) -> list[dict[str, Any]]:
    """Daily candles, newest first, as ``{at, close, oi}``."""
    return parse_candles(payload)[::-1]


def _is_index_key(key: str) -> bool:
    return key.startswith(("NSE_INDEX|", "BSE_INDEX|"))


class UpstoxOrderFlowProvider:
    id = "upstox"
    label = "Upstox"
    alwaysLive = False

    def __init__(self) -> None:
        self._daily: dict[tuple[str, str], dict[str, Any] | None] = {}

    @property
    def key_count(self) -> int:
        return upstox_key_count()

    # ── Helpers ────────────────────────────────────────────────────────────

    @staticmethod
    def _underlying_key(symbol: str) -> str:
        key = INDEX_INSTRUMENT_KEYS.get(normalize_symbol(symbol)) or resolve_instrument_key(symbol)
        if not key:
            raise RuntimeError(f"No Upstox instrument for {symbol}.")
        return key

    @staticmethod
    def _previous_close(key: str, session: str) -> float | None:
        """The underlying's close on the last stored session before ``session``."""
        with get_store().connection() as conn:
            if _is_index_key(key):
                row = conn.execute(
                    "SELECT close_price FROM index_candles WHERE instrument_token = ? AND timeframe = 'daily' AND ts < ? "
                    "ORDER BY ts DESC LIMIT 1",
                    (key, session),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT close_price FROM daily_candles WHERE instrument_token = ? AND trade_date < ? "
                    "ORDER BY trade_date DESC LIMIT 1",
                    (key, session),
                ).fetchone()
        return _positive(row["close_price"]) if row else None

    @staticmethod
    def _front_future(symbol: str, session: str) -> tuple[str, str] | None:
        """(instrument key, expiry) of the nearest future on or after ``session``, from the latest stored snapshot."""
        internal = normalize_symbol(symbol)
        with get_store().connection() as conn:
            row = conn.execute(
                "SELECT instrument_key, expiry FROM futures_oi_daily "
                "WHERE symbol = ? AND trade_date = (SELECT MAX(trade_date) FROM futures_oi_daily WHERE symbol = ?) "
                "AND expiry >= ? ORDER BY expiry LIMIT 1",
                (internal, internal, session),
            ).fetchone()
        return (row["instrument_key"], row["expiry"]) if row else None

    @staticmethod
    async def _call(fn, *args):
        """``fn`` on a key from the shared pool, which picks the token."""
        if not len(get_key_pool()):
            raise RuntimeError("Set UPSTOX_ACCESS_TOKEN in .env (the day's access token from the Upstox login).")
        return await fn(None, *args)

    # ── Contract ───────────────────────────────────────────────────────────

    async def expiries(self, u: dict[str, Any]) -> list[str]:
        key = self._underlying_key(u["symbol"])
        payload = await self._call(get_option_contracts, key)
        return sorted(extract_option_expiries(payload))

    async def _last_daily(self, key: str, session: str) -> dict[str, Any] | None:
        """The last Upstox daily candle before ``session`` (``{at, close, oi}``), read once per session."""
        cache_key = (key, session)
        if cache_key not in self._daily:
            before = (date.fromisoformat(session) - timedelta(days=1)).isoformat()
            from_day = (date.fromisoformat(session) - timedelta(days=_HISTORY_DAYS)).isoformat()
            daily = await self._call(get_historical_candles, key, "days", "1", before, from_day)
            candles = parse_candles_daily(daily)
            self._daily[cache_key] = candles[0] if candles else None
        return self._daily[cache_key]

    async def option_chain(self, u: dict[str, Any], expiry: str) -> dict[str, Any]:
        key = self._underlying_key(u["symbol"])
        session = latest_trading_session_date(time.time() * 1000)
        payload = await self._call(get_put_call_option_chain, key, expiry)
        prev_close = self._previous_close(key, session)
        if prev_close is None:
            # Bank Nifty and other indices without stored daily candles: Upstox's own daily history.
            last = await self._last_daily(key, session)
            prev_close = last["close"] if last else None
        return parse_option_chain(payload, expiry=expiry, at=time.time() * 1000, prev_close=prev_close)

    @staticmethod
    def _front_future_from_dump(symbol: str, session: str) -> tuple[str, str] | None:
        """The nearest listed future on or after ``session``, from Upstox's instrument dump (cached for 12 hours).

        The stored snapshot is written when a live scan closes, so after a monthly
        expiry it still names the contract that has just expired. The dump always
        carries the next month.
        """
        from ..live_scan.universe import load_equity_future_rows, select_front_futures

        internal = normalize_symbol(symbol)
        contracts = select_front_futures(load_equity_future_rows(), {internal}, date.fromisoformat(session))
        contract = contracts.get(internal)
        return (contract.instrument_key, contract.expiry) if contract else None

    @staticmethod
    def _index_futures_from_dump(symbol: str, session: str) -> list[tuple[str, str]]:
        """Every listed future of an NSE index on or after ``session``, nearest first, from the instrument dump."""
        from ..live_scan.universe import load_equity_future_rows, select_index_futures

        internal = normalize_symbol(symbol)
        months = select_index_futures(load_equity_future_rows(), {internal}, date.fromisoformat(session)).get(internal, [])
        return [(contract.instrument_key, contract.expiry) for contract in months]

    async def _month(self, key: str, expiry: str, session: str) -> dict[str, Any]:
        """One futures month: its previous session's close and open interest, and the session's 1-minute candles."""
        last = await self._last_daily(key, session)
        if market_parts(time.time() * 1000)[0] == session:
            minute = await self._call(get_intra_day_candles, key, "minutes", 1)
        else:
            minute = await self._call(get_historical_candles, key, "minutes", "1", session, session)
        return {
            "date": expiry,
            "prevClose": last["close"] if last else None,
            "prevOi": last["oi"] if last else None,
            "candles": parse_candles(minute),
        }

    async def futures(self, u: dict[str, Any], session: str) -> list[dict[str, Any]]:
        if u.get("kind") == "index":
            try:
                listed = await asyncio.to_thread(self._index_futures_from_dump, u["symbol"], session)
            except Exception:
                listed = []
            return list(await asyncio.gather(*(self._month(key, expiry, session) for key, expiry in listed)))
        found = self._front_future(u["symbol"], session)
        if not found:
            try:
                found = await asyncio.to_thread(self._front_future_from_dump, u["symbol"], session)
            except Exception:
                found = None
        if not found:
            return []
        key, expiry = found
        return [await self._month(key, expiry, session)]

