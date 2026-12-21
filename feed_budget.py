"""A hard request budget for one outbound feed (feeds-noblock-1221, owner 2026-12-21: "These are open feeds, we should never
get blocks").

Rolling hour + per-poll cap. Every request counts, a 304 too (a conditional GET is still a request the provider sees). The
send times of the last hour are kept in a small private file (data_dir/.cache/feed-budget-<id>.json: epoch seconds only, no
URL, header, body or account data) so a restart or deploy cannot reset the budget and burst.

Pure bookkeeping: no network, no thread. Callers ask take() BEFORE each request and skip the request when it says no."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

HOUR = 3600.0
MAX_KEEP = 5000


def path(data_dir, pid):
    return Path(data_dir) / ".cache" / f"feed-budget-{pid}.json"


class Budget:
    def __init__(self, per_hour, per_poll, sent=()):
        self.per_hour, self.per_poll = int(per_hour), int(per_poll)
        self.sent = sorted(float(t) for t in sent)[-MAX_KEEP:]
        self.poll_used, self.poll_cap = 0, self.per_poll
        self.denied = 0

    def _trim(self, now):
        cut = now - HOUR
        i = 0
        while i < len(self.sent) and self.sent[i] <= cut:
            i += 1
        if i:
            del self.sent[:i]

    def used_hour(self, now):
        self._trim(now)
        return len(self.sent)

    def count_hour(self, now):
        """used_hour without trimming: safe to call from another thread (health), never changes the budget."""
        cut = now - HOUR
        return sum(1 for t in list(self.sent) if t > cut)

    def start_poll(self, cap=None):
        """A new poll: the per-poll count restarts; cap (<= per_poll) is a ramp-up limit after a hold or restart."""
        self.poll_used = 0
        self.poll_cap = self.per_poll if cap is None else max(0, min(self.per_poll, int(cap)))
        self.denied = 0

    def left(self, now):
        return max(0, min(self.poll_cap - self.poll_used, self.per_hour - self.used_hour(now)))

    def take(self, now):
        """True = one request may be sent now (and is counted). False = skip it; nothing is counted."""
        if self.left(now) <= 0:
            self.denied += 1
            return False
        self.sent.append(float(now))
        self.poll_used += 1
        return True


def load(data_dir, pid, now):
    """The send times of the last hour, [] when there is no file or it is unreadable (never raises)."""
    try:
        doc = json.loads(path(data_dir, pid).read_text(encoding="utf-8"))
        sent = doc.get("sent") if isinstance(doc, dict) else None
        if not isinstance(sent, list):
            return []
        return [float(t) for t in sent[-MAX_KEEP:] if type(t) in (int, float) and now - HOUR < t <= now + 60]
    except (OSError, ValueError, TypeError):
        return []


def save(data_dir, pid, budget, now):
    budget._trim(now)
    dest = path(data_dir, pid)
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps({"sent": [round(t, 3) for t in budget.sent]}, separators=(",", ":"))
    with tempfile.NamedTemporaryFile("w", dir=dest.parent, prefix=f"budget-{pid}-", delete=False, encoding="utf-8") as tmp:
        try:
            tmp.write(raw)
            tmp.close()
            os.replace(tmp.name, dest)
        finally:
            tmp.close()
            Path(tmp.name).unlink(missing_ok=True)
