"""Player portraits from the same identities used by workspace_newsports on the board and card.

No network reads here. League URLs need a canonical provider id. The optional sports image
map also supports provider-only lines and explicitly linked siblings on the same board.
"""
import hashlib
import json
import os
import re
import time
from collections import defaultdict
from urllib.parse import urlsplit

import img_cache as ic
import img_profiles
from offer_contracts import cbb_identity, research_portraits

ESPN = {"cbb": "mens-college-basketball", "cfb": "college-football", "wnba": "wnba"}
SPORTS = {**dict.fromkeys(ESPN, "espn"), "nhl": "nhl", "mlb": "mlb", "valorant": "vlr", "cod": "breakingpoint"}
_NUMBER = re.compile(r"[1-9][0-9]{0,11}")
_UD = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _identity(sport, pid):
    if isinstance(pid, str) and sport in SPORTS:
        league, source, ident = (pid.split(":", 2) + ["", ""])[:3]
        if league == sport:
            if source in (SPORTS[sport], "prizepicks") and _NUMBER.fullmatch(ident):
                return source, ident
            if source == "underdog" and (_UD.fullmatch(ident) or _NUMBER.fullmatch(ident)):
                return source, ident
    return None


def _league_url(sport, ident):
    if sport in ESPN:
        return ic.espn_headshot(ESPN[sport], ident)
    if sport == "nhl":
        return f"https://assets.nhle.com/mugs/nhl/latest/{ident}.png"
    if sport == "mlb":
        # No generic fallback transformation. A missing player must miss, not become a shared silhouette.
        return f"https://img.mlbstatic.com/mlb-photos/image/upload/w_426/v1/people/{ident}/headshot/67/current.png"
    return None


def _checked(sport, pid, url):
    """Only the expected player-photo sources, even if another sport allows a broader host."""
    try:
        url = ic.safe_url(url)
    except ValueError:
        return None
    if not url:
        return None
    s = urlsplit(url)
    if s.hostname == "static.prizepicks.com" and s.path.startswith(("/images/players/", "/images/manual/")):
        return url
    folder = {"cod": "esports", "valorant": "val"}.get(sport, sport)
    if s.hostname == "assets.underdogfantasy.com" and s.path.startswith(f"/player-images/{folder}/"):
        return url
    source, ident = _identity(sport, pid)
    if source == SPORTS[sport]:
        if sport == "nhl" and s.hostname == "assets.nhle.com" and re.fullmatch(
                rf"/mugs/nhl/[0-9]{{8}}/[A-Z]{{2,4}}/{ident}\.png", s.path):
            return url
        if url == _league_url(sport, ident):
            return url
    return None


def _cbb_photo_row(row, rec, now):
    """A forecast may corroborate a CBB history row, never replace its proof.

    Recheck both sides of the current quote. All links stay private, and the
    only art eligible on the history row is that app player's own photo.
    """
    import workspace_newsports as board
    try:
        o, shown, event = row["offer"], rec["offer"], rec["event"]
        if (board._row_problem(row, "cbb", now) or row.get("price_ladder_only")
                or not _period_receipt(row, o["observed_at"])
                or rec["player"]["role"] != o["role"] or event["status"] != "scheduled"
                or event["lock_utc"] != (row.get("source_lock") or o["start"])
                or now >= board._ts(event["lock_utc"])
                or event["teams"] != board._event_teams(o)
                or (o.get("teams") and o["teams"] != event["teams"])
                or (shown["offer_id"], shown["revision"], shown["seen_at"], shown["line"]) !=
                   (row["row_id"], o["revision"], o["observed_at"], o["line"])
                or (rec["market"]["stat"], rec["market"]["period"]) != (o["stat"], o["scope"])):
            return False
        if "forecast" not in row:
            return True
        ident = row["identity"]
        if (row.get("link") or row.get("research_log") or ident["source"] != "espn"
                or not isinstance(ident.get("proof_sha256"), str)
                or not re.fullmatch(r"cbb:espn:[1-9][0-9]{0,11}", ident["event_id"])
                or rec["scout"]["read_rev"] != row["forecast"]["id"]):
            return False
        if o["platform"] == "underdog":
            # The numeric jersey proof is private to the worker. Only
            # independently reproducible direct receipts are usable here.
            return ident["cbb_binding"] == cbb_identity.binding(o, row)
        return "cbb_binding" not in ident
    except (KeyError, TypeError, AttributeError, IndexError, ValueError, OverflowError, OSError):
        return False


