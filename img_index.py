"""Which pictures belong to which board player, by EXACT ids only (v3 cards; img_cache.py stores and serves the files).

Per sport, from the board snapshot members already get (read only; nothing in the board payload changes):
  cs2     HLTV photo / logo by the exact HLTV player / team id (owner 2026-12-03 "HLTV photos and logos"; never BO3.gg, owner
          2026-11-20). The board record carries a BO3.gg player id and team names only, so img_hltv.py resolves nick + team to
          the one HLTV player with recent maps for that HLTV team id (stricter than the projection's lookup) and reads the
          signed URL from a stored match page - in the warmer thread. Here: memory only. "p" stays keyed by the record's own
          player.id (what the card's line doc carries); the picture file is named by the HLTV id. Both teams' logos.
  nba/nfl player.id "nba:player:espn:<id>" -> the ESPN headshot; player.team_abbr (the ESPN abbreviation) -> the ESPN logo.
  soccer  ESPN headshot only for a resolved "soccer:player:espn:<id>"; then the PrizePicks picture for the offer's own
  tennis  PrizePicks / Underdog player id (the sports service sends a per-player map, placeholders and shared art already removed).
  lol/dota  exact IDs and provider-specific art from img_esports.

index(srv, sport) -> JSON bytes: {"p": {player.id: [headshot url, team logo url, team text]}, "n": {name: player.id}, "tn": {team: logo url}}
("" where not ready) with READY pictures only, so a card never asks for a file that is not there. A name maps only when exactly one board player has
it. Built once per board body / picture version (single flight per sport, never waited on: while one request builds, the others
get the last list, or an empty one before the first build) and served with the board's own ETag rules.

first(srv, sport, records, snap) -> the same three maps for the first page's players only, read from the built list or, right after
a start, from the files on disk. It never builds, registers or queues anything (instant-1222).
"""
from functools import lru_cache
import json
import os
import re
import stat
import threading
import time

import img_cache as ic
import img_newsports
import img_restart
import major_portraits

ESPN_ID = re.compile(r"^(nba|nfl|soccer|tennis):player:espn:(\d{1,12})$")
PP_ID = re.compile(r"^(soccer|tennis):prizepicks:(\d{1,12})$")
UD_ID = re.compile(r"^(soccer|tennis):underdog:([0-9]{1,12}|[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})$")
SOCCER_TEAM = re.compile(r"^soccer:team:espn:(\d{1,10})$")
MIN_REBUILD_S = 15

_LOCK = threading.Lock()
_SPORT_LOCKS = {s: threading.Lock() for s in ic.SPORTS}
_SEEKING_MAJOR = set()                     # owns the sport lock, no served board yet
_MEMO = {}                                 # sport -> (body id, picture version, built at, bytes)
_COLD_CFB = None                           # generation and bounded local keys only, never the board
_ROSTER_RETRY = ("cfb", "cbb", "nhl")
_BUILDING_ROSTER = {}                      # sport -> generation that owns the current build


class _Partial(bytes):
    """Memory-only preview with at least one unseen file for a current candidate."""


class Warming(bytes):
    """A transient HTTP response, never a completed list or a reusable ETag."""


# ---------------------------------------------------------------------------------------------------------------- per sport
def _snap(srv, sport):
    import workspace_api
    if sport == "lol":
        return workspace_api._adapter(sport).snapshot(srv)
    if sport == "cs2":
        return workspace_api.snapshot(srv)
    if sport in ("nba", "nfl"):
        public = major_portraits.published(srv, sport, time.time())
        if public is not None:
            return public
    snap = workspace_api._adapter(sport).snapshot(srv, sport)
    if sport in ("nba", "nfl"):
        # The primary feed omits period and provider-only rows. Reuse the already-built
        # member view, never initiate an additional inventory call from an image request.
        import workspace_listings
        view = workspace_listings.LIVE.get(sport) if workspace_listings.enabled() else None
        if view and view.get("body") and view.get("gen") == (snap or {}).get("gen") and view.get("stop", 0) > time.time():
            images = dict(view.get("images") or {})
            images.update((snap or {}).get("images") or {})
            return dict(snap or {}, body=view["body"], images=images, period_portraits=view.get("period_portraits"))
    return snap


def _records(srv, sport):
    """-> (body object, records list, offer index or None) from the sport's current snapshot, or (None, [], None)."""
    return _snapshot_records(_snap(srv, sport))


def _snapshot_records(snap):
    if not snap or not snap.get("body"):
        return None, [], None
    body = snap["body"]
    if snap.get("token") and "portrait_rows" in snap:
        return body, major_portraits.records(snap["portrait_rows"]), snap
    if snap.get("portrait_gen"):
        return body, _roster_records(snap), snap
    try:
        recs = json.loads(body).get("records") or []
    except ValueError:
        recs = []
    return body, _once_each(recs), snap


def _once_each(recs):
    """A board names one player on dozens of lines: 12,168 lines of an NFL board are 656 different players, teams and matches. The
    list below needs each of those once, in the order they stand last (the last line of a player decides his picture)."""
    rows = [major_portraits.row(r) for r in recs if isinstance(r, dict) and r.get("sport") in ("nba", "nfl")]
    if not rows or len(rows) != len(recs) or None in rows or len({r["sport"] for r in recs}) != 1:
        return recs                                      # another sport, or a line this short form cannot say: every line, as before
    distinct = list(dict.fromkeys(reversed(rows)))
    distinct.reverse()
    return major_portraits.records(distinct)


def _duo(sport, pid, links):
    """Composite art has its own cache namespace, never an individual athlete ID."""
    import hashlib
    if (pid.startswith(sport + ":prizepicks:") and isinstance(links, list) and len(links) == 1
            and isinstance(links[0], str) and re.fullmatch(
                r"https://static\.prizepicks\.com/images/players/CMBO_group_[A-Za-z0-9_-]{12,80}\.webp", links[0])):
        token = "duo" + hashlib.sha256((pid + "|" + links[0]).encode()).hexdigest()[:32]
        return ("p", sport, token), links
    return None, None


# The books write NYK, SAS, GSW; ESPN writes NY, SA, GS. Kept apart, one team had two pictures, and a name with two pictures is left out
# of the list ("tn"): those teams had no crest in the card's match strip (launch-1224).
ESPN_ABBR = {"nba": {"nyk": "ny", "sas": "sa", "gsw": "gs", "nop": "no", "uta": "utah", "was": "wsh", "pho": "phx", "brk": "bkn", "cho": "cha"},
             "nfl": {"was": "wsh", "jac": "jax", "la": "lar", "arz": "ari", "blt": "bal", "clv": "cle", "hst": "hou"}}


