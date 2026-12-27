"""CS2 line coverage for the existing site watch. No fetch, board build or raw feed history.

Keep a compact description of the regular offers in a successful provider read. Cross-check its own published
rows and IDs, then the grading predicate, graded board and finished member record when their clocks agree.
The checks are independent of the board's count: losing all headshots can leave hundreds of kills lines.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
import re
import sys
from typing import NamedTuple

UD, PP = "underdog", "prizepicks"
_PERIOD = {"1": "map1", "12": "maps12", "123": "maps13"}
_PROP = {"kill": "kills", "kills": "kills", "headshot": "hs", "headshots": "hs"}
_MAPS = re.compile(r"(?:on\s+)?maps?\s*(\d(?:\s*[-+&]\s*\d)*)")
_FRESH = 600                           # the existing site watch's first feed-age limit
_WAIT_S = 240  # first late observation is visible, a second fresh provider read confirms it
_CURRENT = {}                          # one publication per provider, never a feed history


class Offer(NamedTuple):
    rid: str
    prop: str
    scope: str
    line: float
    start: float
    player: object
    match: object
    market: object = None
    sides: tuple = (True, True)


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (OverflowError, TypeError, ValueError):
        return None


def _time(value):
    if isinstance(value, (float, int)):
        return number(value)
    try:
        t = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return t.timestamp() if t.tzinfo else None
    except (ValueError, OSError, OverflowError):
        return None


def _market(label):
    """Independent whole-label whitelist. Never map opening kills, AWP kills or a partial map set to total kills."""
    label = re.sub(r"(?<=\d)_(?=\d)", "-", str(label or "").lower())
    text = " ".join(label.replace("_", " ").replace("(", " ").replace(")", " ").split())
    maps = _MAPS.findall(text)
    if len(maps) != 1:
        return None
    prop = _PROP.get(_MAPS.sub("", text).strip())
    scope = re.sub(r"\s+", "", maps[0])
    scope = "123" if scope == "1-3" else "".join(re.split(r"[-+&]", scope))
    return (prop, scope) if prop and scope in _PERIOD else None


def _unique(items):
    """A repeated source ID cannot prove an omission."""
    seen = {}
    for item in items:
        if isinstance(item, dict) and item.get("id") is not None:
            key = str(item["id"])
            seen[key] = None if key in seen else item
    return {k: v for k, v in seen.items() if v is not None}


def _ud_sides(line):
    """Count the line once if at least one side is open. Ignore every closed price."""
    options = line.get("options")
    if not isinstance(options, list):
        return None
    active = set()
    for opt in options:
        if not isinstance(opt, dict):
            return None
        if opt.get("status") not in (None, "active"):
            continue
        side = opt.get("choice")
        if (side not in ("higher", "lower") or side in active
                or opt.get("over_under_line_id") not in (None, line["id"])
                or (number(opt.get("payout_multiplier")) or 0) <= 0):
            return None
        active.add(side)
    return ("higher" in active, "lower" in active) if active else None


def _ud(body):
    games, players, apps = (_unique(body.get(k) or ()) for k in ("games", "players", "appearances"))
    for rid, line in _unique(body.get("over_under_lines") or ()).items():
        if line.get("line_type") != "balanced" or line.get("status") not in (None, "active"):
            continue
        ou = line.get("over_under") or {}
        stat = ou.get("appearance_stat") or {}
        app = apps.get(str(stat.get("appearance_id")), {})
        player = players.get(str(app.get("player_id")), {})
        game = games.get(str(app.get("match_id")), {})
        mid = line.get("over_under_id") or ou.get("id")
        start, value = _time(game.get("scheduled_at")), number(line.get("stat_value"))
        if (not rid or not mid or ou.get("id") not in (None, mid) or line.get("stable_id") not in (None, f"{mid}|balanced")
                or line.get("live_event") or line.get("expires_at") or line.get("non_discounted_stat_value") is not None
                or ou.get("boost") or ou.get("supercharge_type") or ou.get("prediction_market")
                or ou.get("category") not in (None, "player_prop") or game.get("sport_id") != "CS"
                or game.get("status") not in (None, "scheduled") or not start or value is None or value < 0
                or not player.get("id") or not (player.get("last_name") or player.get("first_name"))
                or any(d.get("sport_id") not in (None, "CS") for d in (app, player, stat, ou, line))
                or any(d.get("match_type") not in (None, "Game") for d in (app, stat))
                or stat.get("graded_by") not in (None, "high_score")
                or stat.get("match_id") is not None and str(stat["match_id"]) != str(game["id"])):
            continue
        label = _market(stat.get("display_stat"))
        code = _market(stat.get("stat"))
        bare = _PROP.get(str(stat.get("display_stat") or "").strip().lower())
        if not (label or code) or (stat.get("display_stat") and not label and not bare) or (stat.get("stat") and not code):
            continue
        if code and ((label and label != code) or (bare and bare != code[0])):
            continue
        sides = _ud_sides(line)
        if sides:
            yield Offer(rid, *(label or code), value, start, player["id"], game["id"], mid, sides)


def _pp(body, records):
    """The direct partner result, or the stored provider rows on a fallback read. Don't mix the two."""
    if body is None:
        for row in records:
            stat = _market(row.get("stat"))
            start, value = _time(row.get("start_time")), number(row.get("line"))
            if (stat and row.get("line_id") and row.get("player") and start and value is not None and value >= 0
                    and (row.get("odds_type") or "standard") == "standard"
                    and row.get("higher") is not None and row.get("lower") is not None
                    and row.get("market") == ("headshots" if stat[0] == "hs" else "kills")
                    and str(row.get("maps")) == {"1": "1", "12": "1-2", "123": "1-3"}[stat[1]]):
                yield Offer("pp:" + str(row["line_id"]), *stat, value, start, None, None)
        return
    import prizepicks
    index = {(v.get("type"), str(v.get("id"))): v.get("attributes") or {} for v in body.get("included") or ()}

    for rid, item in _unique(body.get("data") or ()).items():
        attrs = item.get("attributes") or {}
        rel = item.get("relationships") or {}
        who = (rel.get("new_player") or {}).get("data") or {}
        league = (rel.get("league") or {}).get("data") or {}
        player = index.get((who.get("type"), str(who.get("id"))), {})
        typ = (rel.get("stat_type") or {}).get("data") or {}
        stat = _market(attrs.get("stat_display_name") or attrs.get("stat_type")
                       or index.get((typ.get("type"), str(typ.get("id"))), {}).get("name"))
        start, value = _time(attrs.get("start_time")), number(attrs.get("line_score"))
        if (not stat or not rid or not start or value is None or value < 0 or attrs.get("is_live") or attrs.get("is_promo")
                or (attrs.get("status") or "pre_game") != "pre_game" or attrs.get("adjusted_odds")
                or str(attrs.get("odds_type") or "standard").lower() != "standard"
                or any(v is not None and str(v) != str(prizepicks.LEAGUE_ID)
                       for v in (league.get("id"), attrs.get("league_id"), player.get("league_id")))
                or not (player.get("display_name") or player.get("name")) or player.get("combo")
                or prizepicks.wager_kind(attrs.get("allowed_wager_types")) not in ("absent", "known")):
            continue
        yield Offer("pp:" + rid, *stat, value, start, None, None)


