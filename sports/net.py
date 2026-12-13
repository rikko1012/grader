"""Polite HTTP for every sports source: honest user agent (browser headers only where a source needs them, as the CS2 /
LoL board readers do), a minimum gap between requests to the same host shared by every caller in the process, and a
short retry on 429 / 5xx / connection errors. Same idea as lol/net.py, kept separate (the isolation rule)."""
import random
import threading
import time
from urllib.parse import urlsplit

import requests

from . import config

# The two production aliases share one request budget across upgrades and rollback.
KALSHI_HOST = "external-api.kalshi.com"
KALSHI_PREVIOUS = "api.elections.kalshi.com"


def _bucket(host):
    return KALSHI_HOST if host == KALSHI_PREVIOUS else host


_GAPS = {"site.web.api.espn.com": 0.5, "site.api.espn.com": 0.5,      # ESPN: unofficial, so at most 2 / second
         "sports.core.api.espn.com": 0.5, "api.weather.gov": 1.0,
         "guest.api.arcadia.pinnacle.com": 1.0,                       # Pinnacle guest API: 1 / second
         "partner-api.prizepicks.com": 2.0, "api.underdogfantasy.com": 1.0,
         "api.the-odds-api.com": 1.0, KALSHI_HOST: 2.0, "eu-offering-api.kambicdn.com": 1.0,
         "gamma-api.polymarket.com": 1.0,
         "api.oddspapi.io": 2.0}                                      # the CS2 module's own spacing; endpoint cooldowns <= 2 s
_LAST = {}
_LOCK = threading.Lock()
DEFAULT_GAP = 0.5
RETRY_STATUS = {429, 500, 502, 503, 504}


MAX_SLEEP_S = 60            # longest Retry-After slept inside one call; a longer one is a hold, never shortened
_HOLD = {}                  # host -> epoch seconds before which no request is sent (a source's Retry-After)
_N429 = {}                  # host -> HTTP 429 answers received by this process (counted only; changes nothing)


def count_429(host):
    """HTTP 429 answers `host` has sent this process so far (including ones a retry then got past). Read-only: callers
    take a before/after difference to report rate limits to the shared request-holds store (ppsoccer-1119)."""
    with _LOCK:
        return _N429.get(_bucket(host), 0)


class HttpError(RuntimeError):
    def __init__(self, status, url, body="", not_before=None, held=False):
        host = urlsplit(url).netloc
        super().__init__(f"HTTP {status} from {host}" if not held else
                         f"{host} asked us to wait until {_iso(not_before)}; no request sent")
        self.status, self.url, self.body = status, url, body
        self.not_before = not_before          # epoch seconds (Retry-After), None when the source gave none
        self.held = held

    @property
    def not_before_iso(self):
        return _iso(self.not_before) if self.not_before else None


def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch)) if epoch else None


