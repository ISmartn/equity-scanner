"""The Upstox access tokens REST calls are shared across.

``UPSTOX_KEYS`` (1 or 2) picks how many of ``UPSTOX_ACCESS_TOKEN`` and
``UPSTOX_ACCESS_TOKEN_1`` are used. Each call takes the key that can go
soonest, and each key is held to ``UPSTOX_MAX_PER_SECOND``. Upstox limits each
account, so a second key only adds capacity when it comes from a second login.

The pool is guarded by a thread lock, not an asyncio lock, so callers on any
event loop or worker thread share the same per-key limit.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from ..config import get_upstox_max_per_second, get_upstox_tokens


@dataclass
class _Key:
    token: str
    next_slot: float = 0.0


class UpstoxKeyPool:
    def __init__(self, tokens: list[str], per_second: int) -> None:
        self._keys = [_Key(token) for token in tokens]
        self._gap = 1.0 / per_second
        self._lock = threading.Lock()
        self._turn = 0

    def __len__(self) -> int:
        return len(self._keys)

    def owns(self, token: str) -> bool:
        return any(key.token == token for key in self._keys)

    def reserve(self, exclude: str | None = None) -> tuple[str, float]:
        """(token, seconds to wait before using it). The key free soonest wins; ties take turns."""
        with self._lock:
            candidates = [key for key in self._keys if key.token != exclude] or self._keys
            start = self._turn % len(candidates)
            self._turn += 1
            now = time.monotonic()
            key = min(candidates[start:] + candidates[:start], key=lambda k: max(now, k.next_slot))
            slot = max(now, key.next_slot)
            key.next_slot = slot + self._gap
            return key.token, slot - now


_pool: UpstoxKeyPool | None = None


def get_key_pool() -> UpstoxKeyPool:
    global _pool
    if _pool is None:
        _pool = UpstoxKeyPool(get_upstox_tokens(), get_upstox_max_per_second())
    return _pool


def upstox_key_count() -> int:
    return max(1, len(get_key_pool()))


def paced_delay(token: str | None, delay_sec: float) -> float:
    """A pause between calls, shortened by the key count when the calls go through the pool."""
    if token and not get_key_pool().owns(token):
        return delay_sec
    return delay_sec / upstox_key_count()
