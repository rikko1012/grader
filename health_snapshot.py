"""Single-flight diagnostic refresh; liveness never waits for a database or disk."""
import threading
import time


class HealthSnapshot:
    # esm-1211: diagnostics older than this (a refresh hung or kept failing) are flagged stale and their ops state reads 'fail'
    # (its own 'at' unchanged), so the alert document never shows an old 'ok' as current. A slow full refresh runs ~5 min.
    STALE_S = 900

    def __init__(self, ttl=60):
        self.ttl = ttl
        self.created = time.monotonic()
        self.lock = threading.Lock()
        self.data = {}
        self.updated = 0.0
        self.attempted = float('-inf')
        self.running = False
        self.error = None

    def read(self, collect):
        now = time.monotonic()
        with self.lock:
            if not self.running and now - self.attempted >= self.ttl:
                self.running = True
                self.attempted = now
                threading.Thread(target=self._refresh, args=(collect,),
                                 name='health-diagnostics', daemon=True).start()
            age = now - (self.updated or self.created)
            stale = age > self.STALE_S
            data = dict(self.data)
            if stale and isinstance(data.get('ops'), dict):
                data['ops'] = dict(data['ops'], state='fail', snapshot_stale=True)
            return {**data, 'diagnostics': {
                'pending': self.running,
                'age_s': round(now - self.updated, 1) if self.updated else None,
                'error': self.error,
                'stale': stale,
                'stale_s': self.STALE_S,
            }}

    def _refresh(self, collect):
        try:
            data = collect()
            with self.lock:
                self.data = data
                self.updated = time.monotonic()
                self.error = None
        except Exception as exc:
            with self.lock:
                self.error = type(exc).__name__
        finally:
            with self.lock:
                self.running = False