def observe(book, body, rows, published):
    """One local observer per successful read. Keep no response or extra copy of the board. The rows object binds a read."""
    try:
        owner = sys.modules.get("site_watch")
        if not owner or not owner.enabled():
            _CURRENT.pop(book, None)
            return
        candidates = _ud(body) if book == UD else _pp(body, published)
        groups = defaultdict(list)
        for o in candidates:
            # Several balanced rungs for one player/fixture/stat/scope need just one standard. An unrelated
            # alternate cannot stand in for the balanced line or for a different game's offer.
            key = (o.prop, o.scope, o.match, o.player, o.start) if book == UD else (o.prop, o.rid)
            groups[key].append(o)
        ids = frozenset("pp:" + str(p["line_id"]) for p in published if p.get("line_id")) if book == PP else None
        # Retain timing only for identical offers that have stayed listed,
        # including through the intervening refreshes between watch passes.
        old = _CURRENT.get(book)
        prev = old[3] if old else {}
        clocks = {o: prev[o] for group in groups.values() for o in group if o in prev}
        _CURRENT[book] = rows, tuple(groups.values()), ids, clocks
    except Exception:                                         # a diagnostic must never reject a good read
        _CURRENT.pop(book, None)


def _same(row, o):
    return ((row.get("prop"), row.get("scope"), number(row.get("line")), _time(row.get("start"))) ==
            (o.prop, o.scope, o.line, o.start)
            and (o.match is None or (row.get("ud_match_id"), row.get("ud_player_id")) == (o.match, o.player)))