def _candidates(sport, rec, extra):
    """-> (player key, [urls]), (team key, [urls], team text) for one record. Exact ids only."""
    pl = rec.get("player") or {}
    pid = str(pl.get("id") or "")
    pkey = purls = tkey = turls = None
    tname = pl.get("team") or ""
    if sport not in ic.SPORTS:
        pass
    elif sport in ("lol", "dota"):
        pkey, purls = (extra or {}).get(pid) or (None, None)
    elif sport == "cs2":                               # exact HLTV ids: _cs2() (build() never comes here for CS2)
        pass
    elif sport in img_newsports.SPORTS:
        pkey, purls = img_newsports.candidates(sport, pid, extra, pl.get("name"))
    elif sport in ("nba", "nfl"):
        m = ESPN_ID.match(pid)
        if m and m.group(1) == sport:
            pkey, purls = ("p", sport, m.group(2)), [ic.espn_headshot(sport, m.group(2))]
        pair = " + " in str(pl.get("name") or "")
        if pair:
            return _duo(sport, pid, (extra or {}).get(pid)), (None, None, tname)
        if pid.startswith(sport + ":"):
            links = (extra or {}).get(pid)
            if isinstance(links, list):
                links = [u for u in links[:2] if isinstance(u, str) and "cmbo_group" not in u.lower() and
                         (u.startswith(("https://static.prizepicks.com/", "https://assets.underdogfantasy.com/player-images/" + sport + "/"))
                          or (not pkey and pid.startswith((sport + ":underdog:", sport + ":prizepicks:"))
                              and re.fullmatch(r"https://a\.espncdn\.com/i/headshots/" + sport + r"/players/full/[1-9][0-9]{0,11}\.png", u)))
                         and ic.safe_url(u)]
                if links:
                    if not pkey:
                        # Keep different providers' opaque identifiers distinct, including across refreshes.
                        import hashlib
                        pkey = ("p", sport, "src" + hashlib.sha256(pid.encode()).hexdigest()[:32])
                    purls = (purls or []) + links
        ab = str(pl.get("team_abbr") or "").lower()
        if re.fullmatch(r"[a-z]{2,4}", ab):
            own = ESPN_ABBR.get(sport, {}).get(ab, ab)     # one picture a team, whichever book's letters the record carries
            tkey, turls = ("t", sport, own), [ic.espn_logo(sport, u) for u in dict.fromkeys((own, ab))]
    else:                                              # soccer / tennis
        if sport == "soccer" and (rec.get("market") or {}).get("stat") == "goalie_saves_combo":
            links = [url for source, url in (extra or {}).get(pid, ()) if source == pid]
            return _duo(sport, pid, links), (None, None, tname)
        urls, token = [], None
        m = ESPN_ID.match(pid)
        if m and m.group(1) == sport:
            urls.append(ic.espn_headshot(sport, m.group(2)))
            token = "e" + m.group(2)
        for source, url in (extra or {}).get(pid, ()):
            if "cmbo_group" in url.lower():
                continue
            urls.append(url)
            if token is None:
                pp = PP_ID.fullmatch(source)
                token = "pp" + pp[2] if pp else "ud" + UD_ID.fullmatch(source)[2]
        if urls and token:
            pkey, purls = ("p", sport, token), urls
        tm = SOCCER_TEAM.match(str(rec.get("_team_id") or ""))
        if sport == "soccer" and tm:
            tkey, turls = ("t", "soccer", tm.group(1)), [ic.espn_logo("soccer", tm.group(1))]
    return (pkey, purls), (tkey, turls, tname)


def _cs2(rec, memo):
    """-> (headshot url, team logo url, opponent logo url) for one CS2 record, "" where not ready. Exact HLTV ids, resolved in
    the background (img_hltv): memory only here. One lookup per player / team per build (a board has several rows a player)."""
    import img_hltv
    if not img_hltv.on():                              # SCOUT_IMG_HLTV=0: no lookup is queued, no CS2 picture is listed
        return "", "", ""
    pl = rec.get("player") or {}

    def listed(kind, hid):
        key = (kind, "cs2", str(hid))
        if key not in memo:
            urls = img_hltv.art(kind, hid)
            if urls:
                ic.register(key, urls)
            meta = ic.ready(key)                       # a stored file is listed while its URL is not known again yet (a restart)
            memo[key] = ic.url_path(key, meta[0]) if meta else ""
        return memo[key]

    def team_logo(name):
        name = str(name or "").strip()
        k = ("team", name)
        if k not in memo:
            tid = img_hltv.team(name) if name else None
            memo[k] = listed("t", tid) if tid else ""
        return memo[k]

    name, tname = str(pl.get("name") or "").strip(), str(pl.get("team") or "").strip()
    native = img_restart.native(rec)
    pid = str(pl.get("id") or "") if native else None
    k = ("player", name, tname, pid)
    if k not in memo:
        hid = img_hltv.player(name, tname) if name and tname else None
        # A file can outlive its resolved identity or a rejected shared image.
        if native and hid and not img_restart.belongs(hid, pid, name, tname):
            hid = None
        memo[k] = listed("p", hid) if hid else ""
    return memo[k], team_logo(tname), team_logo(pl.get("opponent"))


def _soccer_lead(snap, record, now):
    """Only a currently open, exact alternate that was admitted on this board."""
    import workspace_expansion_ladder as ladder
    try:
        shown = record["offer"]
        key = shown["platform"], shown["offer_id"]
        card = (snap.get("pending_cards") or {}).get(key)
        if not card or key in (snap.get("index") or {}) or not ladder.open_card(card, "soccer", now):
            return None
        native, original = card["offer"], card["rec"]
        identity = card["research"]["identity"]
        actor, event = record["player"], record["event"]
        if actor["id"] == native["player_id"]:
            if event["id"] != native["event_id"]:
                return None
        else:
            # A provider source can supply an official fallback only if
            # this exact current quote has a verified identity binding.
            proof = card["research"].get("fixture_binding")
            if (not proof or not ESPN_ID.fullmatch(actor["id"]) or not actor["id"].startswith("soccer:")
                    or proof != ladder.expansion_context.binding(native)):
                return None
        if (key != ("prizepicks", ladder._id(native["offer_id"])) or record["sport"] != "soccer"
                or original["player"] != actor or original["event"] != event or original["offer"] != shown
                or original["market"] != record["market"] or not PP_ID.fullmatch(native["player_id"])
                or not native["player_id"].startswith("soccer:")
                or native["revision"] != shown["revision"] or native["line"] != shown["line"]
                or native["observed_at"] != shown["seen_at"] or native["stat"] != record["market"]["stat"]
                or native["scope"] != record["market"]["period"] or native["team"] != actor["team"]
                or native["player"] != (actor.get("feed_name") or actor["name"])
                or native.get("role") != actor.get("role") or not actor.get("role")
                or identity["player_id"] != actor["id"] or identity["event_id"] != event["id"]
                or original["inventory_until"] != record["inventory_until"]
                or now >= min(record["inventory_until"], ladder._ts(event["lock_utc"]))):
            return None
        return card
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError, OSError):
        return None


def _soccer_stamp(snap, now):
    """A current price can have an image change without any public byte change."""
    art, deadlines = set(), []
    for key, item in (snap.get("pending_cards") or {}).items():
        rec = item.get("rec") or {}
        if not rec.get("price_ladder_only") or not isinstance(rec.get("inventory_until"), (float, int)):
            continue
        if now >= rec["inventory_until"]:
            continue
        deadlines.append((rec["inventory_until"], str((rec.get("player") or {}).get("id") or "")))
        if isinstance(item.get("portrait"), str) and _soccer_lead(snap, rec, now):
            art.add((key, item["offer"]["player_id"], item["portrait"]))
    return frozenset(art), tuple(sorted(deadlines))


def _open_soccer_rows(recs):
    now = time.time()
    return [r for r in recs if not r.get("price_ladder_only")
            or (isinstance(r.get("inventory_until"), (float, int)) and now < r["inventory_until"])]


