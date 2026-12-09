"""Process-local rate limiting and timing-safe operator authentication helpers."""

from __future__ import annotations

from collections import defaultdict, deque
import hmac
from threading import Lock
import time


class InMemoryRateLimiter:
    """Thread-safe process-local sliding-window rate limiter.

    NOTE: This limiter tracks request timestamps in process memory (single FastAPI worker).
    Multi-worker or multi-instance production deployments require a shared external store
    (for example Redis) to enforce limits globally across workers.
    """

    def __init__(self) -> None:
        self._buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def reset(self) -> None:
        """Clear all tracked rate-limit buckets (used by isolated tests)."""
        with self._lock:
            self._buckets.clear()

    def check(
        self,
        *,
        client_ip: str,
        bucket: str,
        limit: int,
        window_seconds: int = 60,
    ) -> tuple[bool, int]:
        """Record a hit and return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (client_ip or "unknown", bucket)

        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(dq[0] + window_seconds - now) + 1)
                return False, retry_after
            dq.append(now)
            return True, 0


def classify_rate_bucket(method: str, path: str) -> tuple[str, int]:
    """Return (bucket_name, max_requests_per_60s) calibrated to endpoint sensitivity."""
    upper = method.upper()
    if upper in ("POST", "PUT", "PATCH", "DELETE"):
        return "mutation", 30
    if path.endswith("/reports/export") or path.endswith("/reports/summary"):
        return "report_export", 20
    return "read", 300


def verify_operator_token(
    *,
    expected_key: str,
    authorization_header: str | None,
    operator_header: str | None,
) -> bool:
    """Validate Bearer or X-Operator-Key header using constant-time comparison."""
    presented: str | None = None
    if authorization_header and authorization_header.lower().startswith("bearer "):
        presented = authorization_header[7:].strip()
    elif operator_header:
        presented = operator_header.strip()
    if not presented:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), expected_key.encode("utf-8"))
