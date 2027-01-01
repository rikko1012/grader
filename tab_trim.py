"""g10-0101 (SCOUT_TAB_TRIM_0101, default on; "0" = one ended row ends the whole last good copy, as before): when a tab cannot be
refreshed, its last good answer goes out without the rows past their own end. No clock is extended and no number changes.
Live 2027-01-01 18:20-18:40Z: 50 refusals although a copy was there, because one row of 850 ended within 79 s."""
import os
import threading


def on():
    return os.environ.get("SCOUT_TAB_TRIM_0101", "1").strip().lower() not in ("0", "false", "off", "no")


class Copy:
    """One last good body. Parsed again only when a further row ends, once for all readers.
    fn(body, now) -> (body without the ended rows, when the next one ends) or None; first = when the first row ends."""
    __slots__ = ("fn", "first", "lock", "body", "until")

    def __init__(self, fn, first):
        self.fn, self.first, self.lock, self.body, self.until = fn, first, threading.Lock(), None, 0.0

    def get(self, whole, now):
        if now < self.first:
            return whole
        with self.lock:
            if now >= self.until:
                got = self.fn(whole, now)
                self.body, self.until = got if got else (None, float("inf"))
            return self.body
