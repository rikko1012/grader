"""One published pair for an exact pregame NFL listing. Never a source of stakes.

The sportsbook tab publishes prices on stats missing from the main snapshot.
An inventory listing cannot anchor one. Require an independently identified
player on the primary board, then bind the receipt to the original listing.
"""
import copy
import os
import threading
from collections import Counter

from quote_identity import Fixtures, person, _stat_label
import grade_every as g

_LOCK = threading.Lock()
_BAD = (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError)
_BOOK = "betrivers"  # Kambi once. Its Australian mirror is display-only.
_STAT = "longest_reception"
_MAX = 128


def panel(now):
    """Snapshot an existing immutable publication. No I/O and no tab or board read."""
    import book_providers
    import supplemental_books as sb
    provider = book_providers.providers().get(_BOOK) or {}
    if (provider.get("price_comparable") is False or provider.get("board_only") or provider.get("kind") != "sportsbook"
            or provider.get("active") is False or provider.get("disabled") or provider.get("source") != "sports_service" or "nfl" not in (provider.get("sports") or ())
            or not sb.all_props.on() or not book_providers.enabled(_BOOK)
            or any(os.getenv(k) == "0" for k in ("SCOUT_RESEARCH_1220", "SCOUT_SUPPLEMENTAL_BOOKS",
                                                 "SCOUT_PRICE_COMPARISON", "SCOUT_NFL_LISTING_PRICES"))):
        return None
    with sb._LOCK:
        raw = sb._PANEL.get("nfl")
        # _NEXT tracks a network read in flight, not a withdrawal. The last
        # completed panel stays current only through its original deadline.
        if not raw or not 0 <= now - raw[0] < sb._AGE:
            return None
    with _LOCK:
        if hasattr(raw, "nfl_prices"):
            return raw.nfl_prices
        try:
            chosen = _select(raw, sb)
        except _BAD:
            chosen = None
        if isinstance(raw, sb._Publication):
            raw.nfl_prices = chosen  # dies with this panel, never retains its parent
        return chosen


def token(now):
    current = panel(now)
    return current[2] if current else None


def _select(raw, sb):
    import supplemental_quotes as sq
    stamp, rows = raw
    source = [q for q in rows if q.get("book") == _BOOK]
    ids = Counter(q.get("source_id") for q in source)
    pairs = []
    for q in source:
        if (q.get("stat") != _STAT or q.get("period") != "full_game" or q.get("kind") != "decimal"
                or ids[q.get("source_id")] != 1 or not sq._valid(q, "nfl", stamp)
                or not sb._public(q, "nfl", stamp)
                or q["line"] % 1 != .5):
            continue
        pairs.append(q)
        if len(pairs) > _MAX:
            return None
    if pairs:
        # The refresh time of the wrapper isn't a receipt revision. Bind
        # each quote's independent observation, terms and absolute expiry.
        terms = tuple(sorted((q["source_id"], q["player"], q.get("team"), tuple(q["teams"]),
                              q["start"], q["line"], q["over"], q["under"], q["seen"], q["expires"])
                             for q in pairs))
        return stamp + sb._AGE, tuple(pairs), terms


def _key(r, now):
    """Only an untouched, zero-stake inventory estimate with its own verified form."""
    from quote_identity import nv
    m, o, s, e = r["market"], r["offer"], r["scout"], r["event"]
    h, p = s.get("hold") or {}, r.get("point_estimate") or {}
    if (r.get("inventory_only") is not True or r.get("research_only") is not True or r.get("slip_ok") is not False
            or r.get("view_only") is not False or r.get("price_ladder_only") or r.get("market_chance")
            or r.get("state", {}).get("kind") != "ok" or e.get("status") != "scheduled"
            or (m.get("stat"), m.get("period"), m.get("line_type")) != (_STAT, "full_game", "standard")
            or _stat_label("nfl", m) != "longest rec" or m.get("period_label") != "Full game"
            or o.get("platform") not in ("prizepicks", "underdog") or o.get("revision_kind") != "exact"
            or not o.get("offer_id") or not o.get("revision") or not o.get("seen_at")
            or not g._num(o.get("line")) or o["line"] % 1 != .5
            or not all(g._side(r, side) and o[side]["offered"] is True for side in g.SIDES)
            or s.get("read_rev") != "line-only" or h.get("short") != "Research" or h.get("code")
            or g._binding_offer(r) or (s.get("validation") or {}).get("kind") != "no_forecast"
            or any(s.get(k) is not None for k in ("ap", "ga", "p_under", "p_over", "p_push", "forecast_at", "side", "grade", "model_version", "units",
                                                  "units_model", "source_hold", "no_stake", "point_hold", "p_side", "projection"))
            or p.get("model") != "history-p1" or type(p.get("n")) is not int or p["n"] <= 0 or not g._num(p.get("projection")) or not g._form(r)
            or any(x.get(k) for x in (o, r, e, m) for k in ("pending", "disabled", "withdrawn", "closed", "suspended",
                                                                     "expired", "stale", "cancelled", "canceled", "locked", "started"))
            or o.get("status") not in (None, "open", "active", "scheduled", "available")
            or not g._num(r.get("inventory_until")) or g.closed(r, now) or g._donor_until(r, now) <= now):
        return
    event = nv.board_identity(r, "nfl")
    return (event, e["lock_utc"], o["platform"], o["offer_id"], g.Read._receipt(r), r["inventory_until"],
            tuple(o[side].get("payout") for side in g.SIDES), g._form(r))


