"""One published pair for an exact pregame listing. Never a source of stakes.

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
_SCOPE = {
    "nfl": ("betrivers", "longest_reception", "full_game", "longest rec", "Full game"),
    "nba": ("fanduel", "points", "q1", "points", "First quarter"),
}  # One direct source for each scope. The Kambi mirror is display-only.
_MAX = 128


def panel(now, sport="nfl"):
    """Snapshot an existing immutable publication. No I/O and no tab or board read."""
    import book_providers
    import supplemental_books as sb
    if sport not in _SCOPE:
        return None
    book = _SCOPE[sport][0]
    provider = book_providers.providers().get(book) or {}
    if (provider.get("price_comparable") is False or provider.get("board_only") or provider.get("kind") != "sportsbook"
            or provider.get("active") is False or provider.get("disabled") or provider.get("source") != "sports_service" or sport not in (provider.get("sports") or ())
            or not sb.all_props.on() or not book_providers.enabled(book)
            or any(os.getenv(k) == "0" for k in ("SCOUT_RESEARCH_1220", "SCOUT_SUPPLEMENTAL_BOOKS",
                                                 "SCOUT_PRICE_COMPARISON", f"SCOUT_{sport.upper()}_LISTING_PRICES"))):
        return None
    with sb._LOCK:
        raw = sb._PANEL.get(sport)
        # _NEXT tracks a network read in flight, not a withdrawal. The last
        # completed panel stays current only through its original deadline.
        if not raw or not 0 <= now - raw[0] < sb._AGE:
            return None
    with _LOCK:
        if hasattr(raw, "listing_prices"):
            return raw.listing_prices
        try:
            chosen = _select(raw, sb, sport)
        except _BAD:
            chosen = None
        if isinstance(raw, sb._Publication):
            raw.listing_prices = chosen  # dies with this panel, never retains its parent
        return chosen


def token(now, sport="nfl"):
    current = panel(now, sport)
    return current[2] if current else None


def _select(raw, sb, sport):
    import supplemental_quotes as sq
    stamp, rows = raw
    book, stat, period, _, _ = _SCOPE[sport]
    source = [q for q in rows if q.get("book") == book]
    ids = Counter(q.get("source_id") for q in source)
    pairs = []
    # FanDuel carries many unrelated one-way alternate thresholds. Never
    # let one shadow a competing receipt for the same name, tip and line.
    def strike(q):
        return person(sport, q["player"]), q["start"], q["line"]
    excluded = {strike(q) for q in source if sport == "nba" and q.get("stat") == stat
                and q.get("period") == period and (not q.get("under") or not q.get("over"))}
    for q in source:
        if (q.get("stat") != stat or q.get("period") != period or q.get("kind") != "decimal"
                or ids[q.get("source_id")] != 1 or not sq._valid(q, sport, stamp)
                or not sb._public(q, sport, stamp)
                or q["line"] % 1 != .5 or (excluded and strike(q) in excluded)):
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


def _period_history(r, now):
    from datetime import date, datetime, timezone
    h = r.get("history") or {}
    form = h.get("l20") or {}
    through = (r.get("point_estimate") or {}).get("through")
    try:
        return (h.get("scope") == "q1" and h.get("scope_label") == "First quarter"
                and form.get("n") == 20 and form.get("push") == 0
                and all(type(form.get(k)) is int and form[k] >= 0 for k in ("over", "under"))
                and form["over"] + form["under"] == 20
                and date.fromisoformat(through) <= datetime.fromtimestamp(now, timezone.utc).date())
    except _BAD:
        return False


def _key(r, now):
    """Only an untouched, zero-stake inventory estimate with its own verified form."""
    from quote_identity import nv
    sport = r["sport"]
    _, stat, period, label, part = _SCOPE[sport]
    m, o, s, e = r["market"], r["offer"], r["scout"], r["event"]
    h, p = s.get("hold") or {}, r.get("point_estimate") or {}
    if (r.get("inventory_only") is not True or r.get("research_only") is not True or r.get("slip_ok") is not False
            or r.get("view_only") is not False or r.get("price_ladder_only") or r.get("market_chance")
            or r.get("state", {}).get("kind") != "ok" or e.get("status") != "scheduled"
            or (m.get("stat"), m.get("period"), m.get("line_type")) != (stat, period, "standard")
            or _stat_label(sport, m) != label or m.get("period_label") != part
            or (sport == "nba" and (s.get("period_forecast") is not None or p.get("n") != 20
                                    or p.get("previous_clubs_only") or not _period_history(r, now)))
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
    event = nv.board_identity(r, sport)
    return (event, e["lock_utc"], o["platform"], o["offer_id"], g.Read._receipt(r), r["inventory_until"],
            tuple(o[side].get("payout") for side in g.SIDES), g._form(r))


class Matches:
    """Bounded index built during the existing first pass. One anchor per distinct identity."""
    def __init__(self, source, sport="nfl"):
        self.source, self.sport = source, sport
        self.ceilings, self.blocked = {}, set()
        self.anchors, self.candidates = {}, []
        self.bad = False

    def _parent(self, r, now):
        # Never borrow a full-game probability or prorate a point. The
        # existing signed pregame full-game projection is a ceiling only.
        e, p, s, o, m = (r[k] for k in ("event", "player", "scout", "offer", "market"))
        ident = e["id"], p["id"]
        if m["period"] == "first_half":
            self.blocked.add(ident)
        elif (m["period"] == "full_game" and m["line_type"] == "standard"
              and o["platform"] in ("prizepicks", "underdog")):
            at, projection = g._epoch(s.get("forecast_at")), s.get("projection")
            if (not at or at > now or r.get("inventory_only") or r.get("view_only")
                    or s.get("model_version") != "sm-1" or s.get("ap") or s.get("hold")
                    or s.get("source_hold") or s.get("no_stake") not in (None, "entry_price", "grade_only")
                    or r["state"]["kind"] != "ok" or e["status"] != "scheduled" or o.get("revision_kind") != "exact"
                    or not o.get("revision") or not o.get("offer_id") or not o.get("seen_at")
                    or any(x.get(k) for x in (o, r, e, m) for k in ("pending", "disabled", "withdrawn", "closed", "suspended",
                                                                       "expired", "stale", "cancelled", "canceled", "locked", "started"))
                    or not g.graded(r) or not g._num(projection) or projection <= 0 or not g._own(s, "nba")
                    or g._binding_offer(r) or g.closed(r, now) or not all(g._side(r, k) for k in g.SIDES)):
                self.blocked.add(ident)
                return
            due = g._donor_until(r, now)
            if due <= now:
                self.blocked.add(ident)
                return
            from quote_identity import nv
            who = nv.board_identity(r, "nba")
            prev = self.ceilings.get(ident)
            if prev is not None and prev[:2] != (who, projection):
                self.blocked.add(ident)
            self.ceilings[ident] = who, projection, min(due, prev[2]) if prev else due

    def collect(self, r, read, now, *, _from_shared_add=False):
        """Only Read.add(shared=True) at this same clock already checked the anchor."""
        try:
            if self.bad:
                return
            p, e = r["player"], r["event"]
            if r.get("sport") != self.sport:
                return
            if self.sport == "nba" and r["market"]["stat"] == "points":
                self._parent(r, now)
            if r.get("inventory_only"):
                if r["market"]["stat"] == _SCOPE[self.sport][1] and (key := _key(r, now)):
                    hash(key)  # malformed receipts cannot abort the later grouped pass
                    self.candidates.append((key, read, r))
            elif (not r.get("exchange_only") and not r.get("view_only")
                  and (_from_shared_add or g._donor_until(r, now) > now)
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
        games = Fixtures(self.sport, self.anchors.values(), now)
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
                    or person(self.sport, p["name"]) != person(self.sport, primary["player"]["name"])
                    or e["start_utc"] != primary["event"]["start_utc"] or e["lock_utc"] != primary["event"]["lock_utc"]
                    or tuple(e["teams"]) != tuple(primary["event"]["teams"])):
                continue
            end = min(lock, q["expires"], q["seen"] + 1200, q["start"])
            if now + sq._margin(q) >= end:
                continue
            quote = sq._record(self.sport, r, q, end)
            vote = g._own_price(quote, now)
            due = min(until, g._donor_until(quote, now), read.donor_until, g._donor_until(r, now))
            ceiling = None
            if self.sport == "nba":
                parent = self.ceilings.get(ident)
                if (not parent or parent[0] != key[0] or ident in self.blocked
                        or q["over"] == q["under"] or key[-1][0] > parent[1]):
                    continue
                ceiling, due = parent[1], min(parent[2], due)
            if vote is None or due <= now:
                continue
            # The price never enters the shared ladder or nearest-line table.
            if read.exact is None:
                other = copy.copy(read)
                other.own, other.mid, other.said = {o["line"]: [(g._logit(vote[0]), 1.)]}, (), {}
                if ceiling is not None and (other.centre() is None or other.centre() > ceiling):
                    continue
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
        sport = read.sport
        if (sport == rec.get("sport") and now < other.donor_until and token(now, sport) == source
                and _key(rec, now) in allowed):
            import workspace_listings as wl
            if wl.LIVE.get(sport) is not None:
                o = rec["offer"]
                published = wl.now_row(sport, o["platform"], o["offer_id"])
                if (not published or _key(published, now) != _key(rec, now)
                        or not now < wl.LIVE[sport]["stop"]):
                    return read
            return other
    except _BAD:
        pass
    return read
