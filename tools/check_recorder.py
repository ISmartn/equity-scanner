"""Round-trip check: record fixture quotes, replay them, and compare with ranking the same quotes directly.

Run from the repo root:  backend/.venv/bin/python tools/check_recorder.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "tests"))

from test_momentum_rr import _epoch, _quote  # noqa: E402
from app.services.live_scan.momentum_config import MomentumConfig  # noqa: E402
from app.services.live_scan.momentum_recorder import QuoteRecorder, replay  # noqa: E402
from app.services.live_scan.momentum_rr import rank_momentum_rr  # noqa: E402


def _quotes(now: float) -> list[dict]:
    # Two F&O names plus cash-only and index quotes in the same sector, which only feed the market medians.
    market = [
        {"symbol": f"CASH{i}", "kind": "equity", "segment": "cash", "sector": "Power",
         "ltp": 1000.0 + 4 * i, "prev_close": 1000.0, "bars": (), "minute_history": [1, 2, 3]}
        for i in range(3)
    ]
    market.append({"symbol": "NIFTY", "kind": "index", "segment": "index", "sector": None,
                   "ltp": 22000.0, "prev_close": 21950.0})
    return [_quote(last_tick_at=now - 1), _quote(symbol="BETA", last_tick_at=now - 1, ltp=1012.4), *market]


def main() -> int:
    t1, t2 = _epoch(10, 30), _epoch(10, 31)
    with tempfile.TemporaryDirectory() as tmp:
        recorder = QuoteRecorder(Path(tmp), every_sec=60.0)
        assert recorder.maybe_record(_quotes(t1), 0.4, t1)
        assert not recorder.maybe_record(_quotes(t1 + 30), 0.4, t1 + 30)  # inside the minute: skipped
        assert recorder.maybe_record(_quotes(t2), 0.41, t2)
        recorder.close()
        path = next(Path(tmp).glob("*.jsonl.gz"))

        default_cfg = MomentumConfig()
        direct = {}
        for t, progress in ((t1, 0.4), (t2, 0.41)):
            rows = rank_momentum_rr(_quotes(t), progress=progress, now=t, config=default_cfg)
            direct[t] = [(r["symbol"], r["status"], r["score"]) for r in rows]

        replayed = replay(path, overrides=None)
        assert len(replayed) == 2, replayed
        for minute in replayed:
            got = [(r["symbol"], r["status"], r["score"]) for r in minute["rows"]]
            assert got == direct[minute["t"]], (got, direct[minute["t"]])
        print("round trip ok: rows and scores match the direct ranking")

        # A stricter threshold must remove the qualified names.
        strict = replay(path, overrides={"min_score": 99.0})
        assert all(not minute["qualified"] for minute in strict), strict
        print("override ok: min_score 99 qualifies no names")

        print("qualified at default config:", replayed[-1]["qualified"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