def _member(snap):
    """Only compare the finished answer of this very hub snapshot. No board construction or synchronous regrade."""
    grader = sys.modules.get("grade_every")
    body = snap.get("body")
    if grader and grader.enabled():
        hit = grader._OUT.get(("cs2", None)) or {}
        if hit.get("src") is not body or hit.get("failures"):
            return None
        body = hit.get("body")
    if not body or len(body) > 2_000_000:
        return None
    return {(r["offer"]["platform"], r["offer"]["offer_id"]): r for r in json.loads(body)["records"]}


def _appears(record, o):
    if not record:
        return False
    market = record["market"]
    return ((market.get("stat"), market.get("period"), market.get("line_type"), number(record["offer"].get("line")))
            == (o.prop, _PERIOD[o.scope], "standard", o.line) and not (record.get("scout") or {}).get("std")
            and _time(record["event"].get("start_utc")) == o.start)


def _published(o, member, row, made):
    """The same standard, same player and game, offered sides, and a finished grade at publication."""
    gs = (row or {}).get("graded_sides") or {}
    graded = _time((row or {}).get("graded_at"))
    return (row and _same(row, o) and row.get("side") and not row.get("alt")
            and (row.get("over_available"), row.get("under_available")) == o.sides
            and row.get("graded_line") == o.line
            and not ("under" in gs and gs["under"] is not True and o.sides[1])
            and graded and max(graded, _time(row.get("at")) or 0) <= made
            and _appears(member, o))


def completed(hit, now):
    """End only proven waits, even if both source and hub turn over between watch passes.

    Runs once at publication when there is an outstanding clock. No fetch, second
    grade or retained response. A later miss must start a fresh delay clock.
    """
    if not _CURRENT or not any(s[3] for s in _CURRENT.values()):
        return
    snap = getattr(sys.modules.get("workspace_api"), "_SNAP", {}).copy()
    made = _time(snap.get("at"))
    if (not made or not 0 <= now - made <= _FRESH or hit.get("failures")
            or not hit.get("body") or len(hit["body"]) > 2_000_000
            or hit.get("src") is not snap.get("body")):
        return
    wanted = {}
    for book, source in _CURRENT.copy().items():
        window = (snap.get("feeds") or {}).get(book) or {}
        previous = (snap.get("last") or {}).get(book) or {}
        stamp = _time(previous.get("updated"))
        if (window.get("state") != "ok" or not stamp or not stamp <= made
                or now - stamp > _FRESH or abs((_time(window.get("at")) or 0) - stamp) >= 1):
            continue
        for offer, clock in source[3].copy().items():
            if clock[1] <= stamp and now < offer.start:
                key = book, offer.rid
                raw = (snap.get("index") or {}).get(key)
                if raw and raw.get("id") == offer.rid:
                    wanted[key] = source, offer, clock, raw
    if not wanted:
        return
    # Validate the whole document before changing any clocks. Stream the
    # already-built response one row at a time, without copying the board.
    import member_coverage
    proven, seen = [], set()
    try:
        for rec in member_coverage._records(hit["body"]):
            o = rec.get("offer") or {}
            key = o.get("platform"), o.get("offer_id")
            if key in wanted:
                if key in seen:
                    return
                seen.add(key)
                source, offer, clock, raw = wanted[key]
                if _published(offer, rec, raw, made):
                    proven.append((key[0], source, offer, clock))
    except (AttributeError, TypeError, KeyError, ValueError, OverflowError):
        return
    for book, source, offer, clock in proven:
        if _CURRENT.get(book) is source and source[3].get(offer) is clock:
            source[3].pop(offer, None)


def _registered(o, book, ids):
    if book == PP:
        return o.rid in ids
    link = ids.get(o.rid) or ()
    return len(link) == 3 and link[:2] == (o.market, o.match) and link[2] in (None, "Game")