def retry_after_s(value):
    """Retry-After header -> seconds (delta-seconds or an HTTP date), None when absent / unreadable."""
    if not value:
        return None
    v = str(value).strip()
    if v.isdigit():
        return int(v)
    try:
        from email.utils import parsedate_to_datetime
        return max(0.0, parsedate_to_datetime(v).timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def hold(host, until):
    """No request to `host` before epoch `until` (kept if a later hold already exists)."""
    with _LOCK:
        host = _bucket(host)
        _HOLD[host] = max(_HOLD.get(host, 0.0), float(until))


def holds():
    """{host: epoch} of holds still in force - what a worker persists so a restart honours them too."""
    now = time.time()
    with _LOCK:
        return {h: t for h, t in _HOLD.items() if t > now}


def _wait(host):
    gap = _GAPS.get(host, DEFAULT_GAP)
    with _LOCK:
        now = time.monotonic()
        at = max(now, _LAST.get(host, 0.0) + gap)
        _LAST[host] = at                      # reserve the slot before sleeping: fair turns between threads
    if at > now:
        time.sleep(at - now)


_session = threading.local()


def session():
    s = getattr(_session, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": config.USER_AGENT, "Accept": "application/json"})
        _session.s = s
    return s


def backoff(attempt, base=3.0, cap=30.0):
    """Exponential backoff with jitter: uniform(0.5, 1.5) x base x 2^attempt, capped (integration fix: the data branch
    slept a fixed 3 s / 6 s, so parallel workers retried in lock-step)."""
    return min(cap, base * (2 ** attempt)) * random.uniform(0.5, 1.5)


def get(url, params=None, headers=None, timeout=30, tries=3, ok=(200,), max_bytes=None):
    """GET with pacing and retries -> Response for a status in `ok`; raises HttpError otherwise. A 429 / 5xx / dropped
    connection is retried with a growing, jittered pause (backoff()). A Retry-After is obeyed in full: it becomes a
    hold (hold()); a hold that fits the call's MAX_SLEEP_S wait budget is waited out, a longer one fails the call at
    once with not_before set - the caller records it and skips the source until then, never retrying early. The hold
    is re-checked right before EVERY send (after pacing, after backoff, on every retry), so no request goes out while
    any hold - including one another request set meanwhile - is in force."""
    if not max_bytes:
        return _request(url, params, headers, timeout, tries, ok,
                        lambda: session().get(url, params=params, headers=headers, timeout=timeout))
    # sg-stability 2026-11-20: max_bytes (opt-in; every existing caller passes none) - the body is read in chunks and an
    # answer over the limit fails with ValueError('response too large') before it is held whole, so one huge reply can
    # never push a capped job past its memory cap between two samples
    r = _request(url, params, headers, timeout, tries, ok,
                 lambda: session().get(url, params=params, headers=headers, timeout=timeout, stream=True))
    try:
        declared = int(r.headers.get("Content-Length") or 0)
    except (TypeError, ValueError):
        declared = 0
    if declared > max_bytes:
        r.close()
        raise ValueError("response too large")
    buf, n = [], 0
    for chunk in r.iter_content(65536):
        n += len(chunk)
        if n > max_bytes:
            r.close()
            raise ValueError("response too large")
        buf.append(chunk)
    r._content = b"".join(buf)
    return r


def _clear_to_send(host, url, budget):
    """Return only when no hold is in force on `host`. A remaining hold is waited out if it fits the call's wait budget
    (budget[0] seconds, shared by every wait in the call), else the call fails with held=True and nothing is sent.
    Re-read after every sleep: another request may have extended the hold meanwhile."""
    while True:
        with _LOCK:
            nb = _HOLD.get(host)
        remaining = (nb - time.time()) if nb else 0.0
        if remaining <= 0:
            return
        if remaining > budget[0]:
            raise HttpError(429, url, "", not_before=nb, held=True)
        time.sleep(remaining)
        budget[0] -= remaining


def get_stream(url, params=None, headers=None, timeout=30, tries=3, ok=(200,)):
    """GET like get(), but the body is NOT read: -> the open Response (stream=True) for a status in `ok`. The caller
    iterates r.iter_content() and closes it. Pacing, holds, retries and the 429 count are get()'s own (soccer-board-1125:
    a body too large to hold whole is parsed from the chunks, sports/jsonstream.py)."""
    return _request(url, params, headers, timeout, tries, ok,
                    lambda: session().get(url, params=params, headers=headers, timeout=timeout, stream=True))


def _body(r):
    """The first 300 characters of an error answer, or '' when it cannot be read (a streamed answer whose connection
    dropped): a 429 must always surface as HttpError(429), never as a connection error (soccer-board-1125)."""
    try:
        return r.text[:300]
    except (requests.RequestException, OSError, ValueError):
        return ""


def _request(url, params, headers, timeout, tries, ok, send):
    host = _bucket(urlsplit(url).netloc)
    gate = None
    if host == KALSHI_HOST:
        from . import kalshi_pace
        if kalshi_pace.enabled():
            gate = kalshi_pace
    budget = [MAX_SLEEP_S]                   # the most this call ever sleeps for holds (a source's Retry-After)
    last = None
    for attempt in range(tries):
        if gate is None:
            _wait(host)
            _clear_to_send(host, url, budget)
        else:
            # The cross-process reservation includes pacing and a final hold check.
            gate.before(url)
        try:
            r = send()
        except (requests.ConnectionError, requests.Timeout) as e:
            last = e
        else:
            if r.status_code == 429:
                with _LOCK:
                    _N429[host] = _N429.get(host, 0) + 1
            if gate and r.status_code in (429, 503):
                ra = retry_after_s(r.headers.get("Retry-After"))
                if r.status_code == 429 or ra is not None:
                    until = gate.limited(ra, r.status_code)
                    if r.status_code not in ok:
                        raise HttpError(r.status_code, url, _body(r), not_before=until)
            if r.status_code in ok:
                return r
            if r.status_code not in RETRY_STATUS:
                raise HttpError(r.status_code, url, _body(r))
            ra = retry_after_s(r.headers.get("Retry-After")) if r.status_code in (429, 503) else None
            if ra is not None:
                until = time.time() + ra
                hold(host, until)
                if ra <= budget[0] and attempt + 1 < tries:
                    continue                 # the next attempt's _clear_to_send waits out the full hold
                raise HttpError(r.status_code, url, _body(r), not_before=until)
            last = HttpError(r.status_code, url, _body(r))
        if attempt + 1 < tries:
            time.sleep(backoff(attempt))
    if isinstance(last, HttpError):
        raise last
    raise HttpError(None, url, str(last))


def get_json(url, params=None, headers=None, **kw):
    return get(url, params=params, headers=headers, **kw).json()


class PageError(ValueError):
    """A page answered (200) but its document could not be read (R7 review, 2026-12-04): a changed page layout, a 200
    challenge / interstitial page, a wrong document. `reason` is a short fixed code (no-data, bad-json, id-mismatch,
    no-fixtures, too-large, shape); a ValueError subclass, so every caller that caught the bare ValueError still does."""
    def __init__(self, url, reason):
        super().__init__(f"page {reason} from {urlsplit(url or '').netloc}")
        self.url, self.reason = url, reason


def _url_class(url):
    import re
    parts = urlsplit(url or '')
    return (parts.netloc + re.sub(r'\d+', '{id}', parts.path or ''))[:80]


def error_label(e):
    """Ops label of a failed source read (R7, 2026-12-04): a bare 'HttpError' never said which request failed or how.
    HttpError -> 'HttpError:<status>:<host><path>' with digit runs in the path as {id} and no query (bounded, no ids or
    parameters logged); status 'held' for a Retry-After hold (nothing sent), 'conn' for a dropped connection / timeout.
    PageError -> 'PageError:<reason>:<host><path>' (a page that answered but could not be read).
    Any other exception -> its type name, as before."""
    if isinstance(e, PageError):
        return f"PageError:{e.reason}:{_url_class(e.url)}"
    if not isinstance(e, HttpError):
        return type(e).__name__
    status = 'held' if e.held else ('conn' if e.status is None else str(e.status))
    return f"HttpError:{status}:{_url_class(e.url)}"
