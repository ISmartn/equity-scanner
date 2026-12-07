"""Record the momentum_rr ranker's inputs each minute, and replay them with other thresholds.

The hub calls ``QuoteRecorder.maybe_record`` from its ranker thread when
``MOMENTUM_RECORD`` is on. ``replay`` re-ranks a recorded file offline with
any config overrides, so a what-if never touches the live feed.

File format: one gzipped JSON object per line, one line per recorded minute:
    {"t": epoch seconds, "progress": float, "quotes": [ranker input dicts]}
Index and cash-only quotes are stored with only the price fields the market
medians read; the ranker ignores the rest of them.
"""

from __future__ import annotations

import gzip
import json
import logging
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Sequence

from .clocks import IST

logger = logging.getLogger(__name__)

_BAR_KEYS = ("bars", "fut_bars")
# Index and cash-only quotes never reach a gate, but the Nifty and sector medians
# read their price fields, so they keep only those fields. Dropping them would
# shift every stock's relative-strength reading.
_MARKET_KEYS = ("symbol", "kind", "segment", "sector", "ltp", "prev_close")


def _plain(value: Any) -> Any:
    """JSON-safe copy: deques and tuples become lists, dict values are converted recursively."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, deque)):
        return [_plain(item) for item in value]
    return value


def _slim(quote: dict[str, Any]) -> dict[str, Any]:
    if quote.get("kind") == "index" or quote.get("segment") == "cash":
        return {key: quote.get(key) for key in _MARKET_KEYS}
    return quote


class QuoteRecorder:
    """Writes one ranker-input line per ``every_sec``. Opens a new file at each IST date change."""

    def __init__(self, directory: Path, every_sec: float = 60.0) -> None:
        self._dir = directory
        self._every = every_sec
        self._last = 0.0
        self._day: str | None = None
        self._file: Any = None

    def maybe_record(self, quotes: Sequence[dict[str, Any]], progress: float, now: float) -> bool:
        if now - self._last < self._every:
            return False
        day = datetime.fromtimestamp(now, IST).date().isoformat()
        if day != self._day:
            self.close()
            self._dir.mkdir(parents=True, exist_ok=True)
            self._file = gzip.open(self._dir / f"{day}.jsonl.gz", "at", encoding="utf-8")
            self._day = day
        line = json.dumps(
            {"t": now, "progress": progress, "quotes": [_plain(_slim(quote)) for quote in quotes]},
            separators=(",", ":"),
        )
        self._file.write(line + "\n")
        self._file.flush()
        self._last = now
        return True

    def close(self) -> None:
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                logger.exception("Momentum quote recorder failed to close its file")
            self._file = None
            self._day = None


def load(path: Path) -> Iterator[tuple[float, float, list[dict[str, Any]]]]:
    """Yields (t, progress, quotes) per recorded minute, with bar tuples rebuilt as MinuteBar."""
    from .state import MinuteBar

    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for raw in handle:
            if not raw.strip():
                continue
            record = json.loads(raw)
            quotes = record["quotes"]
            for quote in quotes:
                for key in _BAR_KEYS:
                    if quote.get(key):
                        quote[key] = [MinuteBar(*bar) for bar in quote[key]]
            yield float(record["t"]), float(record["progress"]), quotes


def replay(path: Path, overrides: dict[str, Any] | None = None, base: Any = None) -> list[dict[str, Any]]:
    """Re-rank every recorded minute with the config plus ``overrides``.

    Returns one dict per minute: ``t``, the qualified symbols, and every row
    (qualified or rejected). ``base`` defaults to the shipped config file.
    """
    from .momentum_config import config_from_dict, load_config
    from .momentum_rr import rank_momentum_rr

    config = config_from_dict(overrides or {}, base or load_config())
    out = []
    for t, progress, quotes in load(path):
        rows = rank_momentum_rr(quotes, progress=progress, now=t, config=config)
        out.append({
            "t": t,
            "qualified": [row["symbol"] for row in rows if row["status"] == "qualified"],
            "rows": rows,
        })
    return out