def _measure(srv, book, source, feed, stamp, now, snap, member):
    groups, pp_ids, clocks = source[1:]
    ids = srv.underdog._IDS if book == UD else pp_ids
    parsed = {str(r.get("id")): r for r in feed["rows"]}
    gradable = srv.board_gradable({book: {"at": stamp}}, now)
    iso = datetime.fromtimestamp(now, timezone.utc).isoformat()
    own = srv.BOARD
    window = (snap.get("feeds") or {}).get(book) or {}
    last = (snap.get("last") or {}).get(book) or {}
    made = _time(snap.get("at"))
    aligned = (made and stamp <= made <= now and now - made <= _FRESH and window.get("state") in ("ok", "empty")
               and _time(last.get("updated")) == stamp and abs((_time(window.get("at")) or 0) - stamp) < 1)
    board = {str(r["id"]): r for r in last.get("rows") or ()} if aligned else None
    counts = {"hs": Counter(), "kills": Counter()}

    seen = {}
    # A provider can complete several polls between two site checks. A member
    # publication in that interval is evidence for its own issue only. It does
    # not verify the newer source or make that source's wait disappear.
    previous = _time(last.get("updated"))
    prior_board = None
    if (clocks and member and previous and made and previous < stamp and previous <= made <= now
            and now - previous <= _FRESH and window.get("state") == "ok"
            and abs((_time(window.get("at")) or 0) - previous) < 1):
        prior_board = {str(r["id"]): r for r in last.get("rows") or ()}

    def delivered(o, since):
        if not prior_board or previous < since:
            return False
        key = book, o.rid
        r = prior_board.get(o.rid)
        x = (snap.get("index") or {}).get(key)
        return x and _same(x, o) and _published(o, member.get(key), r, made)

    def delayed(counter, candidates, *, board_wait=False):
        delivered_since = False
        # The source timestamp has to advance, even when several members
        # or the monitor see the same stale assembly. Never persist IDs.
        overdue = False
        for offer, _ in candidates:
            first, last = clocks.get(offer, (stamp, stamp))
            if not 0 <= stamp - last <= _FRESH:
                first = stamp
            elif board_wait and first < stamp and delivered(offer, last):
                delivered_since = True
                first = stamp
            seen[offer] = first, stamp
            if stamp - first >= _WAIT_S:
                overdue = True
        if overdue:
            counter["overdue"] += 1
        if delivered_since:
            counter["intermediate_delivery"] += 1

    for group in groups:
        c = counts[group[0].prop]
        if group[0].start <= now:
            continue
        # A successfully identified match can lock before the provider start.
        if any((_time((own.get(o.rid) or {}).get("match_start")) or math.inf) <= now for o in group):
            continue
        c["source"] += 1
        # Underdog publishes direct links only for usable standards. An
        # unparsed or misclassified line therefore loses its link as well.
        found = [(o, parsed[o.rid]) for o in group if o.rid in parsed and _same(parsed[o.rid], o)]
        if not found:
            c["lost_parser"] += 1
            continue
        c["parsed"] += 1
        base = [(o, r) for o, r in found if not r.get("alt")
                and (r.get("over_available"), r.get("under_available")) == o.sides]
        if not base:
            c["lost_standard"] += 1
            continue
        c["standard"] += 1
        registered = [(o, r) for o, r in base if _registered(o, book, ids)]
        if not registered:
            c["lost_id"] += 1
            continue
        c["ids"] += 1
        ready = [(o, r) for o, r in registered if gradable(r, iso)]
        if not ready:
            c["lost_gate"] += 1
            continue
        c["gradable"] += 1
        current = []
        for o, row in ready:
            g = own.get(row["id"]) or {}
            if (g.get("side") and g.get("graded_line") in (None, o.line) and not srv.side_opened(g, row)):
                current.append((o, g))
        if not current:
            # Only a deliberate, exact decision accounts for a hidden
            # line. An old price, transient error or failed match is a gap.
            if all(((g := own.get(o.rid) or {}).get("graded_line") == o.line
                    and ((g.get("state") == "SHADOW" and g.get("shadow") is True)
                         or (g.get("state") == "HELD" and g.get("held"))))
                   for o, _ in ready):
                c["held"] += 1
                continue
            delayed(c, ready)
            c["pending"] += 1
            continue
        c["graded"] += 1
        if board is None or any(max(_time(g.get("at")) or 0, _time(g.get("graded_at")) or 0) > made for _, g in current):
            c["waiting"] += 1
            delayed(c, current, board_wait=True)
            continue
        visible = [o for o, _ in current if o.rid in board and _same(board[o.rid], o)]
        if not visible:
            c["lost_board"] += 1
            continue
        c["board"] += 1
        live = [o for o in visible if (book, o.rid) in snap["index"] and _same(snap["index"][book, o.rid], o)]
        if not live:
            c["lost_index"] += 1
            continue
        if member is None:
            delayed(c, current)
            c["waiting"] += 1
            c["waiting_member"] += 1  # Board and index passed. Keep the original delay clock.
            continue
        if not any(_appears(member.get((book, o.rid)), o) for o in live):
            c["lost_member"] += 1
            continue
        c["member"] += 1
    # Swap only on a complete aligned read. A concurrent feed replacement
    # owns a separate dictionary, so it cannot inherit a partial update.
    if source is _CURRENT.get(book) and source[0] is feed.get("rows"):
        clocks.update(seen)
        for offer in tuple(clocks):
            if offer not in seen:
                clocks.pop(offer, None)
    return counts


