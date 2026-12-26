"""Web provider worker only. Preserve a confirmed board withdrawal across restarts."""
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile


DAY = 86400
MAX_UTC = 253402300799
NOTICE = "EPICK board withdrawn (HTTP 410)"

# One pre-checkpoint production withdrawal. The 2026-12-26 09:50:50 UTC
# coverage capture named 2026-12-27 09:49:58 UTC as backoff_until. The
# display truncates fractions of a second, so finish that second first.
_PRIOR_BOARD = "84eb56d0bac064ccb997c88f7c2819dce8541b4b7991ab6f98ae4887d5e8786b"
_PRIOR_SEEN = 1798278650.270314
_PRIOR_RELEASE = 1798364999


def path(directory):
    return Path(directory) / ".cache" / "epick-withdrawn-v1.hold"


def _source(feed):
    return hashlib.sha256(feed["board_url"].encode()).hexdigest()


def _stamp(v):
    return type(v) in (int, float) and 0 < v <= MAX_UTC and math.isfinite(v)


def _withhold(st, retry):
    st.update(withdrawn=True, offers=[], extra_rows={}, extra_status="withdrawn",
              etag=None, parsed_at=None, next_at=retry, backoff_until=retry, last_error=NOTICE)


def restore(directory, st, feed, now):
    """Restore timing only, before slow siblings and before the first direct poll."""
    if st.get("resume_checked") or st.get("attempt_at") is not None:
        return
    st["resume_checked"] = True
    if _PRIOR_SEEN <= now < _PRIOR_RELEASE and _source(feed) == _PRIOR_BOARD:
        # Floor only. The normal durable reader below can impose a longer
        # hold. Do not write a synthetic attempt, 410 response or new file.
        _withhold(st, max(st["next_at"], st["backoff_until"], _PRIOR_RELEASE))
        st["resumed_at"] = now
    try:
        with path(directory).open("rb") as stream:
            raw = stream.read(513)
        if len(raw) > 512:
            raise ValueError("oversized checkpoint")
        d = json.loads(raw)
        if d["source"] != _source(feed) or d["version"] != "gone-1":
            return
        tried, retry = d["attempt"], d["retry"]
        if not (_stamp(tried) and tried <= now and _stamp(retry) and retry >= tried + DAY):
            raise ValueError("invalid checkpoint")
        _withhold(st, max(st["next_at"], st["backoff_until"], retry))
        # Keep an expired withdrawal hidden until a successful parse. No
        # synthetic attempt, quote timestamp, ETag or target URL is restored.
        st.update(attempt_at=tried, failures=1, resumed_at=now)
    except FileNotFoundError:
        pass
    except (OSError, TypeError, ValueError, KeyError, OverflowError, RecursionError) as e:
        st["resume_error"] = type(e).__name__


def failed(directory, st, feed, now, err, *, received=None):
    """Unsuccessful recovery, including malformed 200 responses, cannot shorten the hold."""
    if getattr(err, "status", None) != 410 and not st.get("withdrawn"):
        return
    wait = getattr(err, "retry_after", None)
    start = max(now, received or now)
    pause = min(wait, MAX_UTC - start) if _stamp(wait) else 0
    retry = max(st["next_at"], st["backoff_until"], start + DAY, start + pause)
    _withhold(st, retry)
    try:
        dest = path(directory)
        dest.parent.mkdir(exist_ok=True)
        doc = dict(version="gone-1", source=_source(feed), attempt=now, retry=retry)
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix="epick-", delete=False) as tmp:
            try:
                tmp.write(json.dumps(doc, allow_nan=False).encode())
                tmp.close()
                os.replace(tmp.name, dest)
            finally:
                tmp.close()
                Path(tmp.name).unlink(missing_ok=True)
        st.pop("resume_error", None)
    except (OSError, ValueError, TypeError) as e:
        st["resume_error"] = type(e).__name__


def recovered(directory, st):
    if st.pop("withdrawn", None):
        if st.get("extra_status") == "withdrawn":
            st.pop("extra_status")
        try:
            path(directory).unlink(missing_ok=True)
            st.pop("resume_error", None)
        except (OSError, TypeError) as e:
            st["resume_error"] = type(e).__name__
