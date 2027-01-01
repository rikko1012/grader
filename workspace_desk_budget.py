"""Per-process, nonblocking wire limits for the two live desk readers.

One instance per exchange, shared by every league, page and endpoint. Count
attempts at transport dispatch, including failures. There is one production
worker per exchange. No queue sleeps or held HTTP connections under the lock.
"""
from collections import deque
import math
import threading

import feedgate


STOP = frozenset((401, 403, 429, 503))


def retry_delay(value, now):
    """Keep valid delta-seconds or HTTP dates. Malformed or impossible
    headers must not disable the exchange forever or overflow a JS clock.
    """
    if value is None or value == "":
        return 0
    if type(value) not in (str, int, float) or isinstance(value, str) and len(value) > 128:
        return 300
    try:
        wait = float(value)
    except ValueError:
        wait = feedgate.retry_after_s(value, now)
    except OverflowError:
        return 300
    if wait is None or not math.isfinite(wait) or not 0 <= wait <= 366 * 86400:
        return 300
    return wait


def delay(response, now):
    code = getattr(response, "status_code", None)
    header = (getattr(response, "headers", {}) or {}).get("Retry-After")
    floor = 300 if code in (401, 403) else 60 if code in (429, 503) else 0
    return max(floor, retry_delay(header, now))


class Busy(RuntimeError):
    """No transport was called. A local capacity limit is not a provider refusal."""


class Exchange:
    def __init__(self, per_minute):
        self._recent = deque(maxlen=per_minute)
        self._lock = threading.Lock()
        self.until = 0

    def _next(self, t, hourly):
        allowed = self.until
        for window, seconds in ((self._recent, 60), (hourly, 3600)):
            if window is None:
                continue
            while window and t - window[0] >= seconds:
                window.popleft()
            if len(window) == window.maxlen:
                allowed = max(allowed, window[0] + seconds)
            elif window and t < window[-1]:
                allowed = max(allowed, window[-1])  # clock regression
        if hourly:
            allowed = max(allowed, hourly[-1] + 2)
        return allowed

    def next_attempt(self, t, *, hourly=None, burst=None):
        """Report the real transport window, optionally pacing a shared reader.

        Only demand scheduling uses the burst allowance. Spread any remaining
        capacity to the end of the rolling hour instead of opening the entire
        window to a stream of new offsets. Dispatch still rechecks both limits.
        """
        with self._lock:
            at = self._next(t, hourly)
            if hourly and burst is not None and len(hourly) >= burst:
                n = hourly.maxlen - burst + 1
                at = max(at, hourly[0] + (len(hourly) - burst + 1) * 3600 / n)
            return at

    def reserve(self, t, *, hourly=None, check_only=False):
        """Charge all rolling windows atomically, immediately before dispatch."""
        with self._lock:
            if not math.isfinite(t) or self._next(t, hourly) > t:
                raise Busy("Exchange resting")
            if not check_only:
                self._recent.append(t)
                if hourly is not None:
                    hourly.append(t)

    def observe(self, response, t):
        if getattr(response, "status_code", None) in STOP:
            self.hold(t + delay(response, t))

    def hold(self, until):
        with self._lock:
            self.until = max(self.until, until)