def coverage(srv, now):
    """Fresh observations only. A provider swap or failed read never becomes an allegation of missing offers."""
    out = {}
    snap = getattr(sys.modules.get("workspace_api"), "_SNAP", {}).copy()
    try:
        member = _member(snap) if snap and _CURRENT else None
    except (AttributeError, TypeError, ValueError, KeyError):
        member = None        # a bad member snapshot must not suppress independent source checks
    for book, source in _CURRENT.copy().items():
        try:
            # Only inspect published in-memory modules. Never invoke a lazy
            # service lookup just because a previous instance left evidence.
            module = vars(srv).get(book)
            if module is None:
                continue
            feed = module._BOARD if book == UD else module._S
            status = feed.get("status") or {}
            stamp = _time(status.get("last_ok") if book == PP else feed.get("at"))
            if (source[0] is not feed.get("rows") or not stamp or not 0 <= now - stamp <= _FRESH
                    or feed.get("error") or feed.get("held")
                    or (_time(feed.get("tried")) or 0) > (_time(feed.get("at")) or 0)
                    or book == PP and (status.get("ok") is not True
                                       or (_time(status.get("checked_at")) or 0) > stamp + 60)):
                continue
            counts = _measure(srv, book, source, feed, stamp, now, snap, member)
            if source[0] is feed.get("rows") and source is _CURRENT.get(book):
                out[book] = stamp, counts
        except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError):
            continue
    return out


def summary(counts):
    """Private counts only. No line IDs, players, matches, prices, reads or provider errors in monitor state."""
    parts, missing = [], 0
    for stat, label in (("hs", "Headshots"), ("kills", "Kills")):
        c = counts[stat]
        text = f"{label} {c['source']} source, {c['ids']} IDs, {c['standard']} standard, {c['gradable']} eligible, {c['graded']} graded"
        if c["held"]:
            text += f", {c['held']} intentionally held"
        if c["pending"]:
            text += f", {c['pending']} waiting for grade"
        if c["overdue"]:
            text += f", {c['overdue']} overdue"
            missing += c["overdue"]
        member_wait = c["waiting_member"]
        board_wait = c["waiting"] - member_wait
        if board_wait:
            text += f", {board_wait} waiting for board"
        if c["intermediate_delivery"]:
            text += f", {c['intermediate_delivery']} delivered since last check"
        if member_wait:
            text += f", {c['board']} board, {member_wait} waiting for member verification"
        elif c["board"] or c["member"]:
            text += f", {c['board']} board, {c['member']} member"
        for stage in ("id", "parser", "standard", "gate", "board", "index", "member"):
            n = c.get("lost_" + stage, 0)
            if n:
                text += f", {n} missing at {stage}"
                missing += n
        parts.append(text)
    return missing, ". ".join(parts)


def report(srv, now):
    """The watch sees timestamps and totals only. No I/O or alternate public health document."""
    return {book: (stamp, *summary(counts), any(c["waiting"] or c["pending"] for c in counts.values()))
            for book, (stamp, counts) in coverage(srv, now).items()}