class Matches:
    """Bounded index built during the existing first pass. One anchor per distinct identity."""
    def __init__(self, source):
        self.source = source
        self.anchors, self.candidates = {}, []
        self.bad = False

    def collect(self, r, read, now):
        try:
            if self.bad:
                return
            p, e = r["player"], r["event"]
            if r.get("inventory_only"):
                if r["market"]["stat"] == _STAT and (key := _key(r, now)):
                    hash(key)  # malformed receipts cannot abort the later grouped pass
                    self.candidates.append((key, read, r))
            elif (not r.get("exchange_only") and not r.get("view_only") and g._donor_until(r, now) > now
                  and r["market"].get("line_type") in ("standard", "alternate")):
                # Keep the complete fixture set, including other games with the same start.
                who = p["name"]
                k = e["id"], tuple(e["teams"]), e["start_utc"], e["lock_utc"], who, p["id"], p["key"], p["team"]
                if k not in self.anchors:
                    self.anchors[k] = ({key: r.get(key) for key in ("event", "player", "sport", "market", "state")}, {})
            if len(self.candidates) > 4 * _MAX or len(self.anchors) > 8 * _MAX:
                self.bad = True
        except _BAD:
            return

    def bind(self, now):
        if not self.candidates or self.bad:
            return
        import supplemental_quotes as sq
        games = Fixtures("nfl", self.anchors.values(), now)
        pairs = {}
        until, rows, terms = self.source
        for q in rows:
            try:
                hit = games.who(q, skew=0)
            except _BAD:
                continue
            if not hit:
                continue
            title = hit[:2] + (q["line"],)
            pairs[title] = q if title not in pairs else None
        for key, read, r in self.candidates:
            p, e, o = r["player"], r["event"], r["offer"]
            ident = e["id"], p["id"]
            q = pairs.get(ident + (o["line"],))
            if (not q or not q.get("over") or not q.get("under") or read.books or read.own or read.model
                    or read.period or read.one or read.previous_only or read.from_full or read.form != key[-1]
                    or read.both != {o["line"]}):
                continue
            primary, lock = games.people[ident]
            if (p["key"] != primary["player"]["key"] or p["team"] != primary["player"]["team"]
                    or person("nfl", p["name"]) != person("nfl", primary["player"]["name"])
                    or e["start_utc"] != primary["event"]["start_utc"] or e["lock_utc"] != primary["event"]["lock_utc"]
                    or tuple(e["teams"]) != tuple(primary["event"]["teams"])):
                continue
            end = min(lock, q["expires"], q["seen"] + 1200, q["start"])
            if now + sq._margin(q) >= end:
                continue
            quote = sq._record("nfl", r, q, end)
            vote = g._own_price(quote, now)
            due = min(until, g._donor_until(quote, now), read.donor_until, g._donor_until(r, now))
            if vote is None or due <= now:
                continue
            # The price never enters the shared ladder or nearest-line table.
            if read.exact is None:
                other = copy.copy(read)
                other.own, other.mid, other.said = {o["line"]: [(g._logit(vote[0]), 1.)]}, (), {}
                read.exact = terms, other, set()
            _, other, allowed = read.exact
            other.donor_until = min(other.donor_until, due)
            allowed.add(key)

        # A nearby ladder would also display the standard's letter. Keep the
        # original answer for the entire group if another strike or revision
        # is present. No neighbouring grade, price or deadline can cross over.
        for _, read, _ in self.candidates:
            if read.exact:
                accepted = read.exact[2]
                if read.inputs != len(accepted) or len({k[2] for k in accepted}) != len(accepted):
                    read.exact = None


def select(read, rec, now):
    try:
        source, other, allowed = read.exact
        if now < other.donor_until and token(now) == source and _key(rec, now) in allowed:
            import workspace_listings as wl
            if wl.LIVE.get("nfl") is not None:
                o = rec["offer"]
                published = wl.now_row("nfl", o["platform"], o["offer_id"])
                if (not published or _key(published, now) != _key(rec, now)
                        or not now < wl.LIVE["nfl"]["stop"]):
                    return read
            return other
    except _BAD:
        pass
    return read