def _expired_soccer(sport, hit):
    return (sport == "soccer" and isinstance(hit[1], tuple) and len(hit[1]) == 4
            and hit[1][3] and time.time() >= hit[1][3][0][0])


def _unexpired_list(hit):
    """Keep unaffected local faces while a newly locked alternate is removed."""
    now = time.time()
    expired = {pid for end, pid in hit[1][3] if now >= end}
    data = json.loads(hit[3])
    for pid in expired:
        data["p"].pop(pid, None)
    data["n"] = {name: pid for name, pid in data["n"].items() if pid not in expired}
    return json.dumps(data, separators=(",", ":"), sort_keys=True).encode()


def _tour_portrait(item, record, raw, now):
    """A resolved singles row keeps its own app artwork, never a name or guessed tour URL."""
    from workspace_expansion import _fixture_clock, shown_name
    import workspace_expansion_ladder as ladder
    from offer_contracts import tennis_player_log as tennis
    try:
        native, facts = item["offer"], item["research"]
        identity, fixture = facts["identity"], facts["event"]
        actor, event, shown = record["player"], record["event"], record["offer"]
        match = re.fullmatch(r"(atp|wta):player:(espn|365scores):[1-9][0-9]{0,19}", actor["id"])
        if not match or not isinstance(raw, str) or not raw.startswith("https://"):
            return False
        tour, source = match.groups()
        competition = tour if source == "espn" else {"atp": "atp_challenger", "wta": "wta125"}[tour]
        if source == "espn":
            if not tennis.tour_event(event["id"], tour) or not tennis.on_tour(native, tour):
                return False
        elif not re.fullmatch(tour + ":365scores:" + competition + r":[1-9][0-9]{0,19}:[1-9][0-9]{0,19}", event["id"]):
            return False
        app = native["platform"]
        if (any(mark in raw.lower() for mark in ("placeholder", "avatar", "silhouette", "default", "logo", "cmbo_", ".."))
                or not tennis.provider_id(native["event_id"], app)
                or not tennis.provider_id(native["player_id"], app, player=True)):
            return False
        if app == "underdog":
            uid = native["player_id"].split(":")[-1]
            level = "ATP Challenger" if tour == "atp" else "WTA 125K"
            if source == "365scores" and not re.match(r"^(?:[0-9]{4} )?" + level + " ", native["competition"]):
                return False
            if (native.get("tour") != tour or native.get("team") or native.get("role")
                    or not re.fullmatch(r"https://assets\.underdogfantasy\.com/player-images/tennis/[a-zA-Z0-9_-]*"
                                        + uid + r"\.(?:png|jpe?g|webp)", raw)):
                return False
        else:
            if native.get("role") != "Player" or native.get("team") != native["player"]:
                return False
            if not (raw.startswith(("https://static.flashscore.com/", "https://www.atptour.com/"))
                    or re.fullmatch(r"https://static\.prizepicks\.com/images/(?:manual|players)/"
                                    r"[\w .'-]+\.(?:png|jpe?g|webp)", raw)):
                return False
        return (native["sport"] == "tennis" and app == shown["platform"] and native.get("tour") in (None, tour)
                and identity["player_id"] == actor["id"] == actor["key"]
                and identity["event_id"] == fixture["event_id"] == event["id"]
                and identity["competition"] == event["competition"] == competition
                and fixture["status"] == event["status"] == "scheduled" and event["id_kind"] == "canonical"
                and not any(row.get(k) for row in (native, facts, fixture) for k in
                            ("error", "doubles", "is_double", "withdrawn", "draw_withdrawn", "canceled"))
                and facts["fixture_binding"] and facts["fixture_binding"] == ladder.expansion_context.binding(native)
                and tennis.full_name(native["player"]) and tennis.full_name(native["opponent"])
                and native["player"] == (actor.get("feed_name") or actor["name"])
                and actor["name"] == shown_name(native["player"]) and actor["role"] == (native.get("role") or "")
                and actor["team"] == (native.get("team") or "") and native["line"] == shown["line"]
                and native["stat"] == record["market"]["stat"] and native["scope"] == record["market"]["period"]
                and native["opponent"] == actor["opponent"]
                and native["player"].casefold() != native["opponent"].casefold()
                and ladder._id(native["offer_id"]) == shown["offer_id"] and native["revision"] == shown["revision"]
                and native["observed_at"] == shown["seen_at"] and 0 <= now - ladder._ts(shown["seen_at"]) < 300
                and 0 <= now - ladder._ts(facts["checked_at"]) < 1200
                and _fixture_clock(native, facts, now) == (event["start_utc"], event["lock_utc"]))
    except (KeyError, AttributeError, ValueError, TypeError, IndexError, OverflowError, OSError):
        return False


def _expansion_extra(snap, recs):
    """Join strictly by offer platform, sport and displayed athlete. Reject shared or ambiguous artwork."""
    images = (snap or {}).get("images")
    images = images if isinstance(images, dict) else {}
    links, owners, sources, tour_names = {}, {}, {}, {}
    index = (snap or {}).get("index") or {}
    alternates = []
    now = time.time()
    # The public offer id hashes the source id alone. Legacy cards without
    # a platform can use it only when exactly one source owns the id.
    unique = {}
    for platform, oid in index:
        unique[oid] = platform if oid not in unique else None
    for r in recs:
        offer = r.get("offer") or {}
        oid = offer.get("offer_id")
        platform = offer.get("platform", unique.get(oid))
        it = index.get((platform, oid)) or {}
        alternate = r.get("sport") == "soccer" and r.get("price_ladder_only")
        if alternate:
            it = _soccer_lead(snap, r, now)
            if not it:
                continue
        identity = (it.get("research") or {}).get("identity") or {}
        actor = r.get("player") or {}
        pid = actor.get("id")
        if r.get("sport") == "tennis" and isinstance(pid, str) and pid.startswith(("atp:", "wta:")):
            # The public map is per athlete, including rows without their own image.
            names = (actor.get("feed_name") or actor.get("name"), actor.get("name"))
            if tour_names.setdefault(pid, names) != names:
                tour_names[pid] = None
        if not pid or (identity.get("player_id") and identity["player_id"] != pid):
            continue
        source = (it.get("offer") or {}).get("player_id")
        sport = r.get("sport")
        rule = {"prizepicks": PP_ID, "underdog": UD_ID}.get(platform)
        team = identity.get("team_id")
        if team:
            r["_team_id"] = team
        m = rule and isinstance(source, str) and rule.fullmatch(source)
        if not m or m[1] != sport or not isinstance(pid, str):
            continue
        if not pid.startswith(sport + ":") and not (
                sport == "tennis" and _tour_portrait(it, r, images.get(source), now)):
            continue
        if source != pid:
            if PP_ID.match(pid) or UD_ID.match(pid):
                continue
            if identity.get("player_id") != pid and not ESPN_ID.match(pid):
                continue
        url = ic.safe_url(it.get("portrait") if alternate else images.get(source))
        if not url:
            continue
        if alternate:
            if (not url.startswith(("https://static.prizepicks.com/images/players/",
                                    "https://static.prizepicks.com/images/manual/"))
                    or "cmbo_group" in url.lower() or (source in images and ic.safe_url(images[source]) != url)):
                continue
            alternates.append((pid, platform, source, url))
            continue
        if "cmbo_group" in url.lower():
            if (sport != "soccer" or platform != "prizepicks" or source != pid
                    or (it.get("offer") or {}).get("stat") != "goalie_saves_combo"
                    or (r.get("market") or {}).get("stat") != "goalie_saves_combo"
                    or not re.fullmatch(r"[^+]{1,80} \+ [^+]{1,80}", str((r.get("player") or {}).get("name") or ""))):
                continue
        if platform == "underdog":
            folder = "fifa" if sport == "soccer" else "tennis"
            if not url.startswith(f"https://assets.underdogfantasy.com/player-images/{folder}/"):
                continue
        elif not url.startswith("https://static.prizepicks.com/images/"):
            if sport != "tennis" or not url.startswith(("https://static.flashscore.com/", "https://www.atptour.com/")):
                continue
        owners.setdefault(url.split("?")[0], set()).add(pid)
        sources.setdefault(source, set()).add(pid)
        links.setdefault((pid, platform), set()).add((source, url))
    # A conflicting alternate must never evict a primary portrait.
    additional = [(pid, platform, source, url) for pid, platform, source, url in alternates
                  if (pid, platform) not in links and source not in sources and url.split("?")[0] not in owners]
    for pid, platform, source, url in additional:
        owners.setdefault(url.split("?")[0], set()).add(pid)
        sources.setdefault(source, set()).add(pid)
        links.setdefault((pid, platform), set()).add((source, url))
    out = {}
    for (pid, _), pairs in links.items():
        if len(pairs) == 1 and tour_names.get(pid, True):
            source, url = next(iter(pairs))
            if len(owners[url.split("?")[0]]) == len(sources[source]) == 1:
                out.setdefault(pid, []).append((source, url))
    return {pid: sorted(pairs) for pid, pairs in out.items()}


