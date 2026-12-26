"""Give changed CS2 offers priority over periodic support work.

No reads of a provider and no model or offer decisions here. At most one
support task, no retired slate queued, no web request tied to its runtime.
"""
from collections import deque
import os
import threading
import time
import traceback


def enabled():
    return os.environ.get("SCOUT_CS2_QUOTE_PRIORITY", "0").strip() == "1"


class Cycle:
    def __init__(self):
        self._busy = threading.Lock()
        self._lock = threading.Lock()
        self._history = deque(maxlen=30)
        self._current = {}
        self._coalesced = self._failed = self._early = 0

    def phase(self, stage, *, support=False):
        now = time.monotonic()
        with self._lock:
            old = self._current.pop(support, None)
            if old:
                self._history.append((old[0], round(max(0, now-old[1]), 3)))
            if stage:
                self._current[support] = stage, now

    def status(self):
        # Private operational receipts only. No player, event, error or raw quote.
        now = time.monotonic()
        with self._lock:
            return {"enabled":enabled(), "recent":list(self._history),
                    "active":{k:round(max(0, now-t),3) for k,t in self._current.values()},
                    "joined":self._coalesced, "failures":self._failed, "early":self._early}

    def support(self, job):
        if not enabled():
            return job()
        if not self._busy.acquire(blocking=False):
            with self._lock:
                self._coalesced += 1
            return

        def run():
            try:
                self.phase("maintenance", support=True)
                job()
            except Exception:
                with self._lock:
                    self._failed += 1
                traceback.print_exc()
            finally:
                self.phase(None, support=True)
                self._busy.release()
        try:
            threading.Thread(target=run, name="cs2-board-upkeep", daemon=True).start()
        except Exception:
            self._busy.release()
            with self._lock:
                self._failed += 1
            traceback.print_exc()

    def idle(self, seconds, sleep, due):
        self.phase("idle")
        if not enabled():
            sleep(seconds)
            return
        while seconds > 0:
            step = min(5, seconds)
            sleep(step)
            seconds -= step
            if seconds > 0:
                try:
                    if due():
                        with self._lock:
                            self._early += 1
                        break
                except Exception:
                    # Checking an optional cache cannot kill the board loop.
                    with self._lock:
                        self._failed += 1
                    sleep(seconds)
                    break


cycle = Cycle()
