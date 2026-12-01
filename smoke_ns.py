"""The owner's live smoke-test namespace (2026-12-01).

A request is in the test namespace only when it carries the owner's load-test header (X-Load-Test = the admin token,
checked by server.Handler.load_test) AND a non-empty X-Test-Member. A plain X-Load-Test request (the 700-member load
tests) is unchanged. Inside the namespace:
  - member state, My Picks receipts / slips and Slip Studio batches live in their own files under <data>/test_ns/
    (workspace.db and slip_studio.db there), never in the production databases that members, the public record and the
    admin counts read; POST /admin/test_ns/purge deletes those files;
  - shared builds that append to a production log (Auto-build, EV slips, the market sheet, the pick'em EV sheet) run under
    their own cache key and append nothing (autobuild_log, workspace_ev_log, slips_loaded and the pick log are skipped);
  - every response carries X-Test-Namespace: 1, so a smoke script can prove isolation before it writes anything.
The namespace is held in a context variable set per request by server.Handler and reset when the request ends.
"""
import contextvars
import re
from contextlib import contextmanager

HEADER = "X-Test-Namespace"
DIR = "test_ns"
# srv.shared keys whose build appends to a production log: a request in the namespace gets its own copy of these builds
# (never the members' cached copy, never logged), so a test never starves or rides the members' record
LOGGED_KEYS = frozenset({"ws_gen", "ws_ev_slips", "ws_market_sheet", "ws_pickem_ev"})

_ACTIVE = contextvars.ContextVar("scout_smoke_ns", default=None)


def clean(value):
    """The X-Test-Member value as stored: A-Z a-z 0-9 _ - only, at most 32 characters ('' = not a test member)."""
    return re.sub(r"[^A-Za-z0-9_-]", "", str(value or ""))[:32]


def member():
    """The active test member's suffix, or None outside the namespace."""
    return _ACTIVE.get()


def active():
    return _ACTIVE.get() is not None


@contextmanager
def scope(sfx):
    """Enter the namespace for this request when sfx is a non-empty test member; None / '' leaves the request as it was."""
    tok = _ACTIVE.set(sfx) if sfx else None
    try:
        yield
    finally:
        if tok is not None:
            _ACTIVE.reset(tok)


def shared_key(key):
    """srv.shared's key for this request: a logged build gets its own key inside the namespace."""
    if active() and isinstance(key, tuple) and key and key[0] in LOGGED_KEYS:
        return ("test_ns",) + key
    return key