def _own_portraits(sport, snap, aliases, logs):
    """A research line and a linked alternate can have two display IDs for one app ID.

    Keep the app's own headshot under its own ID only. Every appearance must
    agree on the player, teams, provider fixture, clock and official fixture.
    """
    wanted = {pid: next(iter(ids)) for pid, ids in logs.items()
              if len(ids) == 1 and aliases[pid] == {pid, *ids}}
    if not wanted:
        return {}
    labels, fixtures = {}, {}
    mixed = {(item["row"].get("offer") or {}).get("player_id") for item in snap["index"].values()
             if "forecast" in (item.get("row") or {})} if sport == "cbb" else set()
    now = time.time()
    for item in snap["index"].values():
        row, rec = item.get("row") or {}, item.get("rec") or {}
        offer = row.get("offer") or {}
        pid = offer.get("player_id")
        if pid not in wanted:
            continue
        app = pid.split(":")[1]
        player, event = rec.get("player") or {}, rec.get("event") or {}
        log = row.get("research_log") or {}
        link = row.get("link") or {}
        eid = log.get("event_id")
        official = research_portraits.roster_id(sport, row, allow_link=True)
        if pid in mixed:
            fixture = tuple(offer.get(k) for k in ("observed_at", "teams", "team_name", "opponent_name", "match"))
            if not _cbb_photo_row(row, rec, now) or fixtures.setdefault(pid, fixture) != fixture:
                wanted.pop(pid)
                continue
            if "forecast" in row:
                link = row["identity"]
                eid, official = link["event_id"], link.get("player_id")
        fields = tuple(offer.get(k) for k in ("event_id", "start", "team", "opponent", "role", "player"))
        if (offer.get("sport") != sport or offer.get("platform") != app
                or rec.get("sport") != sport or (rec.get("offer") or {}).get("platform") != app
                or not all(isinstance(v, str) and v.strip() for v in fields)
                or not re.fullmatch(rf"{sport}:{app}:[1-9][0-9]{{0,11}}", fields[0])
                or fields[2] == fields[3] or "+" in fields[-1] or row.get("inferred_roster")
                or official != wanted[pid]
                or (link.get("player_id") and link.get("event_id") != eid)
                or (player.get("team"), player.get("opponent"), player.get("name")) != (*fields[2:4], fields[-1])
                or event.get("start_utc") != fields[1] or labels.setdefault(pid, (fields, eid)) != (fields, eid)
                or event.get("id") != link.get("event_id", fields[0]) or player.get("id") != link.get("player_id", pid)
                or not ((rec.get("history") or {}).get("l10") or {}).get("n")):
            wanted.pop(pid)
    if not wanted:
        return {}
    # The worker can also send an official key as a fallback for missing
    # provider art. Do not inherit an image owned by a second provider ID.
    owners = {}
    for key, raw in snap["images"].items():
        url = ic.safe_url(raw)
        if url:
            owners.setdefault(url.partition("?")[0], set()).add(key)
    out = {}
    for pid, official in wanted.items():
        url = _checked(sport, pid, snap["images"].get(pid))
        host = "static.prizepicks.com" if ":prizepicks:" in pid else "assets.underdogfantasy.com"
        if url and urlsplit(url).hostname == host and owners[url.partition("?")[0]] <= {pid, official}:
            out[pid] = [url]
    return out


def sources(sport, snap, *, ready_refs=None):
    """Map a provider photo to the exact visible player. Reject ambiguous links and URLs shared across players."""
    images = (snap or {}).get("images")
    if not isinstance(images, dict) or not images:
        return {}
    aliases, logs, events = {}, {}, {}
    for item in (snap.get("index") or {}).values():
        row = item.get("row") or {}
        offer = row.get("offer") or {}
        pid = ((item.get("rec") or {}).get("player") or {}).get("id")
        provider = offer.get("player_id")
        link = row.get("identity") or row.get("link") or {}
        linked = link.get("player_id")
        if offer.get("sport") != sport or not _identity(sport, pid) or pid != (linked or provider):
            continue
        aliases.setdefault(pid, set()).add(pid)
        source = _identity(sport, provider)
        if source and source[0] == offer.get("platform") and source[0] in ("prizepicks", "underdog"):
            aliases.setdefault(provider, set()).add(pid)
            if ready_refs is not None and sport in ("cbb", "cfb", "nhl") and linked and linked != provider:
                event = link.get("event_id")
                events.setdefault(provider, set()).add(event if isinstance(event, str) else None)
            if pid == provider and row.get("research_log"):
                official = research_portraits.roster_id(sport, row)
                # A positive tally on an unjoined record means the log passed
                # workspace_newsports._past_games, including the date checks.
                tally = ((item["rec"].get("history") or {}).get("l10") or {})
                if official and tally.get("n"):
                    logs.setdefault(pid, set()).add(official)
                    events.setdefault(pid, set()).add(row["research_log"]["event_id"])

    by_player, owners = {}, {}
    for alias, players in aliases.items():
        if len(players) != 1:
            continue
        pid = next(iter(players))
        url = _checked(sport, pid, images.get(alias))
        if url:
            owners.setdefault(url.split("?")[0], set()).add(pid)
            by_player.setdefault(pid, []).append((alias != pid, url))
    out = {pid: list(dict.fromkeys(url for _, url in sorted(urls) if len(owners[url.split("?")[0]]) == 1))
           for pid, urls in by_player.items()}
    for pid, official_ids in logs.items():
        if pid in out or len(official_ids) != 1:
            continue
        official = next(iter(official_ids))
        url = _checked(sport, official, images.get(official))
        # Never inherit another book's picture or synthesize a new URL here.
        if url and urlsplit(url).hostname in ("a.espncdn.com", "assets.nhle.com"):
            if aliases[pid] == {pid}:
                out[pid] = [url]
            elif (ready_refs is not None and aliases[pid] == {pid, official}
                  and len(events[pid]) == 1 and out.get(official) == [url]):
                # A linked line and its research-only sibling agree on
                # athlete and fixture. Reuse only an already-ready photo.
                ready_refs[pid] = official
    if sport in ("cbb", "cfb", "nhl"):
        out.update(_own_portraits(sport, snap, aliases, logs))
    return out


