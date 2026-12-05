"""br-1205: grade from stored BO3.gg copies while BO3.gg refuses this tool (BO3_STALE_ON_REFUSAL, on unless "0").

From ~04:15Z Dec 5 BO3.gg's Cloudflare answers 403 to the grader's honest user agent on every endpoint, so every CS2 board
grade raised and no line got a grade. install() (called once by server.py) wraps the BO3 client from outside - bo3.py and
cs2_scout.py are frozen with the model and stay byte-identical, so the model tag does not change:

- a read BO3.gg refuses is answered from the copy already on disk when it is at most BO3_STALE_MAX_H (default 48) hours old;
- a refused upcoming-schedule list with no copy is an empty list (HLTV's schedule in cs2_scout.run supplies the match);
- otherwise bo3_bridge.Refused;
- after a refusal no request goes out for REFUSAL_BACKOFF_S (then one probe);
- any read inside its normal TTL, and every other error, behaves exactly as before. The user agent stays honest.

Bridge only. Permanent fix: the HLTV-only grader (owner order Dec 5: remove BO3.gg)."""
import hashlib
import json
import os
import time

import bo3
import kvstore

REFUSAL_BACKOFF_S = 300
ACCESS = {"refusals": 0, "stale_served": 0, "empty_schedule": 0, "no_copy": 0, "last_refusal_at": None, "last_ok_at": None,
          "backoff_until": 0.0, "oldest_stale_h": None, "installed": False}


class Refused(Exception):
    """BO3.gg refused this read (403) and no stored copy young enough was there to answer it."""


def on():
    return os.environ.get("BO3_STALE_ON_REFUSAL", "1").strip() != "0"


def max_h():
    try:
        return float(os.environ.get("BO3_STALE_MAX_H", "48"))
    except ValueError:
        return 48.0


def refused(e):
    return isinstance(e, Refused) or "403" in str(e) or "Forbidden" in str(e)


def in_backoff(now=None):
    return on() and (now or time.time()) < ACCESS["backoff_until"]


def status():
    return dict(ACCESS, on=on(), max_h=max_h(), refusing=in_backoff())


def _stored(endpoint, params):
    key = endpoint + "?" + json.dumps(params or {}, sort_keys=True, default=str)
    bucket = "games" if bo3.GAME_ENDPOINT.match(endpoint) else "bo3"
    return kvstore.get(bucket, hashlib.sha1(key.encode()).hexdigest())


def _upcoming(endpoint, params):
    return endpoint == "/matches" and "upcoming" in json.dumps(params or {}, default=str)


def answer(endpoint, params, cause=None, now=None):
    """What a refused read returns: the stored copy within the cap, an empty upcoming list, or Refused."""
    now = now or time.time()
    got = _stored(endpoint, params)
    if got and now - got[0] <= max_h() * 3600:
        ACCESS["stale_served"] += 1
        ACCESS["oldest_stale_h"] = max(ACCESS["oldest_stale_h"] or 0, round((now - got[0]) / 3600, 1))
        return got[1]
    if _upcoming(endpoint, params):
        ACCESS["empty_schedule"] += 1
        return {"results": []}
    ACCESS["no_copy"] += 1
    raise Refused(f"BO3.gg refused {endpoint} and no stored copy within {max_h():g} h") from cause


def install():
    """Wrap BO3.__init__ (network guard during backoff) and BO3._request (refusal -> stored copy). Idempotent."""
    if getattr(bo3.BO3, "_br1205", False):
        return
    init0, request0 = bo3.BO3.__init__, bo3.BO3._request

    def __init__(self, *a, **k):
        init0(self, *a, **k)
        raw = self._raw

        async def guarded(endpoint, params=None):
            if in_backoff():
                raise Refused(f"BO3.gg refusing (backoff) {endpoint}")
            try:
                data = await raw(endpoint, params)
            except Exception as e:
                if on() and refused(e):
                    ACCESS["refusals"] += 1
                    ACCESS["last_refusal_at"] = time.time()
                    ACCESS["backoff_until"] = time.time() + REFUSAL_BACKOFF_S
                raise
            ACCESS["last_ok_at"] = time.time()
            return data
        self._raw = guarded

    async def _request(self, endpoint, params=None):
        try:
            return await request0(self, endpoint, params)
        except Exception as e:
            if not (on() and refused(e)):
                raise
            return answer(endpoint, params, cause=e)

    bo3.BO3.__init__, bo3.BO3._request, bo3.BO3._br1205 = __init__, _request, True
    ACCESS["installed"] = True
