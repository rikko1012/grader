"""One process-wide slot for expensive background archive reads. No server or worker imports."""
from contextlib import contextmanager
from threading import Lock


_ARCHIVE = Lock()


@contextmanager
def archive_slot():
    """Yield a bool immediately. A busy caller keeps its old snapshot and retries on a later pass."""
    acquired = _ARCHIVE.acquire(blocking=False)
    try:
        yield acquired
    finally:
        if acquired:
            _ARCHIVE.release()