def warm_cs2(srv):
    """Background boot hook. Use an existing snapshot only, never fetch a board here."""
    try:
        if not img_restart.enabled():
            return False
        import img_hltv
        import workspace_api
        body = workspace_api._SNAP.get("body")
        published = json.loads(body).get("records") if body else None
        if published:
            roster = img_restart.observe(published)
        else:
            # _board_load precedes the first member snapshot. Seed lookup work
            # only. Publishing still checks the current member board's exact IDs.
            from datetime import datetime, timezone
            rows = getattr(srv, "BOARD", None)
            if not isinstance(rows, dict) or len(rows) > 4096:
                return False
            now, records = datetime.now(timezone.utc), []
            for x in rows.values():
                if not isinstance(x, dict):
                    continue
                try:
                    start = datetime.fromisoformat(str(x.get("match_start")).replace("Z", "+00:00"))
                except ValueError:
                    continue
                if start.tzinfo is not None and start > now:
                    records.append({"sport": "cs2", "player": {"id": x.get("player_id"),
                                    "name": x.get("nick"), "team": x.get("team_name")}})
            roster = img_restart.observe(records, boot=True)
        if not roster:
            return False
        for _, nick, team in roster:
            img_hltv.player(nick, team)
            img_hltv.team(team)
        ic.start_warmer()
        return True
    except Exception:  # optional art must not delay grading
        return False


def _period_faces(sport, observed, links, ready):
    """A worker-bound period ID may reuse a photo already ready on this fixture.

    Name, club and position may veto a mismatch but never select a photo.
    No extra lookup, registration, offer link, form or forecast.
    """
    for pid, ref in links.items():
        if (not isinstance(ref, tuple) or len(ref) != 2 or not isinstance(pid, str)
                or not pid.startswith((sport + ":prizepicks:", sport + ":underdog:"))):
            continue
        athlete, event = ref
        if (not isinstance(athlete, str) or not ESPN_ID.fullmatch(athlete) or not athlete.startswith(sport + ":")
                or not isinstance(event, str) or not event.startswith(sport + ":espn:")):
            continue
        left, right = observed.get(pid), observed.get(athlete)
        if (not left or not right or left[0] != event or left[:3] != right[:3]
                or not all(left) or not all(right) or "+" in left[1]):
            continue
        if left[3] != right[3] and not (sport == "nba" and right[3] in ("G", "F")
                                         and left[3] in ("SG", "PG", "PF", "SF") and left[3][-1] == right[3]):
            continue
        src, dst = ready.get(athlete), ready.get(pid)
        if src and src[0] and not (dst and dst[0]):
            ready[pid] = [src[0], dst[1] if dst else "", dst[2] if dst else left[2]]


def _roster_photos(sport, snap):
    """Use identical provider-to-roster proofs on the first page and full list."""
    refs = {}
    extra = img_newsports.sources(sport, snap, ready_refs=refs)
    refs.update(img_newsports.college_siblings(sport, snap, extra))
    if sport == "nhl":
        for pid, player in img_newsports.nhl_siblings(snap, extra).items():
            refs.setdefault(pid, player)
    for pid, source in img_newsports.period_siblings(sport, snap, extra).items():
        refs.setdefault(pid, source)
    return extra, refs


def build(srv, sport, *, snapshot=None):
    body, recs, snap = _records(srv, sport) if snapshot is None else _snapshot_records(snapshot)
    if body is None:
        return None, EMPTY
    return body, _picture_list(sport, recs, snap)


def preview(sport, pictures):
    """A new public board can be answered immediately, before its warmer runs.

    Only distinct NBA/NFL identities and memory hits. No registration, disk,
    background queue, external reads or decoding the full member board.
    """
    return _picture_list(sport, major_portraits.records(pictures["portrait_rows"]), pictures, memory=True)


def _roster_records(snap):
    """The adapter has already indexed every visible quote, including the retained ladder.

    Source validation still examines all quotes. Only the final display loop
    needs one record per ID, name and team.
    """
    distinct = {}
    for item in snap["index"].values():
        record = item["rec"]
        p = record["player"]
        distinct.setdefault((p["id"], p["name"], p["team"]), record)
    return distinct.values()


def preview_roster(sport, snap):
    """Keep only the public bytes. Never discover files or register sources on publication."""
    global _COLD_CFB
    # A process restart forgets every disk key, including the first one.
    # Schedule the same bounded local step even if the preview has no hits.
    cold = [] if sport == "cfb" and sport not in _MEMO else None
    if sport == "cbb":
        img_newsports.bind_cbb_renewals(snap)
    if snap["index"] and (cold is not None or ic.status()["ready"]):
        preview = _picture_list(sport, _roster_records(snap), snap, memory=True, cold=cold)
        snap["portrait_preview"] = preview
        if cold:
            cold.reverse()  # pop the board's primary rows before the alternate-price tail
            _COLD_CFB = (snap["portrait_gen"], cold)


