"""Single-flight diagnostic refresh; liveness never waits for a database or disk."""
import threading
import time


class HealthSnapshot:
    # esm-1211: refreshes start only when someone reads (lazy), so an old snapshot after a quiet spell is normal: it is flagged
    # 'stale' with its age and keeps its state. A refresh still running after HANG_S, or whose last attempt failed, means the
    # checks could not be computed: their ops state then reads 'fail' (ops 'at' unchanged), never an old 'ok' shown as current.
    STALE_S = 900
    HANG_S = 900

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
                try:
                    threading.Thread(target=self._refresh, args=(collect,),
                                     name='health-diagnostics', daemon=True).start()
                except BaseException:       # audit-1215 #41: no thread ("can't start new thread"): free the slot, retry after ttl
                    self.running = False
                    self.error = 'thread_start_failed'
            age = now - (self.updated or self.created)
            stale = age > self.STALE_S
            hung = self.running and now - self.attempted > self.HANG_S
            data = dict(self.data)
            if (hung or self.error) and isinstance(data.get('ops'), dict):
                data['ops'] = dict(data['ops'], state='fail', snapshot_failed='hung' if hung else 'refresh_error')
            return {**data, 'diagnostics': {
                'pending': self.running,
                'age_s': round(now - self.updated, 1) if self.updated else None,
                'error': self.error,
                'stale': stale,
                'stale_s': self.STALE_S,
                'hung': hung,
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