def period_stamp(sport, snap):
    """A private-art change or a withdrawn tab can leave public board bytes unchanged."""
    from offer_contracts import new_sports_prices as wire
    refs = (snap or {}).get("period_photo_refs")
    if (not isinstance(refs, dict) or not 0 < len(refs) <= wire.MAX_PERIOD_GROUPS
            or sport not in wire.PERIOD_SCOPE or not wire.periods_on()):
        return frozenset()
    ids = re.compile(rf"{sport}:prizepicks:[1-9][0-9]{{0,11}}")
    if not all(isinstance(k, str) and ids.fullmatch(k) for pair in refs.items() for k in pair):
        return frozenset()
    return frozenset(refs.items())


def _period_receipt(row, seen):
    """The adapter retains either a bare quote or a joined forecast, with different clocks."""
    if "forecast" not in row:
        quote = row.get("quote") or {}
        if (not row.get("join") and not row.get("identity") and quote.get("fresh") is True
                and quote.get("observed_at") == seen):
            return quote.get("expires_at")
        return None
    join = row.get("join") or {}
    ident = row.get("identity") or {}
    if (not row.get("quote") and join.get("quote_fresh") is True and join.get("quote_observed_at") == seen
            and join.get("offer_revision") and join["offer_revision"] == row["offer"].get("revision")
            and join.get("forecast_receipt_id") and join["forecast_receipt_id"] == row["forecast"].get("id")
            and re.fullmatch("[0-9a-f]{64}", str(ident.get("proof_sha256")))):
        return join.get("expires_at")
    return None


def period_siblings(sport, snap, sources):
    """Reuse only a ready full-game portrait under a worker-proven period ID.

    The public record may have a different, official player ID. Validate the
    retained records after filtering, price caps and research-log retirement.
    Never add a photo candidate or change an offer link.
    """
    from offer_contracts import new_sports_prices as wire
    if not sources or not period_stamp(sport, snap):
        return {}
    refs = snap["period_photo_refs"]
    try:
        ids = re.compile(rf"{sport}:prizepicks:[1-9][0-9]{{0,11}}")
        league_id = re.compile(rf"{sport}:{SPORTS[sport]}:[1-9][0-9]{{0,11}}")
        wanted = set(refs.values())
        if wanted.intersection(refs) or len(wanted) != len(refs):
            return {}
        now = time.time()
        feed = snap["feeds"][wire.PP]
        if feed["state"] != "ok" or not 0 <= now - wire.ts(feed["at"]) < wire.LIFE:
            return {}
        owners, fixtures, visible = defaultdict(set), defaultdict(set), defaultdict(set)
        players, official, events, bad = {}, {}, {}, set()
        bound = defaultdict(set)
        for key, raw in snap["images"].items():
            url = ic.safe_url(raw)
            if url:
                owners[url.partition("?")[0]].add(key)
        for item in snap["index"].values():
            row, rec = item["row"], item["rec"]
            o = row["offer"]
            pid = o.get("player_id")
            if pid not in refs and pid not in wanted:
                continue
            src = refs.get(pid, pid)
            try:
                p, event = rec["player"], rec["event"]
                expires = _period_receipt(row, feed["at"])
                link = row.get("identity") or row.get("link") or {}
                who = o["player"], o["team"], o["team_name"], o["role"]
                eid = o["event_id"]
                if (o["sport"] != sport or o["platform"] != wire.PP or rec["sport"] != sport
                        or rec["offer"]["platform"] != wire.PP or not expires or o["observed_at"] != feed["at"]
                        or rec["offer"]["seen_at"] != feed["at"] or rec["offer"]["revision"] != o["revision"]
                        or now >= min(wire.ts(o["start"]), wire.ts(expires), wire.ts(event["lock_utc"]))
                        or not ids.fullmatch(eid) or "+" in who[0] or row.get("inferred_roster")
                        or not all(isinstance(v, str) and v.strip() for v in who)
                        or (p["name"], p["team"], p["opponent"], p["role"]) != (*who[:2], o["opponent"], who[3])
                        or o["team"] == o["opponent"] or players.setdefault(src, who) != who
                        or len(o["teams"]) != 2 or set(o["teams"]) != {o["team"], o["opponent"]}
                        or event["start_utc"] != o["start"] or event["id"] != link.get("event_id", eid)
                        or p["id"] != link.get("player_id", pid)
                        or rec["market"]["period"] != o["scope"]
                        or o["scope"] != (wire.PERIOD_SCOPE[sport] if pid in refs else "full_game")
                        or (pid in refs and not row.get("price_ladder_only"))):
                    bad.add(src)
                    continue
                for field in ("identity", "link", "research_log"):
                    proof = row.get(field)
                    if not proof:
                        continue
                    # member.build links a game and a player independently. A game-only
                    # link can veto a conflicting game, never supply a player ID.
                    for name, mapping, key in (("player_id", official, src), ("event_id", events, (src, eid))):
                        if field == "link" and name not in proof:
                            continue
                        value = proof[name]
                        if not league_id.fullmatch(value) or mapping.setdefault(key, value) != value:
                            bad.add(src)
                fixture = eid, o["start"], o["opponent"], tuple(o["teams"])
                fixtures[pid].add(fixture)
                visible[pid].add(p["id"])
                if pid == src and link.get("event_id") and link.get("player_id"):
                    bound[src].add(fixture)
            except (KeyError, AttributeError, ValueError, TypeError, OSError, OverflowError):
                bad.add(src)  # An invalid proof blocks just this player's group.
        out = {}
        for pid, src in refs.items():
            if (src in bad or pid not in visible[pid] or pid in snap["images"] or pid in sources
                    or not fixtures[pid] <= fixtures[src]):
                continue
            url = _checked(sport, src, snap["images"].get(src))
            if (not url or urlsplit(url).hostname != "static.prizepicks.com"
                    or not owners[url.partition("?")[0]] <= {src, official.get(src)}):
                continue
            if src in visible[src] and url in sources.get(src, ()):
                out[pid] = src
                continue
            # A full-game app ID can display under both its own and an official
            # key. sources() intentionally withholds that app URL as ambiguous.
            # Only a complete same-game link can reuse the official key instead.
            athlete = official.get(src)
            if athlete not in visible[src] or not fixtures[pid] <= bound[src]:
                continue
            urls = sources.get(athlete, ())
            roster = _checked(sport, athlete, snap["images"].get(athlete))
            if url in urls or (roster and roster in urls and urlsplit(roster).hostname in ("a.espncdn.com", "assets.nhle.com")):
                out[pid] = athlete
        return out
    except (KeyError, AttributeError, ValueError, TypeError, OSError, OverflowError):
        return {}