def _warm_cfb_preview():
    """After restart the first page may have found only its own local files.

    On the existing single image worker only. Leave the full build, provider
    discovery and its cache stamp alone. Never carry a preview across boards.
    """
    global _COLD_CFB
    task = _COLD_CFB
    if not task:
        return
    generation, keys = task
    snap = img_newsports.published("cfb") or {}
    if "cfb" in _MEMO or snap.get("portrait_gen") != generation:
        if _COLD_CFB is task:
            _COLD_CFB = None
        return
    from time import monotonic
    end, now, left = monotonic() + .05, time.time(), 2_000_000
    for _ in range(min(256, len(keys))):
        if left < ic.MAX_OUT_BYTES or monotonic() >= end or _COLD_CFB is not task or "cfb" in _MEMO:
            break
        key = keys.pop()
        if ic.in_memory(key):
            continue
        try:
            info = ic.path_of(key).lstat()
            if (stat.S_ISREG(info.st_mode) and 0 < info.st_size <= ic.MAX_OUT_BYTES
                    and 0 <= now - info.st_mtime < ic.REFRESH_S):
                left -= info.st_size
                ic.ready(key)
        except OSError:
            continue
    if _COLD_CFB is task and "cfb" not in _MEMO and img_newsports.published("cfb") is snap:
        preview = _picture_list("cfb", _roster_records(snap), snap, memory=True)
        if img_newsports.published("cfb") is snap:
            snap["portrait_preview"] = preview
    if _COLD_CFB is task and not keys:
        _COLD_CFB = None


if _warm_cfb_preview not in ic.STEPS:
    ic.STEPS.append(_warm_cfb_preview)


def _picture_list(sport, recs, snap, *, memory=False, cold=None):
    ready = ic.in_memory if memory else ic.ready
    if sport == "soccer":
        recs = _open_soccer_rows(recs)
    extra = _expansion_extra(snap, recs) if sport in ("soccer", "tennis") else None
    if sport in ("nba", "nfl"):
        extra = (snap or {}).get("images")
    if sport in ("lol", "dota"):
        import img_esports
        extra = img_esports.candidates(sport, snap, recs)
    roster_refs = {}
    if sport in img_newsports.SPORTS:
        extra, roster_refs = _roster_photos(sport, snap)
    p, tn, names, memo = {}, {}, {}, {}
    missing = set() if memory and sport in _ROSTER_RETRY else None
    registered = {}
    refs = (snap or {}).get("period_portraits") if sport in ("nba", "nfl") else None
    if not isinstance(refs, dict) or len(refs) > 2048:
        refs = {}
    observed = {}
    restored = img_restart.portraits(img_restart.observe(recs)) if sport == "cs2" else {}
    for r in recs:
        if r.get("sport") and r["sport"] != sport:
            continue
        pl = r.get("player") or {}
        pid, name = str(pl.get("id") or ""), str(pl.get("name") or "").strip()
        if refs and (pid in refs or ESPN_ID.fullmatch(pid)):
            ev = r.get("event") or {}
            label = (ev.get("id") if isinstance(ev, dict) else None, name.casefold(),
                     pl.get("team_abbr"), pl.get("role"))
            if observed.setdefault(pid, label) != label:
                observed[pid] = None
        img = logo = ""
        if sport == "cs2":
            tname, opp = str(pl.get("team") or "").strip(), str(pl.get("opponent") or "").strip()
            img, logo, opp_logo = _cs2(r, memo)
            if not img and pid in restored and img_restart.native(r):
                img = restored[pid]
            if logo and tname:
                tn.setdefault(tname, set()).add(logo)
            if opp_logo and opp:                       # the card's match strip names the opponent too: its logo by exact id
                tn.setdefault(opp, set()).add(opp_logo)
            if pid and (img or logo):
                p[pid] = [img, logo, tname]
            if name:
                names.setdefault(name, set()).add(pid or ("?" + name))
            continue
        if memory and sport in img_newsports.SPORTS:
            key = img_newsports.ready_key(sport, pid, extra)
            meta = ready(key) if key else None
            if meta:
                p[pid] = [ic.url_path(key, meta[0]), "", pl.get("team") or ""]
            elif key:
                if missing is not None:
                    missing.add(pid)
                if cold is not None and len(cold) < 1024:
                    cold.append(key)
            if name:
                names.setdefault(name, set()).add(pid or ("?" + name))
            continue
        (pkey, purls), (tkey, turls, tname) = _candidates(sport, r, extra)
        if pkey and (purls or sport in ("valorant", "cod")):
            # register replaces the whole candidate list. Another market
            # for this athlete may have ESPN only, without the PP fallback.
            if not memory and len(purls) > registered.get(pkey, 0):
                ic.register(pkey, purls)
                registered[pkey] = len(purls)
            meta = ready(pkey)
            if meta:
                img = ic.url_path(pkey, meta[0])
        if tkey and turls:
            if not memory:
                ic.register(tkey, turls)
            meta = ready(tkey)
            if meta:
                logo = ic.url_path(tkey, meta[0])
                if tname:
                    tn.setdefault(tname, set()).add(logo)
        if pid and (img or logo):
            prev = p.get(pid)
            if prev and prev[2] == tname:
                img, logo = img or prev[0], logo or prev[1]
            p[pid] = [img, logo, tname]
        if name:
            names.setdefault(name, set()).add(pid or ("?" + name))
    if refs:
        _period_faces(sport, observed, refs, p)
    for pid, official in roster_refs.items():
        src, dst = p.get(official), p.get(pid)
        if src and src[0] and not (dst and dst[0]):
            p[pid] = [src[0], dst[1] if dst else "", dst[2] if dst else ""]
    # The empty-list HTTP cache key and the first-page disk fallback both
    # rely on this sentinel's identity, not just on equivalent JSON.
    if sport == "cfb" and not p and not tn:
        return EMPTY
    n = {name: next(iter(ids)) for name, ids in names.items() if len(ids) == 1 and next(iter(ids)) in p}
    out = {"p": p, "n": n, "tn": {k: next(iter(v)) for k, v in tn.items() if len(v) == 1}}
    body = json.dumps(out, separators=(",", ":"), sort_keys=True).encode()
    return _Partial(body) if missing and not missing.issubset(p) else body


def _body_id(srv, sport):
    """id() of the sport's current board body without parsing it (None when there is none)."""
    try:
        snap = _snap(srv, sport)
        return id(snap["body"]) if snap and snap.get("body") else None
    except Exception:                                  # noqa: BLE001
        return None


EMPTY = b'{"n":{},"p":{},"tn":{}}'
WARMING = Warming(b'{"n":{},"p":{},"tn":{},"warming":true}')


def behind_on():
    """SCOUT_IMG_INDEX_BG and SCOUT_IMG_INDEX_BEHIND (both default on): the reader who finds the list due for a rebuild gets the last one
    too, and the rebuild runs behind it. Either at "0" = that reader waits for the whole build (1.8 to 2.2 s on the live NBA board)."""
    off = ("0", "false", "off", "no")
    return all(os.environ.get(k, "1").strip().lower() not in off for k in ("SCOUT_IMG_INDEX_BG", "SCOUT_IMG_INDEX_BEHIND"))


def _board_token(hit):
    """Bound boards carry (file version, publication). Legacy maps have three or four fields."""
    return hit[1][1] if hit and isinstance(hit[1], tuple) and len(hit[1]) == 2 else None


def _primary_token(sport, read=None):
    """Only veto a primary-only result. No new source of records or additional board read."""
    import workspace_sports as ws
    snap, now = ws._SNAP.get(sport), time.time()
    if (snap and (read is None or snap is read) and snap.get("body") and snap.get("gen")
            and 0 <= now - snap.get("at", 0) < ws.BOARD_TTL and snap.get("ua") == ws.units_all.key()
            and all(x is None or now < x for x in (snap.get("price_due"), snap.get("source_due"), snap.get("exchange_due")))):
        return ("primary", snap["gen"], id(snap["body"]), id(snap.get("images")))


