"""In-memory failed-login limiter.

Checked *before* password verification so an attacker cannot use /auth/login
both to brute-force credentials and to burn CPU on PBKDF2 (260k iterations per
attempt). State is process-local, which matches the single-process uvicorn
deployment started by scripts/svc.sh; it resets on API restart.

Two independent buckets are tracked:
* (client_ip, username) — stops guessing one account from one client.
* client_ip            — stops spraying many usernames from one client.

Note: behind a reverse proxy every request shares the proxy's IP, so the
per-IP bucket then acts as a global limit; the per-account bucket still works.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Deque, Dict, Hashable

WINDOW_SECONDS = 15 * 60
MAX_FAILURES_PER_ACCOUNT = 5
MAX_FAILURES_PER_IP = 20
# Hard cap on tracked keys so a flood of random usernames cannot grow memory
# without bound. Oldest keys are evicted first.
MAX_TRACKED_KEYS = 10_000


@dataclass(frozen=True)
class LimitDecision:
    allowed: bool
    retry_after_seconds: int = 0


class LoginRateLimiter:
    def __init__(
        self,
        *,
        window_seconds: int = WINDOW_SECONDS,
        max_failures_per_account: int = MAX_FAILURES_PER_ACCOUNT,
        max_failures_per_ip: int = MAX_FAILURES_PER_IP,
        max_tracked_keys: int = MAX_TRACKED_KEYS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._window = window_seconds
        self._max_account = max_failures_per_account
        self._max_ip = max_failures_per_ip
        self._max_keys = max_tracked_keys
        self._clock = clock
        self._failures: Dict[Hashable, Deque[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _keys(client_ip: str, username: str) -> tuple[Hashable, Hashable]:
        normalized = (username or "").strip().lower()
        return ("acct", client_ip, normalized), ("ip", client_ip)

    def _prune(self, key: Hashable, now: float) -> Deque[float]:
        bucket = self._failures.get(key)
        if bucket is None:
            return deque()
        cutoff = now - self._window
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            self._failures.pop(key, None)
        return bucket

    def _retry_after(self, bucket: Deque[float], limit: int, now: float) -> int:
        if len(bucket) < limit:
            return 0
        # The oldest failure that still counts toward the limit must expire.
        oldest_counted = bucket[len(bucket) - limit]
        return max(1, math.ceil(oldest_counted + self._window - now))

    def check(self, client_ip: str, username: str) -> LimitDecision:
        now = self._clock()
        acct_key, ip_key = self._keys(client_ip, username)
        with self._lock:
            retry = max(
                self._retry_after(self._prune(acct_key, now), self._max_account, now),
                self._retry_after(self._prune(ip_key, now), self._max_ip, now),
            )
        if retry:
            return LimitDecision(allowed=False, retry_after_seconds=retry)
        return LimitDecision(allowed=True)

    def record_failure(self, client_ip: str, username: str) -> None:
        now = self._clock()
        with self._lock:
            for key in self._keys(client_ip, username):
                bucket = self._failures.pop(key, None)
                if bucket is None:
                    bucket = deque()
                bucket.append(now)
                # Re-insert so dict order tracks most recent activity.
                self._failures[key] = bucket
            while len(self._failures) > self._max_keys:
                self._failures.pop(next(iter(self._failures)))

    def record_success(self, client_ip: str, username: str) -> None:
        acct_key, _ip_key = self._keys(client_ip, username)
        with self._lock:
            # Only clear the account bucket; a success on one account must not
            # reset an IP that is spraying other usernames.
            self._failures.pop(acct_key, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()


login_rate_limiter = LoginRateLimiter()