def nhl_siblings(snap, sources):
    """Use a ready NHL headshot for another full-game market on the same app.

    A verified forecast or an exact, sealed PP ladder with a checked skater
    log must bind both the provider player and the fixture to the NHL.
    Every row for that provider ID can veto the match. No name lookup, no new
    image source and no transfer of any forecast to a price-only market.
    """
    from offer_contracts import new_sports_prices as wire
    if not sources or not snap:
        return {}
    try:
        now = time.time()
        clocks = {}
        for app in (wire.PP, wire.UD):
            if app == wire.UD and os.getenv("SCOUT_NHL_UD_PHOTO_1229", "1") != "1":
                continue
            try:
                feed = snap["feeds"][app]
                if feed["state"] == "ok" and 0 <= now - wire.ts(feed["at"]) < wire.LIFE:
                    clocks[app] = feed["at"]
            except (KeyError, TypeError, ValueError, OverflowError, OSError, AttributeError):
                continue
        if not clocks:
            return {}
        groups = defaultdict(list)
        for item in snap["index"].values():
            pid = item["row"]["offer"]["player_id"]
            origin = _identity("nhl", pid)
            if origin and origin[0] in clocks:
                groups[(origin[0], pid)].append(item)
        out, owners = {}, None
        allow_quotes = os.getenv("SCOUT_NHL_PP_PHOTO_1229", "1") == "1"
        for (app, pid), group in groups.items():
            if (len(group) < 2 or pid in sources
                    or not any(x["rec"]["player"]["id"] == pid for x in group)):
                continue
            try:
                built = None
                if not any("identity" in x["row"] for x in group):
                    if app != wire.PP or not allow_quotes:
                        continue
                    built = snap["built_at"]
                    if not wire.ts(clocks[app]) <= built <= now < built + wire.ANALYSIS_LIFE:
                        continue
                athlete = _nhl_bound(group, pid, clocks[app], now, wire, app, built)
                if not athlete:
                    continue
                url = _checked("nhl", athlete, snap["images"].get(athlete))
                if not url or url not in sources.get(athlete, ()) or urlsplit(url).hostname != "assets.nhle.com":
                    continue
                if built is not None:
                    if owners is None:
                        owners = defaultdict(set)
                        for key, raw in snap["images"].items():
                            if isinstance(raw, str):
                                owners[raw.partition("?")[0]].add(key)
                    if owners[url.partition("?")[0]] != {athlete}:
                        continue
                out[pid] = athlete
            except (KeyError, AttributeError, ValueError, TypeError, OSError, OverflowError):
                continue
        return out
    except (KeyError, AttributeError, ValueError, TypeError, OSError, OverflowError):
        return {}