def member_index(srv, sport):
    """Only the HTTP list can ask a visible device to recheck a cold build."""
    if sport in _ROSTER_RETRY:
        return index(srv, sport, warming=True)
    cold = (sport in ("nba", "nfl") and behind_on()
            and os.environ.get("SCOUT_IMG_MAJOR_COLD", "1").strip().lower() not in ("0", "false", "off", "no"))
    body = index(srv, sport, warming=True) if cold else index(srv, sport)
    if sport not in ("nba", "nfl") or body != EMPTY:
        return body
    # A cold NBA/NFL preview can be empty while the first disk read is
    # running. The worker can also finish or the board turn over before
    # index() returns. Recheck only in memory, against the served roster.
    busy = _SPORT_LOCKS[sport].locked()
    seeking = cold and sport in _SEEKING_MAJOR
    live = major_portraits.published(srv, sport, time.time())
    memo = _MEMO.get(sport)
    if not live:
        if cold and _board_token(memo) and _board_token(memo) == _primary_token(sport):
            return EMPTY if memo[3] == EMPTY else memo[3]
        return WARMING if busy and seeking else EMPTY
    if _board_token(memo) == live["token"]:
        return EMPTY if memo[3] == EMPTY else memo[3]
    preview = live.get("preview", EMPTY)
    if preview != EMPTY:
        return preview
    return WARMING if busy else EMPTY


@lru_cache(maxsize=1)
def _renewed_cbb_list(body, links):
    """The list must already include the approved ESPN file. Never register another URL."""
    data = json.loads(body)
    faces = data["p"]
    changed = False
    for pid, player in links:
        src = faces.get(player)
        if src and src[0] and pid not in faces:
            key = img_newsports.ready_key("cbb", player, None)
            if key and src[0].partition("?")[0] == ic.url_path(key):
                faces[pid] = [src[0], "", ""]
                changed = True
    return json.dumps(data, separators=(",", ":"), sort_keys=True).encode() if changed else body


def index(srv, sport, wait=False, *, warming=False):
    # A renewed CBB analysis can expire before its quote. Keep the temporary
    # aliases out of the shared memo and preview so neither can outlive it.
    snap = img_newsports.published(sport) if sport == "cbb" else None
    body = _index(srv, sport, wait, warming=warming)
    if snap and body and body is not EMPTY and snap is img_newsports.published(sport):
        links = img_newsports.cbb_renewals(snap)
        if links:
            extended = _renewed_cbb_list(body, links)
            if snap is img_newsports.published(sport) and links == img_newsports.cbb_renewals(snap):
                return Warming(extended) if isinstance(body, Warming) and extended is not body else extended
    return body


