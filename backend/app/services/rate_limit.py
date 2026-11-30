"""Small in-memory sliding-window rate limiter.

Counts live in this process. Render runs one instance of this service, so the limits are
exact; if the service is ever scaled to several instances each one counts separately and
the effective limit is multiplied by the instance count (move to Redis at that point).
"""
import math
import os
import threading
import time
from collections import deque

from fastapi import HTTPException, Request

MAX_TRACKED_KEYS = 20000


def enabled() -> bool:
    return os.getenv("RATE_LIMIT_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}


def client_ip(request: Request) -> str:
    """Caller address as seen by Render's proxy.

    Render appends the real client address to X-Forwarded-For, so the entry counted from the
    right (one hop by default) is trustworthy; entries to its left are supplied by the caller.
    """
    try:
        hops = max(1, int(os.getenv("TRUSTED_PROXY_HOPS", "1")))
    except ValueError:
        hops = 1
    parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if len(parts) >= hops:
        return parts[-hops]
    return request.client.host if request.client else "unknown"


class SlidingWindow:
    def __init__(self):
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def reset(self):
        with self._lock:
            self._hits.clear()

    def _trim(self, bucket: deque, now: float, window: float):
        while bucket and now - bucket[0] >= window:
            bucket.popleft()

    def blocked_for(self, key: str, limit: int, window: float) -> int:
        """Seconds until another attempt is allowed, or 0. Does not record anything."""
        now = time.monotonic()
        with self._lock:
            bucket = self._hits.get(key)
            if not bucket:
                return 0
            self._trim(bucket, now, window)
            if len(bucket) < limit:
                return 0
            return max(1, math.ceil(window - (now - bucket[0])))

    def record(self, key: str, window: float):
        now = time.monotonic()
        with self._lock:
            if len(self._hits) >= MAX_TRACKED_KEYS and key not in self._hits:
                for stale in [k for k, b in self._hits.items() if not b or now - b[-1] >= window]:
                    self._hits.pop(stale, None)
                if len(self._hits) >= MAX_TRACKED_KEYS:
                    self._hits.pop(next(iter(self._hits)), None)
            bucket = self._hits.setdefault(key, deque())
            self._trim(bucket, now, window)
            bucket.append(now)

    def clear(self, key: str):
        with self._lock:
            self._hits.pop(key, None)


limiter = SlidingWindow()


def _too_many(wait: int) -> HTTPException:
    minutes = math.ceil(wait / 60)
    when = "in a few seconds" if wait < 60 else f"in about {minutes} minute{'s' if minutes != 1 else ''}"
    return HTTPException(
        status_code=429,
        detail=f"Too many attempts. Please try again {when}.",
        headers={"Retry-After": str(wait)},
    )


def enforce(scope: str, identity: str, limit: int, window: float, *, count: bool = True):
    """Reject with 429 when `identity` has used up `limit` attempts in `window` seconds."""
    if not enabled() or not identity:
        return
    key = f"{scope}:{identity}"
    wait = limiter.blocked_for(key, limit, window)
    if wait:
        raise _too_many(wait)
    if count:
        limiter.record(key, window)


def by_ip(scope: str, limit: int, window: float):
    """FastAPI dependency: limit each caller address."""
    def dependency(request: Request):
        enforce(scope, client_ip(request), limit, window)
    return dependency


def record_failure(scope: str, identity: str, window: float):
    if enabled() and identity:
        limiter.record(f"{scope}:{identity}", window)


def clear(scope: str, identity: str):
    limiter.clear(f"{scope}:{identity}")