def _nhl_pp_photo_row(item, pid, now, wire, built):
    """Validate an ungraded standard quote or the linked alternative corroborating it.

    The adapter already checked the analysis seal and the games before deriving
    the tally. Only the official image key may cross between these two records.
    """
    row, rec = item["row"], item["rec"]
    o, q, link = row["offer"], row["quote"], row["link"]
    event, shown = rec["event"], rec["offer"]
    at = wire.ts(q["evaluated_at"])
    if (item["offer"] != o or row.get("no_forecast") != "stat_not_graded" or "missing_reason" in q
            or any(k in row for k in ("forecast", "join", "identity", "_nhl_reference", "nhl_peer", "source_lock"))
            or rec.get("research_only") is not True or rec.get("slip_ok") is not False
            or shown.get("revision_kind") != "exact" or rec["market"]["line_type"] != o["variant"]
            or event["status"] != "scheduled" or event["lock_utc"] != o["start"] or event["teams"] != o["teams"]
            or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,11}", link["event_id"])
            or not built <= at <= now or shown["expires_at"] != q["expires_at"]
            or wire.ts(q["expires_at"]) > min(wire.ts(o["start"]), wire.ts(o["observed_at"]) + wire.LIFE)
            or not wire.valid(o)):
        return False
    # The provider-only revision in sports.new_sports.offers includes
    # the exact description. Accept only a literal full-game opponent.
    raw = {k: v for k, v in o.items() if k not in ("revision", "observed_at", "opponent_name")}
    raw.update(identity_status="provider_only", source_description=o["opponent"])
    if hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest() != o["revision"]:
        return False
    if rec["player"]["id"] == pid:
        return (set(link) == {"event_id"} and o["variant"] == "standard" and "price_ladder_only" not in row
                and "research_log" not in row and not rec["history"].get("l10"))
    return (at == built and row.get("price_ladder_only") is True and set(link) == {"event_id", "player_id"}
            and o["variant"] in wire.ladders.TYPES
            and research_portraits.roster_id("nhl", row, allow_link=True) == rec["player"]["id"]
            and 0 < rec["history"]["l10"]["n"] == min(10, len(row["research_log"]["games"]))
            and bool(wire.public(item["price_data"], o, now, wire.ts(q["expires_at"]))))


def _nhl_bound(group, pid, seen, now, wire, app, built=None):
    fixture, proof, players, games = None, None, set(), set()
    labels, markets = set(), set()
    for item in group:
        row, rec = item["row"], item["rec"]
        o, p, event, shown = row["offer"], rec["player"], rec["event"], rec["offer"]
        expires = _period_receipt(row, seen)
        identity = row.get("identity") or {}
        link = identity or row.get("link") or {}
        fields = (o["event_id"], o["start"], o["team"], o["opponent"], o["player"], o["role"])
        if (not expires or o["sport"] != "nhl" or rec["sport"] != "nhl"
                or o["platform"] != app or shown["platform"] != app or o["player_id"] != pid
                or (app == wire.UD and row.get("price_ladder_only"))
                or o["scope"] != "full_game" or rec["market"]["period"] != "full_game"
                or o["observed_at"] != seen or shown["seen_at"] != seen
                or not o["revision"] or shown["revision"] != o["revision"]
                or shown["offer_id"] != row["row_id"] or row["row_id"] != wire.rid(o)
                or shown["line"] != o["line"] or rec["market"]["stat"] != o["stat"]
                or row.get("inferred_roster") or (row.get("link") and identity)
                or not all(isinstance(v, str) and v.strip() for v in fields)
                or not re.fullmatch(r"nhl:" + app + r":[1-9][0-9]{0,11}", o["event_id"])
                or o["team"] == o["opponent"] or "+" in o["player"]
                or len(o["teams"]) != 2 or set(o["teams"]) != {o["team"], o["opponent"]}
                or (p["team"], p["opponent"], p["name"], p["role"]) != fields[2:]
                or p["id"] != link.get("player_id", pid) or event["start_utc"] != o["start"]
                or event["id"] != link.get("event_id", o["event_id"])
                or now >= min(wire.ts(o["start"]), wire.ts(expires), wire.ts(event["lock_utc"]))
                or (fixture and fields != fixture)):
            return None
        fixture = fields
        if built is not None:
            if not _nhl_pp_photo_row(item, pid, now, wire, built):
                return None
            labels.add((o["team_name"], o["opponent_name"], o["match"], tuple(o["teams"])))
            if len(labels) != 1 or o["stat"] in markets:
                return None
            markets.add(o["stat"])
            if p["id"] != pid:
                proof = p["id"]
        elif identity:
            if (identity["source"] != "nhl" or not row.get("forecast")
                    or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,11}", identity["player_id"])
                    or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,11}", identity["event_id"])):
                return None
            proof = identity["player_id"]
        elif p["id"] == pid and not (row.get("price_ladder_only") is True
                                      or row["quote"].get("missing_reason") == "refresh_pending"):
            return None
        for reference in (link, row.get("research_log") or {}):
            if "player_id" in reference:
                players.add(reference["player_id"])
            if "event_id" in reference:
                games.add(reference["event_id"])
    return proof if proof and players == {proof} and len(games) == 1 else None