def _index(srv, sport, wait=False, *, warming=False):
    """-> JSON bytes. Rebuilt only when the board body or the set of stored pictures changed (checked at most every
    MIN_REBUILD_S); one build at a time per sport and NO request waits for it: while one request builds, every other request gets
    the last list (or EMPTY before the first build) at once (review 2026-11-20: a blocking lock gave a 10 s cold p99 at 700). A
    failed build is remembered for MIN_REBUILD_S too (the last good list, or an empty one), so a sports-service outage never turns
    into one rebuild per waiting member. The one request that starts a rebuild gets the last list too and the build runs on its own
    thread (behind_on); the first list ever, a CS2 list from before a portrait was taken back, and wait=True are built in the call.
    The CFB, NBA and NFL HTTP routes can also start the first list behind a short-lived warming response."""
    if sport not in ic.SPORTS:
        return None
    ic.start_warmer()
    stamp = (img_restart.version(), img_restart.removals()) if sport == "cs2" else None
    major = sport in ("nba", "nfl")
    public = major_portraits.published(srv, sport, time.time()) if major else None
    roster = sport in img_newsports.SPORTS
    publication = img_newsports.published(sport) if roster else None
    cold_cfb = warming and sport == "cfb" and not wait and behind_on()
    roster_progress = (warming and sport in _ROSTER_RETRY and not wait and behind_on()
                       and os.getenv("SCOUT_IMG_ROSTER_PROGRESS", "1") == "1")
    cold_major = warming and major and not wait and behind_on()
    if roster and not publication and (publication is not None or _board_token(_MEMO.get(sport))):
        return EMPTY
    token = public["token"] if public else (publication or {}).get("portrait_gen")
    if cold_major and not public:
        token = _primary_token(sport)

    def current():
        hit = _MEMO.get(sport)
        if hit and _expired_soccer(sport, hit):
            return None
        if cold_cfb and not publication and hit and hit[3] is not EMPTY:
            return None  # A legacy list has no proof for this HTTP roster.
        if cold_major and not token and hit and hit[3] != EMPTY:
            return None
        if (major or publication) and _board_token(hit) != token:
            return None
        return hit if hit and (sport != "cs2" or hit[1][1] == stamp) else None

    def last():
        """bugfix-1216: the list to answer with while one builds or after a failed build. Portraits only added since it was made
        leave it right, just older; one taken back or swapped does not (a wrong face never shows)."""
        hit = _MEMO.get(sport)
        if hit and _expired_soccer(sport, hit):
            return _unexpired_list(hit)
        if major and (not hit or _board_token(hit) != token or (cold_major and not token)):
            # Never put an old roster on a new board, even while the old
            # list is warming. The published preview is memory-only.
            return public.get("preview", EMPTY) if public else EMPTY
        if publication and _board_token(hit) != token:
            return publication.get("portrait_preview", EMPTY)
        return hit[3] if hit and (sport != "cs2" or hit[1][1][1] == stamp[1]) else EMPTY

    hit = current()
    if hit and time.time() - hit[2] < MIN_REBUILD_S:
        return hit[3]
    lock = _SPORT_LOCKS[sport]

    def progress():
        # A fast worker can finish or the board can change before thread.start
        # returns. Only a still-running build with no usable list needs a poll.
        busy = lock.locked()  # sample before the memo so a concurrent unlock cannot hide a completed result
        live = img_newsports.published(sport)
        memo = _MEMO.get(sport)
        if live:
            if _board_token(memo) == live["portrait_gen"] and (memo is not hit or memo[3] is not EMPTY):
                return memo[3]
            preview = live.get("portrait_preview", EMPTY)
            # Only a real build for this generation may speed up a visible retry.
            # A finished, older or unrelated build cannot vouch for this list.
            if (roster_progress and busy and _BUILDING_ROSTER.get(sport) == live["portrait_gen"]
                    and _board_token(memo) != live["portrait_gen"]):
                if preview == EMPTY:
                    return WARMING
                if isinstance(preview, _Partial):
                    return Warming(preview[:-1] + b',"warming":true}')
            if preview is not EMPTY:
                return preview
        elif live is not None or publication or _board_token(memo):
            return EMPTY
        return WARMING if cold_cfb and busy else EMPTY

    if not lock.acquire(blocking=False):               # another request is building: never wait on it
        if cold_major:
            return EMPTY  # member_index rechecks the served token, preview and active worker together
        return progress() if cold_cfb or (publication and roster_progress) else last()

    if sport in _ROSTER_RETRY and publication:
        _BUILDING_ROSTER[sport] = token

    def _finish():
        nonlocal public, publication, token
        try:
            primary = None
            if cold_major and not public:
                # One normal shared read, now off the member thread. A served
                # listing can arrive while this worker waits for the primary.
                try:
                    primary = _snap(srv, sport)
                except Exception:                  # noqa: BLE001 - the board can still have arrived
                    pass
                public = major_portraits.published(srv, sport, time.time())
                token = public["token"] if public else (primary and _primary_token(sport, primary))
                if not token:
                    _MEMO[sport] = (None, ic.version(), time.time(), EMPTY)
                    return EMPTY
            if cold_cfb and publication is None:
                # A picture preload may beat the first board publication. Run
                # the existing single board read here and bind its live roster
                # before touching any files. Never cache an unbound photo map.
                if img_newsports.published(sport) is None:
                    try:
                        _snap(srv, sport)
                    except Exception:                  # noqa: BLE001 - the next board can supply the roster
                        pass
                publication = img_newsports.published(sport)
                if not publication:
                    if publication is None:
                        _MEMO[sport] = (None, ic.version(), time.time(), EMPTY)
                    return EMPTY
                token = publication["portrait_gen"]
                _BUILDING_ROSTER[sport] = token
            h2 = current()
            now = time.time()
            if h2 and now - h2[2] < MIN_REBUILD_S:
                return h2[3]
            v = ic.version()                               # read BEFORE the build: a picture stored meanwhile rebuilds next time
            if sport == "cs2":
                v = (v, stamp)
            if public or publication or (cold_major and token):
                v = (v, token)
            try:
                # These workers deliberately reuse unchanged public board bytes
                # when the private image map changes. Check the map as well,
                # using the very same snapshot for a rebuild (one read total).
                snapshot = public or publication or primary
                if not publication and (sport in ("soccer", "tennis") or roster):
                    snapshot = _snap(srv, sport) or {}
                    images = snapshot.get("images")
                    links = (frozenset((k, u) for k, u in images.items() if isinstance(u, str))
                             if isinstance(images, dict) else frozenset())
                    v = (v, links, img_newsports.period_stamp(sport, snapshot))
                    if sport == "soccer":
                        art, deadlines = _soccer_stamp(snapshot, now)
                        v = (v[0], links, art, deadlines)
                recheck_cfb = False
                if h2 and h2[1] == v and h2[0] is not None:
                    current_id = id(snapshot.get("body")) if snapshot is not None else _body_id(srv, sport)
                    if h2[0] == current_id or public:
                        recheck_cfb = sport == "cfb" and publication is not None and h2[3] is EMPTY
                        if not recheck_cfb:
                            _MEMO[sport] = (h2[0], v, now, h2[3])
                            return h2[3]
                if recheck_cfb:
                    # Discovering an existing file on the first page does not
                    # change the write version. Recheck memory only, then let
                    # the ordinary generation and expiry checks run below.
                    body = publication["body"]
                    out = _picture_list(sport, _roster_records(publication), publication, memory=True)
                else:
                    body, out = build(srv, sport) if snapshot is None else build(srv, sport, snapshot=snapshot)
            except Exception:                              # noqa: BLE001 - pictures are optional: the last list, or none
                body, out = None, last()
            if major:
                latest = major_portraits.published(srv, sport, time.time())
                proof = latest["token"] if latest else (_primary_token(sport) if cold_major else None)
                if proof != token:
                    return latest.get("preview", EMPTY) if latest else EMPTY
            if publication:
                # A late success and a late failure must both defer to a
                # replacement or an expired quote. Never cache either as new.
                latest = img_newsports.published(sport) or {}
                if latest.get("portrait_gen") != token:
                    return latest.get("portrait_preview", EMPTY)
            if h2 and h2[3] == out:
                out = h2[3]                                # same bytes, same object: send_shared keeps its ETag / gzip copy
            _MEMO[sport] = (id(body) if body is not None else None, v, now, out)
            return out
        finally:
            if cold_major:
                _SEEKING_MAJOR.discard(sport)
            _BUILDING_ROSTER.pop(sport, None)
            lock.release()

    # Warm stale-while-revalidate: when a valid non-empty list is already cached, never block a
    # member request thread to re-parse the multi-MB board JSON; refresh in one background thread.
    prev = last()
    previous = _MEMO.get(sport)
    changing = major and ((previous and _board_token(previous)) or (public and "preview" in public))
    if publication and previous:
        changing = True
    if cold_cfb or cold_major or (not wait and (prev != EMPTY or changing or
                                              (previous and _expired_soccer(sport, previous))) and behind_on()):
        if cold_major and not public:
            _SEEKING_MAJOR.add(sport)
        try:
            threading.Thread(target=_finish, name="img-index", daemon=True).start()
        except BaseException:                              # no thread under load: the lock goes back and the next reader tries again
            if cold_major:
                _SEEKING_MAJOR.discard(sport)
            _BUILDING_ROSTER.pop(sport, None)
            lock.release()
        if cold_major:
            return EMPTY  # even a non-empty preview may have been displaced during thread startup
        return progress() if cold_cfb or (publication and roster_progress) else prev
    return _finish()


# ------------------------------------------------------------------------------------------- the first page's pictures (instant-1222)
FIRST_PARSE_MAX = 4_000_000                # largest board body read whole on the after-a-start path (soccer 1.5 MB on Dec 22)


def faces_first_on():
    """SCOUT_FACES_FIRST (default on): the small first board carries its players' picture addresses. "0" = they wait for the list."""
    return os.environ.get("SCOUT_FACES_FIRST", "1").strip().lower() not in ("0", "false", "off", "no")


def first(srv, sport, records, snap):
    """-> {"p", "n", "tn"} as in the list, for the players and teams of `records` only, or {} when nothing is known.

    From the list already built. After a start, before the first list, from the files on disk under the very keys build() uses; a
    name is never mapped then (one player per name needs the whole board). Read only: no list is built, nothing is registered, no
    lookup or download is queued, no socket is opened and no build is waited for."""
    if not faces_first_on() or sport not in ic.SPORTS or not records:
        return {}
    try:
        if sport in img_newsports.SPORTS and (snap or {}).get("portrait_gen"):
            live = img_newsports.published(sport) or {}
            if live.get("portrait_gen") != snap["portrait_gen"]:
                return {}
            snap = live
            records = [r for r in records if img_newsports.retained(snap, r)]
            if not records:
                return {}
        links = img_newsports.cbb_renewals(snap) if sport == "cbb" else ()
        out = _first_listed(sport, records, snap)
        if out is None:
            out = _first_disk(sport, records, snap)
        if links and (snap is not img_newsports.published(sport) or links != img_newsports.cbb_renewals(snap)):
            for pid, _ in links:
                out["p"].pop(pid, None)
        return out if out["p"] or out["tn"] else {}
    except Exception:                                  # noqa: BLE001 - pictures are optional: the list brings them, as before
        return {}


