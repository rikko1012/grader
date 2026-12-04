"""ml-1204: member pages carry no hedge / status labels (owner 2026-10-16: "I never wanna see that label or any other unsure
label on my site"). DISPLAY ONLY - no grade, chance, stake, projection, confirmed_at / freshness rule or price-age rule changes.

What the member pages do with the flag ON (default):
  - a pick'em line last observed more than 15 min ago shows no "not re-confirmed" note (classic board, prop cards, Compare);
    the plain age ("checked 22 min ago" / "Observed 22 min ago") stays - a definite fact;
  - no "Not observed in the last 30 min: <book>" banner; book prices past their age limits were already left out per quote
    (stats.js quoteShown / usableBooks, 15 min), Kalshi ladder rungs observed more than 30 min ago are left out too, and the
    classic board's "older book prices" Market fallback (prices that failed the 15-minute rule) is left out ("—");
  - Compare's rule sentence has no "Research only - not a return estimate" hedge and no internal "(cmp-1)" tag;
  - the slip-pool reason "price not fresh" reads as a plain age fact;
  - the research hub's "Forecast pending" placeholder (no forecast yet) is left out.

Rollback: SPORTS_MEMBER_LABELS_1204=0 or SCOUT_MEMBER_LABELS_1204=0 (either name; read per request, no deploy). Off, the sports
pages get data-ml="0" on their <html> (mark_html) and the hub's /me features get "old_member_labels": true; their scripts then
print exactly the old text. ON leaves every served byte unchanged (no attribute, no feature key), so the default costs nothing.
Standard library only (sports import isolation)."""
import os
import threading

VERSION = "ml-1204"
FLAGS = ("SPORTS_MEMBER_LABELS_1204", "SCOUT_MEMBER_LABELS_1204")
_OFF = ("0", "false", "off", "no")


def on(env=None):
    """Default ON. Either flag name set to 0 / false / off / no restores the old member text."""
    e = os.environ if env is None else env
    return not any((e.get(k) or "").strip().lower() in _OFF for k in FLAGS)


_MEMO = {}
_LOCK = threading.Lock()


def mark_html(body, env=None):
    """Flag OFF: a static sports page gets data-ml="0" on its <html> (the scripts' rollback switch). ON: the body as is (the same
    object). Memoised per page object, single flight (700 members on a cold page get one copy)."""
    if on(env) or not isinstance(body, (bytes, bytearray)):
        return body
    hit = _MEMO.get(id(body))
    if hit is not None and hit[0] is body:
        return hit[1]
    with _LOCK:
        hit = _MEMO.get(id(body))
        if hit is not None and hit[0] is body:
            return hit[1]
        k = body.find(b"<html")
        if k < 0 or body[k + 5:k + 6] not in (b" ", b">"):
            return body
        out = bytes(body[:k]) + b'<html data-ml="0"' + bytes(body[k + 5:])
        if len(_MEMO) > 32:
            _MEMO.clear()
        _MEMO[id(body)] = (body, out)
        return out