def _cbb_ladder_athlete(group, pid, seen, built, now, analysis):
    """Only a currently linked, sealed PP alternative can authorize the ESPN file.

    A pending standard's carried results can veto a conflict, never prove identity.
    No games, player links or offer fields are replaced.
    """
    from offer_contracts import new_sports_prices as wire, pp_final
    fixture, claims, markets = set(), set(), set()
    proof = None
    for item in group:
        row, rec = item["row"], item["rec"]
        o, q, log = row["offer"], row["quote"], row["research_log"]
        p, event, shown = rec["player"], rec["event"], rec["offer"]
        expires = _period_receipt(row, seen)
        checked = wire.ts(q["evaluated_at"])
        labels = tuple(o[k] for k in ("event_id", "start", "team", "team_name", "opponent", "opponent_name", "match", "player", "role"))
        earliest = analysis if row.get("price_ladder_only") is True else built
        if (not expires or not earliest <= checked <= now < wire.ts(expires) <= min(wire.ts(o["start"]), wire.ts(seen) + wire.LIFE)
                or item["until"] != wire.ts(expires) or item["offer"] != o or o["sport"] != "cbb" or rec["sport"] != "cbb"
                or o["platform"] != wire.PP or o["player_id"] != pid or not wire.valid(o)
                or not re.fullmatch(r"cbb:prizepicks:[1-9][0-9]{0,11}", o["event_id"])
                or not all(isinstance(v, str) and v.strip() for v in labels) or "+" in o["player"]
                or any(k in row for k in ("identity", "forecast", "join", "inferred_roster", "source_lock"))
                or row.get("price_ladder_only") is not rec.get("price_ladder_only")
                or ("price_ladder_only" not in row and not _cbb_photo_row(row, rec, now))
                or rec["research_only"] is not True or rec["slip_ok"] is not False or shown["revision_kind"] != "exact"
                or (shown["platform"], shown["offer_id"], shown["revision"], shown["line"], shown["expires_at"]) !=
                   (wire.PP, wire.rid(o), o["revision"], o["line"], expires)
                or row["row_id"] != shown["offer_id"] or o["observed_at"] != seen or shown["seen_at"] != seen
                or p["key"] != p["id"] or event["id_kind"] != ("provider" if p["id"] == pid else "canonical")
                or (p["name"], p["team"], p["opponent"], p["role"]) != (o["player"], o["team"], o["opponent"], o["role"])
                or (event["status"], event["start_utc"], event["lock_utc"], event["teams"]) !=
                   ("scheduled", o["start"], o["start"], o["teams"])
                or rec["market"]["stat_label"] != o["label"] or o["scope"] != "full_game"
                or (rec["market"]["stat"], rec["market"]["period"], rec["market"]["line_type"]) !=
                   (o["stat"], o["scope"], o["variant"]) or (log["stat"], log["scope"]) != (o["stat"], o["scope"])
                or not isinstance(log["games"], list) or not 0 < len(log["games"]) <= 20
                or rec["history"]["l10"]["n"] != min(10, len(log["games"])) or o["stat"] in markets):
            return None
        # Reproduce the original PP revision only for a literal full-game opponent.
        raw = {k: v for k, v in o.items() if k not in ("revision", "observed_at", "opponent_name")}
        raw.update(identity_status="provider_only", source_description=o["opponent"])
        if hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest() != o["revision"]:
            return None
        markets.add(o["stat"])
        fixture.add((labels, tuple(o["teams"])))
        claims.add((log["player_id"], log["event_id"]))
        if len(claims) != 1 or len(fixture) != 1:
            return None
        if p["id"] == pid:
            if ("link" in row or "price_ladder_only" in row or event["id"] != o["event_id"]
                    or row["no_forecast"] != "no_forecast" or q.get("missing_reason") != "refresh_pending"
                    or o["variant"] != "standard" or set(o["sides"]) != {"over", "under"}
                    or set(log) != {"player_id", "event_id", "scope", "stat", "games", "history_at"}
                    or wire.ts(log["history_at"]) != analysis):
                return None
            continue
        if (row["no_forecast"] != "stat_not_graded" or row["link"] != {"player_id": p["id"], "event_id": event["id"]}
                or research_portraits.roster_id("cbb", row, allow_link=True) != p["id"]):
            return None
        if row.get("price_ladder_only") is True:
            if (o["variant"] not in wire.ladders.TYPES or checked != analysis or "missing_reason" in q
                    or set(log) - {"player_id", "event_id", "scope", "stat", "games", "point"}
                    or not wire.public(item["price_data"], o, now, wire.ts(expires))):
                return None
            proof = p["id"]
        elif not ("price_ladder_only" not in row and q.get("missing_reason") == "forecast_not_ok"
                  and o["variant"] == "standard" and pp_final.matches(row, rec)):
            return None
    return proof