def _first_listed(sport, records, snap=None):
    hit = _MEMO.get(sport)
    if not hit or hit[3] is EMPTY or _expired_soccer(sport, hit):
        return None
    if sport in img_newsports.SPORTS and _board_token(hit) != (snap or {}).get("portrait_gen"):
        return None
    if sport == "soccer" and isinstance(hit[1], tuple) and len(hit[1]) == 4 and snap:
        if hit[1][2:] != _soccer_stamp(snap, time.time()):
            return None
    if sport in ("nba", "nfl"):
        source = (snap or {}).get("portraits")
        if _board_token(hit) != (source and source["token"]) or (not source and (snap or {}).get("gen") is not None):
            return None
    if sport == "cs2" and hit[1][1][1] != img_restart.removals():      # as last(): a portrait was taken back since this list
        return None
    if sport in ("cfb", "nhl") and isinstance(hit[1], tuple) and len(hit[1]) == 3:
        refs = img_newsports.period_stamp(sport, snap)
        if refs != hit[1][2] or (refs and hit[0] != id(snap.get("body"))):
            return None  # Recheck the current fixture before reusing a cached sibling.
    links = img_newsports.cbb_renewals(snap) if sport == "cbb" else ()
    d = json.loads(_renewed_cbb_list(hit[3], links) if links else hit[3])
    out = {"p": {}, "n": {}, "tn": {}}
    for r in records:
        pl = r.get("player") or {}
        pid, name = str(pl.get("id") or ""), str(pl.get("name") or "").strip()
        if sport == "tennis" and pid.startswith(("atp:", "wta:")) and hit[0] != id((snap or {}).get("body")):
            return None  # Recheck all current names and source owners before using a cached tour portrait.
        if sport in ("nba", "nfl") and source:
            if major_portraits.row(r) not in source["portrait_rows"]:
                return None
            if not (d["p"].get(pid) or [""])[0] and (pid in source["images"] or pid in source["period_portraits"]):
                return None  # A file can already be ready on disk while the list is warming.
        if pid in d["p"]:
            out["p"][pid] = d["p"][pid]
            if d["n"].get(name) == pid:
                out["n"][name] = pid
        for team in (pl.get("team"), pl.get("opponent")):
            team = str(team or "").strip()
            if team in d["tn"]:
                out["tn"][team] = d["tn"][team]
    return out


def _first_disk(sport, records, snap):
    out, logos, snap = {"p": {}, "n": {}, "tn": {}}, {}, snap or {}
    if sport == "cs2":                                 # portraits verified again since the start; an identity lookup would be queued
        rows = [r for r in records if img_restart.native(r)]
        faces = img_restart.portraits(img_restart._roster(rows, False))
        for r in rows:
            pid = str(r["player"].get("id") or "")
            if pid in faces:
                out["p"][pid] = [faces[pid], "", str(r["player"].get("team") or "").strip()]
        return out
    wanted = [str((r.get("player") or {}).get("id") or "") for r in records]
    renewed = dict(img_newsports.cbb_renewals(snap)) if sport == "cbb" else {}
    extra, roster_refs = None, {}
    if sport in ("nba", "nfl"):
        source = snap.get("portraits")
        if source:
            extra = source["images"]
            records = [r for r in records if major_portraits.row(r) in source["portrait_rows"]]
            wanted = [str(r["player"].get("id") or "") for r in records]
        else:
            extra = snap.get("images")
            import workspace_listings
            view = workspace_listings.LIVE.get(sport) if workspace_listings.enabled() else None
            if view and view.get("gen") == snap.get("gen") and view.get("stop", 0) > time.time():   # period and provider-only rows
                extra = {**(view.get("images") or {}), **(extra or {})}
    elif sport in img_newsports.SPORTS:
        extra, roster_refs = _roster_photos(sport, snap)
    else:                                              # soccer, tennis, LoL, Dota: check shared art against the whole board
        body = snap.get("body")
        if not body or len(body) > FIRST_PARSE_MAX:
            return out
        records = json.loads(body).get("records") or []
        if sport == "soccer":
            records = _open_soccer_rows(records)
        if sport in ("lol", "dota"):
            import img_esports
            extra = img_esports.candidates(sport, snap, records, allow_archive=False)
        else:
            extra = _expansion_extra(snap, records)
        rank = {pid: i for i, pid in reversed(list(enumerate(wanted)))}
        records = sorted((r for r in records if str((r.get("player") or {}).get("id") or "") in rank),
                         key=lambda r: rank[str(r["player"]["id"])])
    seen = {}

    def url(key):
        if key not in seen:
            meta = ic.ready(key)
            seen[key] = ic.url_path(key, meta[0]) if meta else ""
        return seen[key]

    for r in records:
        if r.get("sport") and r["sport"] != sport:
            continue
        pid = str((r.get("player") or {}).get("id") or "")
        if sport in img_newsports.SPORTS:
            team = (None, None, (r.get("player") or {}).get("team") or "")
            pkey = img_newsports.ready_key(sport, pid, extra)
        else:
            (pkey, purls), team = _candidates(sport, r, extra)
            pkey = pkey if purls else None
        tkey, turls, tname = team
        img = url(pkey) if pkey else ""
        # The linked athlete need not be on this first page. The private
        # snapshot already proved the fixture and provider ID. Read only an
        # existing local roster file. Never start a profile lookup here.
        if not img and pid in roster_refs and sport in ("cbb", "cfb", "nhl"):
            athlete = roster_refs[pid]
            who = img_newsports._identity(sport, athlete)
            if (who and extra.get(athlete) and (who[0] == img_newsports.SPORTS[sport]
                    or (who[0] == "prizepicks" and (snap.get("period_photo_refs") or {}).get(pid) == athlete))):
                img = url(("p", sport, who[0] + who[1]))
        if not img and pid in renewed:
            img = url(img_newsports.ready_key("cbb", renewed[pid], None))
        logo = url(tkey) if tkey and turls else ""
        if logo and tname:
            logos.setdefault(tname, set()).add(logo)
        if pid and (img or logo):
            prev = out["p"].get(pid)
            if prev and prev[2] == tname:
                img, logo = img or prev[0], logo or prev[1]
            out["p"][pid] = [img, logo, tname]
    if sport in ("nba", "nfl") and source and 0 < len(source["period_portraits"]) <= 2048:
        # A verified player in another part of this same board need not
        # appear in the first page. Only inspect that player's local file.
        links = {pid: source["period_portraits"][pid] for pid in wanted if pid in source["period_portraits"]}
        known, observed = dict(out["p"]), {}
        for pid, name, _, club, role, event in source["portrait_rows"]:
            label = event, name.strip().casefold(), club, role
            if observed.setdefault(pid, label) != label:
                observed[pid] = None
        for ref in links.values():
            if isinstance(ref, tuple) and len(ref) == 2 and ref[0] in observed:
                m = ESPN_ID.fullmatch(ref[0])
                if m and m[1] == sport:
                    known[ref[0]] = [url(("p", sport, m[2])), "", ""]
        _period_faces(sport, observed, links, known)
        for pid in links.keys() & known.keys():
            out["p"][pid] = known[pid]
    out["tn"] = {k: next(iter(v)) for k, v in logos.items() if len(v) == 1}
    return out


def reset():
    global _COLD_CFB
    _COLD_CFB = None
    _BUILDING_ROSTER.clear()
    _renewed_cbb_list.cache_clear()
    import img_dota
    img_dota.reset()
    img_restart.reset()
    img_newsports.img_profiles.reset()
    with _LOCK:
        _MEMO.clear()
