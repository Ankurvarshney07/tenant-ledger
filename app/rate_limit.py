"""
rate_limit.py — Per-firm in-memory token bucket rate limiter.

Prevents one noisy tenant from starving others.
Interface is simple to swap to Redis (INCR/EXPIRE or Lua token bucket)
when scaling horizontally across multiple worker processes.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Dict, Tuple

from fastapi import HTTPException, status


class FirmRateLimiter:
    """Thread-safe per-firm token bucket."""

    def __init__(self, rate_per_sec: float, capacity: int) -> None:
        self.rate = rate_per_sec
        self.capacity = capacity
        self._lock = threading.Lock()
        # firm_id -> (tokens, last_ts)
        self._buckets: Dict[str, Tuple[float, float]] = {}

    def allow(self, firm_id: str) -> Tuple[bool, int]:
        """Consume 1 token for firm_id. Returns (allowed, remaining_tokens)."""
        if self.capacity <= 0:
            return True, 0
        now = time.monotonic()
        with self._lock:
            tokens, last_ts = self._buckets.get(firm_id, (float(self.capacity), now))
            elapsed = max(0.0, now - last_ts)
            tokens = min(float(self.capacity), tokens + elapsed * self.rate)
            if tokens < 1.0:
                self._buckets[firm_id] = (tokens, now)
                return False, 0
            tokens -= 1.0
            self._buckets[firm_id] = (tokens, now)
            return True, int(tokens)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


# Generous default so normal tests & usage never trip; configurable via env
_RATE = float(os.getenv("FIRM_RATE_LIMIT_PER_SEC", "100"))
_BURST = int(os.getenv("FIRM_RATE_LIMIT_BURST", "200"))

firm_limiter = FirmRateLimiter(rate_per_sec=_RATE, capacity=_BURST)


def check_firm_rate_limit(firm_id: str) -> None:
    allowed, _ = firm_limiter.allow(firm_id)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Firm rate limit exceeded",
            headers={"Retry-After": "1"},
        )