def _cbb_ladder_siblings(snap, sources, *, analysis=None):
    from offer_contracts import new_sports_prices as wire
    try:
        now, built, feed = time.time(), snap["built_at"], snap["feeds"][wire.PP]
        seen = feed["at"]
        renewed = analysis is not None
        if renewed:
            if (not analysis < built == wire.ts(seen) or now >= analysis + wire.ANALYSIS_LIFE
                    or wire.ts(snap["coverage"]["history_at"]) != analysis):
                return {}
        else:
            analysis = built
        if (not snap.get("portrait_gen") or not wire.enabled(wire.PP) or feed["state"] != "ok"
                or not wire.ts(seen) <= built <= now < built + wire.ANALYSIS_LIFE
                or now >= min(wire.ts(seen) + wire.LIFE, snap["price_due"], snap["open_until"],
                              snap.get("history_until", float("inf")))):
            return {}
        # Only inspect mixed groups with an exact current pending result. The
        # other app and older worker publications never supply an identity.
        wanted = set()
        for item in snap["index"].values():
            row = item["row"]
            at = (row.get("research_log") or {}).get("history_at")
            if (at and row["offer"]["platform"] == wire.PP and wire.ts(at) == analysis
                    and (row.get("quote") or {}).get("missing_reason") == "refresh_pending"):
                wanted.add(row["offer"]["player_id"])
        if not wanted:
            return {}
        groups, aliases, owners = defaultdict(list), defaultdict(set), defaultdict(set)
        for key, item in snap["index"].items():
            pid = item["row"]["offer"]["player_id"]
            visible = item["rec"]["player"]["id"]
            if visible in wanted and visible != pid:
                return {}
            if (_identity("cbb", pid) or (None,))[0] == wire.PP:
                if pid in wanted:
                    if key != (wire.PP, item["row"]["row_id"]):
                        return {}
                    groups[pid].append(item)
                aliases[visible].add(pid)
        for key, raw in snap["images"].items():
            url = ic.safe_url(raw)
            if url:
                owners[url.partition("?")[0]].add(key)
        out = {}
        for pid, group in groups.items():
            if (pid in sources or not any(x["rec"]["player"]["id"] == pid for x in group)
                    or not any(x["row"].get("price_ladder_only") for x in group)):
                continue
            try:
                player = _cbb_ladder_athlete(group, pid, seen, built, now, analysis)
                if not player or aliases[player] != {pid}:
                    continue
                url = _league_url("cbb", player.split(":")[-1])
                own = _checked("cbb", pid, snap["images"].get(pid))
                listed = sources.get(player) == [url] and snap["images"].get(player) == url and owners[url] == {player}
                # A canonical ESPN player with no extra artwork already has
                # exactly this one local candidate. Never borrow a book image.
                canonical = renewed and player not in sources and player not in snap["images"] and not owners[url]
                if ((listed or canonical) and own and urlsplit(own).hostname == "static.prizepicks.com"
                        and owners[own.partition("?")[0]] == {pid}):
                    out[pid] = player
            except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError, OSError):
                continue
        return out
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
        return {}


def bind_cbb_renewals(snap):
    """Only this publication's sealed, unchanged alternatives, on their original analysis clock."""
    from offer_contracts import new_sports_prices as wire
    snap.pop("cbb_portraits", None)
    if os.getenv("SCOUT_CBB_PP_PHOTO_1229", "1") != "1" or os.getenv("SCOUT_CBB_RENEWED_PHOTO_1229", "1") != "1":
        return
    try:
        at = wire.ts((snap.get("coverage") or {}).get("history_at"))
    except (AttributeError, TypeError, ValueError, OSError, OverflowError):
        return
    if not at or not at < snap["built_at"] < at + wire.ANALYSIS_LIFE or time.time() >= at + wire.ANALYSIS_LIFE:
        return
    links = _cbb_ladder_siblings(snap, sources("cbb", snap), analysis=at)
    if links:
        snap["cbb_portraits"] = (snap["portrait_gen"], at + wire.ANALYSIS_LIFE, tuple(links.items()))


def cbb_renewals(snap):
    proof = (snap or {}).get("cbb_portraits")
    if (proof and proof[0] == snap.get("portrait_gen") and snap["built_at"] <= time.time() < proof[1]
            and os.getenv("SCOUT_CBB_PP_PHOTO_1229", "1") == os.getenv("SCOUT_CBB_RENEWED_PHOTO_1229", "1") == "1"):
        return proof[2]
    return ()


def college_siblings(sport, snap, sources):
    """Fresh quote-only siblings of an already verified athlete in this exact provider fixture.

    Only an app's own player and event IDs establish the link. Never infer from names,
    accept conflicting rows, or use the pending line's history, forecast or art.
    """
    if sport not in ("cbb", "cfb") or not sources:
        return {}
    pending, proven, joined, blocked, labels = set(), set(), {}, set(), {}
    for item in ((snap or {}).get("index") or {}).values():
        row = item.get("row") or {}
        o = row.get("offer") or {}
        pid, app = o.get("player_id"), o.get("platform")
        source = _identity(sport, pid)
        if (o.get("sport") != sport or app not in ("prizepicks", "underdog")
                or not source or source[0] != app):
            continue
        fields = tuple(o.get(k) for k in ("event_id", "start", "team", "opponent", "role", "player"))
        if (not all(isinstance(v, str) and v.strip() for v in fields)
                or not re.fullmatch(rf"{sport}:{app}:[1-9][0-9]{{0,11}}", fields[0])
                or "+" in fields[-1] or labels.setdefault(pid, fields) != fields):
            blocked.add(pid)
            continue
        displayed = ((item.get("rec") or {}).get("player") or {}).get("id")
        if displayed == pid:
            quote = row.get("quote") or {}
            if (quote.get("fresh") is True and quote.get("missing_reason") == "refresh_pending"
                    and not any(row.get(k) for k in ("link", "identity", "forecast", "research_log"))):
                pending.add(pid)
            else:
                blocked.add(pid)
            continue
        ident, join = row.get("identity") or {}, row.get("join") or {}
        event, athlete = ident.get("event_id"), ident.get("player_id")
        if not ident and row.get("link"):
            event, athlete = row["link"].get("event_id"), row["link"].get("player_id")
        if (displayed != athlete or not _identity(sport, athlete) or not athlete.startswith(sport + ":espn:")
                or not isinstance(event, str) or not re.fullmatch(rf"{sport}:espn:[1-9][0-9]{{0,11}}", event)
                or joined.setdefault(pid, (athlete, event)) != (athlete, event)):
            blocked.add(pid)
            continue
        if (ident and not row.get("inferred_roster") and re.fullmatch("[0-9a-f]{64}", str(ident.get("proof_sha256")))
                and join.get("quote_fresh") is True and o.get("revision") and join.get("offer_revision") == o["revision"]
                and join.get("forecast_receipt_id") and join["forecast_receipt_id"] == (row.get("forecast") or {}).get("id")):
            official = _league_url(sport, athlete.split(":")[-1])
            if sources.get(athlete) == [official]:
                proven.add(pid)
    out = {pid: joined[pid][0] for pid in (pending & proven) - blocked}
    if sport == "cbb" and os.getenv("SCOUT_CBB_PP_PHOTO_1229", "1") == "1":
        for pid, player in _cbb_ladder_siblings(snap, sources).items():
            out.setdefault(pid, player)
    return out


def published(sport):
    """The exact retained board, without refreshing the shared result or opening a connection.

    None means no bound publication. An empty dict withdraws a previously published list.
    """
    import workspace_newsports as board
    snap = board._SNAP.get(sport)
    if not snap or "portrait_gen" not in snap:
        return None
    now = board.time.time()
    limit = min(snap["built_at"] + board.SNAPSHOT_MAX_AGE_S, snap["open_until"],
                snap.get("price_due", snap["good_until"]), snap.get("history_until", float("inf")))
    if sport not in board.enabled() or not snap["built_at"] <= now < limit or not snap["index"]:
        return {}
    if snap["price_flags"] != board._price_flags(sport):
        return {}
    return snap


def retained(snap, record):
    """A delayed first page cannot borrow a different quote's local file."""
    offer = record.get("offer") or {}
    match = snap["index"].get((offer.get("platform"), offer.get("offer_id")))
    if not match:
        return False
    current = match["rec"]
    return (all(offer.get(k) == current["offer"].get(k) for k in ("revision", "seen_at", "line"))
            and all((record.get("event") or {}).get(k) == current["event"].get(k)
                    for k in ("id", "start_utc", "lock_utc"))
            and all((record.get("player") or {}).get(k) == current["player"].get(k)
                    for k in ("id", "name", "team", "role", "opponent")))


def ready_key(sport, pid, extra):
    """Exact local key only. Do not run any profile discovery on the publication path."""
    who = _identity(sport, pid)
    if who and (who[0] == SPORTS[sport] or (extra or {}).get(pid)):
        return "p", sport, who[0] + who[1]
    return None


def candidates(sport, pid, extra, name=None):
    identity = _identity(sport, pid)
    if not identity:
        return None, None
    source, ident = identity
    key = ("p", sport, source + ident)
    urls = list((extra or {}).get(pid, ()))
    if source == SPORTS[sport]:
        if sport in ("valorant", "cod"):
            profile = img_profiles.lookup(key, ident, name, urls)
            if profile:
                urls.append(profile)
            return key, urls  # after a restart a stored portrait may be ready before the next lookup
        league = _league_url(sport, ident)
        if league and league not in urls:
            urls.append(league)
    return (key, urls) if urls else (None, None)
