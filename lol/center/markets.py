"""
LoL pick'em offers from Underdog and PrizePicks -> an append-only, timestamped quote archive.

Inventory verified 2026-10-16/17 (one read-only request per feed):
- Underdog  api.underdogfantasy.com/v1/over_under_lines?sport_id=LOL: "Kills on Maps 1+2+3" (kills_on_maps_1_2_3),
  "Assists on Maps 1+2+3" (assists_on_maps_1_2_3), "Fantasy Points on Maps 1+2+3" (period_1_2_3_fantasy_points);
  line_type "balanced"; each line lists the sides offered (higher and/or lower - some lines offer one side only) with
  payout multipliers and prices.
- PrizePicks partner-api.prizepicks.com league 121 ("LoL"): "MAPS 1-3 Kills" (standard / goblin / demon) and
  "MAPS 1-3 Kills (Combo)" (two or three players combined; archived, never graded until explicitly mapped).

Every poll is recorded (market_polls: time, ok, HTTP status, count, error). An offer seen for the first time is an
"open" event; any change of line, sides, payouts, status, time or ids is a "change" event with the full offer as then
shown; an offer missing from a successful poll is a "removed" event (two empty polls in a row are needed before a
whole board is called removed); one that returns is "reopen". Events are never updated or deleted; market_state is
only the cache used to detect changes. The raw response is kept (compressed) for every poll that produced an event.
"""
import json
from collections import Counter
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request

from history_point import ud_esports, ud_prices

from . import store
from .names import role

UD_URL = "https://api.underdogfantasy.com/v1/over_under_lines?sport_id=LOL"
PP_URL = "https://partner-api.prizepicks.com/projections?league_id=121&per_page=1000&single_stat=true&game_mode=pickem"
_BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")
HEADERS = {"underdog": {"Origin": "https://underdogfantasy.com", "Referer": "https://underdogfantasy.com/", "User-Agent": _BROWSER,
                        "Accept": "application/json"},
           "prizepicks": {"Origin": "https://app.prizepicks.com", "Referer": "https://app.prizepicks.com/", "User-Agent": _BROWSER,
                          "Accept": "application/json"}}
URLS = {"underdog": UD_URL, "prizepicks": PP_URL}
EVERY_S = int(os.environ.get("LOL_ARCHIVE_EVERY", "120"))
RAW_SAMPLE_S = 6 * 3600                  # a raw copy at least this often even when nothing changed
STATS = {"kills": "kills", "kill": "kills", "assists": "assists", "assist": "assists", "deaths": "deaths",
         "fantasy_points": "fantasy_points", "fantasy_score": "fantasy_points", "fantasy": "fantasy_points"}


def _scope(nums):
    nums = [int(x) for x in nums]
    return "maps_" + "_".join(str(n) for n in nums) if nums else None


def ud_stat(code, label):
    """'kills_on_maps_1_2_3' -> ('kills', 'maps_1_2_3'); 'period_1_2_3_fantasy_points' -> ('fantasy_points', 'maps_1_2_3').
    Anything else -> (code, None): archived, flagged unmapped, never graded."""
    c = str(code or "").lower()
    m = re.search(r"(?:maps?|period|game)s?_((?:\d_?)+)", c)
    nums = re.findall(r"\d", m.group(1)) if m else []
    word = re.sub(r"(?:_on)?_?(?:maps?|period|games?)s?_(?:\d_?)+", "_", c).strip("_")
    stat = STATS.get(word)
    return (stat, _scope(nums)) if stat and nums else (c or str(label or ""), None)


def pp_stat(stat_type):
    """'MAPS 1-3 Kills' -> ('kills', 'maps_1_2_3', False); '... (Combo)' -> combo True."""
    s = str(stat_type or "").strip()
    combo = bool(re.search(r"\(combo\)\s*$", s, re.I))
    s = re.sub(r"\s*\(combo\)\s*$", "", s, flags=re.I)
    m = re.match(r"^maps?\s*(\d)(?:\s*[-+]\s*(\d))?\s+(.+)$", s, re.I)
    if not m:
        return (s.lower(), None, combo)
    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
    stat = STATS.get(re.sub(r"[^a-z]+", "_", m.group(3).lower()).strip("_"))
    return (stat or m.group(3).lower(), _scope(range(a, b + 1)) if stat else None, combo)


def _split(title, sep=" @ "):
    parts = str(title or "").split(sep)
    return (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else (None, None)


def _pair(title):
    """'A vs B' / 'A vs. B' -> (A, B) with NO side meaning (which is home is not stated) - used only as the two names."""
    import re as _re
    parts = _re.split(r"\s+vs\.?\s+", str(title or ""), maxsplit=1)
    return [p.strip() for p in parts] if len(parts) == 2 else None


def parse_underdog(body, *, inventory=None):
    apps = {a.get("id"): a for a in body.get("appearances") or []}
    players = {p.get("id"): p for p in body.get("players") or []}
    games = {g.get("id"): g for g in (body.get("games") or []) + (body.get("solo_games") or [])}
    out = []
    for ln in body.get("over_under_lines") or []:
        ou = ln.get("over_under") or {}
        st = ou.get("appearance_stat") or {}
        app = apps.get(st.get("appearance_id")) or {}
        pl = players.get(app.get("player_id")) or {}
        g = games.get(app.get("match_id")) or {}
        if any(item.get("sport_id") not in (None, "LOL") for item in (g, pl, app, st, ou, ln)):
            continue
        # "Away @ Home" says which id is which name; "A vs B" does not (2026-10-17: "MVK Esports vs FURIA" with a
        # placeholder short title "TBD-2 vs TBD-1") - then team / opponent stay unknown and only the two names are kept
        away_n, home_n = _split(g.get("full_team_names_title"))
        away_a, home_a = _split(g.get("short_title"))
        if away_a and "TBD" in (away_a + (home_a or "")).upper():
            away_a = home_a = None
        home = bool(away_n) and app.get("team_id") and app.get("team_id") == g.get("home_team_id")
        away = bool(away_n) and app.get("team_id") and app.get("team_id") == g.get("away_team_id")
        stat, scope = ud_stat(st.get("stat"), st.get("display_stat"))
        active = ud_prices.active_options(ln)
        if active is None:
            continue
        sides = {}
        for o in ln.get("options") or []:
            if not isinstance(o, dict) or (o.get("choice") in active and o.get("status") not in (None, "active")):
                continue
            fo = ((o.get("odds") or {}).get("fantasy")) or {}
            sides[str(o.get("choice") or "")] = {
                "status": o.get("status"), "payout_multiplier": o.get("payout_multiplier"),
                "american_price": o.get("american_price"), "decimal_price": o.get("decimal_price"),
                "fantasy_american": fo.get("american"), "fantasy_decimal": fo.get("decimal"),
                "fantasy_probability": fo.get("probability"), "option_id": o.get("id")}
        try:
            line = float(ln.get("stat_value"))
        except (TypeError, ValueError):
            line = None
        out.append(dict(
            market_key=f"ud:{ln.get('over_under_id') or ou.get('id')}|{ln.get('line_type') or ''}", line_id=ln.get("id"),
            # Underdog's market id (opens this line in Underdog: pplink.ud_link) - not hashed by state_sha
            over_under_id=ln.get("over_under_id") or ou.get("id"),
            player=" ".join(x for x in (pl.get("first_name"), pl.get("last_name")) if x).strip() or None,
            player_source_id=app.get("player_id"), team=home_n if home else (away_n if away else None),
            opponent=away_n if home else (home_n if away else None), match_source_id=str(app.get("match_id") or ""),
            match_title=g.get("title"), start_time=g.get("scheduled_at"), stat_label=st.get("display_stat"), stat=stat,
            scope=scope, market_type="single", odds_type=ln.get("line_type"), line=line, sides=sides, status=ln.get("status"),
            source_updated_at=ln.get("updated_at"),
            extra={"team_abbr": home_a if home else (away_a if away else None), "opponent_abbr": away_a if home else (home_a if away else None),
                   "team_source_id": app.get("team_id"), "stat_code": st.get("stat"), "graded_by": st.get("graded_by"),
                   "live_event": ln.get("live_event"), "game_status": g.get("status"), "abbreviated_title": g.get("abbreviated_title"),
                   "full_team_names_title": g.get("full_team_names_title"), "position": pl.get("position_name"),
                   "has_alternates": ou.get("has_alternates"), "title": (ou.get("title") or "").strip(),
                   "match_type": app.get("match_type"),
                   "matchup_names": None if (home or away) and away_n else (_pair(g.get("full_team_names_title")) or _pair(g.get("title")))}))
        if stat == "fantasy_points" or inventory is not None:
            period = ud_esports.LOL_SCOPES.get(scope)
            exact = (
                period is not None and st.get("graded_by") == "high_score" and g.get("sport_id") == pl.get("sport_id") == "LOL"
                and app.get("match_type") == "Game" and ln.get("status") == "active"
                and st.get("match_type", "Game") == "Game" and st.get("match_id", app.get("match_id")) == app.get("match_id")
                and pl.get("team_id") and pl.get("team_id") == app.get("team_id")
                and app.get("team_id") in (g.get("home_team_id"), g.get("away_team_id"))
                and ou.get("category") == "player_prop" and not ou.get("boost") and not ou.get("supercharge_type")
                and ln.get("line_type") == "balanced" and not ln.get("live_event")
                and ln.get("non_discounted_stat_value") is None and g.get("status") == "scheduled"
                and not ln.get("expires_at")
            )
            if stat == "fantasy_points":
                out[-1]["extra"]["ud_fantasy"] = (exact and st.get("stat") == f"period_{scope[5:]}_fantasy_points"
                                                   and st.get("display_stat") == period.stat_label)
            elif (inventory is not None and exact and stat in ("kills", "assists", "deaths")
                  and st.get("stat") == f"{stat}_on_{scope}"
                  and st.get("display_stat") == period.stat_label.replace("Fantasy Points", stat.title())
                  and out[-1].get("over_under_id") and (home or away) and active):
                inventory.append(out[-1])
    return out


def wager_kind(raw):
    """allowed_wager_types -> 'absent' (null / no field), 'known' (every token 'over' / 'under': a string split on '_or_' /
    ',' or a list of such strings), 'unknown' (no over / under token at all: an unknown token, '', an empty list, another
    type) or 'conflicting' (over / under mixed with anything else). The same reading as the CS2 prizepicks.wager_kind and
    sports/pp_wager.classify (Codex decision 5, 2026-12-03); LoL imports neither."""
    if raw is None:
        return "absent"
    items = [raw] if isinstance(raw, str) else list(raw) if isinstance(raw, (list, tuple, set, frozenset)) else None
    if items is None:
        return "unknown"
    toks, bad = set(), False
    for x in items:
        if not isinstance(x, str):
            bad = True
            continue
        for t in x.lower().replace(",", "_or_").split("_or_"):
            if t.strip() in ("over", "under"):
                toks.add(t.strip())
            else:
                bad = True
    if bad or not toks:
        return "conflicting" if toks else "unknown"
    return "known"


WAGER_QUARANTINE = {}            # reason -> PrizePicks lines quarantined (no side) since the process started
_WAGER_LOGGED = set()


def _quarantine_wager(kind, raw, pid):
    """Codex decision 5: count one line whose allowed_wager_types is unknown / conflicting and log the first per value."""
    why = f"{kind}_wager_types"
    WAGER_QUARANTINE[why] = WAGER_QUARANTINE.get(why, 0) + 1
    shown = repr(raw)[:80]
    if (why, shown) not in _WAGER_LOGGED and len(_WAGER_LOGGED) < 200:
        _WAGER_LOGGED.add((why, shown))
        print(f"[lol center] PrizePicks line {pid} quarantined ({why}), no side: allowed_wager_types={shown}", flush=True)


def pp_sides(wagers, odds_type, adjusted):
    """Sides PrizePicks offers (same rule as the CS2 prizepicks.directions): a standard / promo line offers both sides when
    the field is absent or names over / under (owner 2026-10-18 and 2026-12-01: the app takes Less on lines the feed marks
    'over'; an unknown / conflicting value is quarantined by parse_prizepicks before this, Codex decision 5);
    a goblin / demon (adjusted odds) line follows the feed when sent, else More offered and Less not confirmed."""
    if isinstance(wagers, str):
        wagers = [wagers]
    w = set()
    for x in wagers or []:
        w |= {tok.strip() for tok in str(x).lower().replace(",", "_or_").split("_or_") if tok.strip() in ("over", "under")}
    if odds_type not in ("goblin", "demon") and not adjusted:
        return {"higher": {"offered": True}, "lower": {"offered": True}, "basis": "standard line: both sides offered in the app"}
    if w:
        return {"higher": {"offered": "over" in w}, "lower": {"offered": "under" in w}, "basis": "allowed_wager_types"}
    return {"higher": {"offered": True}, "lower": {"offered": None}, "basis": "adjusted-odds line, no allowed sides sent"}


def parse_prizepicks(body, *, inventory=None):
    inc = {(r.get("type"), str(r.get("id"))): r for r in body.get("included") or []}

    def linked(res, rel):
        ref = ((res.get("relationships") or {}).get(rel) or {}).get("data")
        return inc.get((ref.get("type"), str(ref.get("id"))), {}) if isinstance(ref, dict) else {}

    out = []
    for p in body.get("data") or []:
        a = p.get("attributes") or {}
        pres = linked(p, "new_player")
        pl = pres.get("attributes") or {}
        game = linked(p, "game")
        ga = game.get("attributes") or {}
        stat, scope, combo = pp_stat(a.get("stat_type") or a.get("stat_display_name"))
        combo = combo or bool(pl.get("combo")) or a.get("event_type") == "combo"
        ot = str(a.get("odds_type") or "standard").lower()
        if a.get("is_promo") and ot == "standard":
            ot = "promo"
        wagers = a.get("allowed_wager_types")
        kind = wager_kind(wagers)
        if kind in ("unknown", "conflicting"):
            # Codex decision 5 (2026-12-03): a value Scout cannot read has no side it can state on ANY variant -
            # quarantined (counted + logged, no quote / forecast / slip leg), as CS2 and the sports readers do. Standard
            # lines with the field absent or over / under keep both sides (pp_sides)
            _quarantine_wager(kind, wagers, p.get("id"))
            continue
        wagers = [wagers] if isinstance(wagers, str) else list(wagers) if isinstance(wagers, (list, tuple)) else []
        dur = (linked(p, "duration").get("attributes") or {}).get("name")
        opp = re.sub(r"\s+maps?\s*\d+(?:\s*[-+]\s*\d+)*\s*$", "", str(a.get("description") or ""), flags=re.I).strip() or None
        try:
            line = float(a.get("line_score"))
        except (TypeError, ValueError):
            line = None
        name = pl.get("display_name") or pl.get("name")
        out.append(dict(
            market_key=f"pp:{pres.get('id')}|{a.get('stat_type')}|{ot}|{game.get('id') or a.get('game_id')}", line_id=str(p.get("id")),
            player=name, player_source_id=str(pres.get("id") or ""), team=pl.get("team") or pl.get("team_name"), opponent=opp,
            match_source_id=str(game.get("id") or a.get("game_id") or ""), match_title=None, start_time=a.get("start_time") or ga.get("start_time"),
            stat_label=a.get("stat_type") or a.get("stat_display_name"), stat=stat, scope=scope,
            market_type="combo" if combo else "single", odds_type=ot, line=line,
            sides=pp_sides(wagers, ot, bool(a.get("adjusted_odds"))), status=a.get("status"), source_updated_at=a.get("updated_at"),
            extra={"position": pl.get("position"), "role": role(pl.get("position")), "combo_players": [x.strip() for x in str(name or "").split("+")] if combo else None,
                   "external_game_id": ga.get("external_game_id") or a.get("game_id"), "game_status": ga.get("status"),
                   "board_time": a.get("board_time"), "duration": dur, "description": a.get("description"),
                   "is_promo": a.get("is_promo"), "flash_sale_line_score": a.get("flash_sale_line_score"),
                   "adjusted_odds": a.get("adjusted_odds"), "refundable": a.get("refundable"), "is_live": a.get("is_live"),
                   "allowed_wager_types": wagers or None, "team_source_id": ((pres.get("relationships") or {}).get("team_data") or {}).get("data", {}).get("id") if isinstance(((pres.get("relationships") or {}).get("team_data") or {}).get("data"), dict) else None}))
        if (inventory is not None and p.get("type") == "projection" and p.get("id")
                and not combo and stat in ("kills", "assists", "deaths") and scope in ud_esports.LOL_SCOPES
                and a.get("status") == "pre_game" and a.get("odds_type") == "standard"
                and a.get("league_ppid") == pl.get("league") == "LoL"
                and not any(a.get(k) for k in ("is_live", "in_game", "is_promo", "adjusted_odds"))
                and a.get("flash_sale_line_score") is None and ga.get("status") in ("pre-game", "pre_game")
                and a.get("start_time") and a.get("start_time") == ga.get("start_time")
                and a.get("game_id") and a.get("game_id") == ga.get("external_game_id")
                and pres.get("id") and game.get("id") and out[-1].get("team") and opp):
            inventory.append(out[-1])
    return out


PARSERS = {"underdog": parse_underdog, "prizepicks": parse_prizepicks}
_STATE_FIELDS = ("line_id", "player", "player_source_id", "team", "opponent", "match_source_id", "start_time", "stat_label",
                 "stat", "scope", "market_type", "odds_type", "line", "sides", "status")


def state_sha(o):
    ex = o.get("extra") or {}
    return store.sha({**{k: o.get(k) for k in _STATE_FIELDS},
                      **({"ud_fantasy": ex["ud_fantasy"]} if "ud_fantasy" in ex else {}),
                      "x": {k: ex.get(k) for k in ("is_promo", "flash_sale_line_score", "live_event", "allowed_wager_types", "game_status")}})


def _insert_event(con, platform, o, event, observed_at, poll_id, raw_id, h):
    cur = con.execute(
        "INSERT INTO market_events (sport, platform, market_key, event, observed_at, poll_id, raw_id, source_updated_at, line_id, "
        "player, player_source_id, team, opponent, match_source_id, match_title, start_time, stat_label, stat, scope, market_type, "
        "odds_type, line, sides, status, state_sha, data) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (store.SPORT, platform, o["market_key"], event, observed_at, poll_id, raw_id, o.get("source_updated_at"), o.get("line_id"),
         o.get("player"), o.get("player_source_id"), o.get("team"), o.get("opponent"), o.get("match_source_id"), o.get("match_title"),
         o.get("start_time"), o.get("stat_label"), o.get("stat"), o.get("scope"), o.get("market_type"), o.get("odds_type"),
         o.get("line"), json.dumps(o.get("sides"), sort_keys=True), o.get("status"), h,
         json.dumps(o, sort_keys=True, default=str, ensure_ascii=False)))
    return cur.lastrowid


def pending(con, platform, offers):
    """How many events this poll would append (no writes): decides whether its raw copy is kept."""
    state = {r["market_key"]: dict(r) for r in con.execute("SELECT * FROM market_state WHERE platform = ?", (platform,))}
    keys = {o["market_key"] for o in offers}
    n = sum(1 for o in {o["market_key"]: o for o in offers}.values()
            if not (state.get(o["market_key"]) and state[o["market_key"]]["open"] and state[o["market_key"]]["state_sha"] == state_sha(o)))
    return n + sum(1 for k, st in state.items() if st["open"] and k not in keys)


def record(con, platform, offers, observed_at, poll_id, raw_id):
    """Append the events for one successful poll. Returns the number of events."""
    state = {r["market_key"]: dict(r) for r in con.execute("SELECT * FROM market_state WHERE platform = ?", (platform,))}
    seen, n = set(), 0
    for o in offers:
        k = o["market_key"]
        if k in seen:
            continue
        seen.add(k)
        h = state_sha(o)
        st = state.get(k)
        if st and st["open"] and st["state_sha"] == h:
            con.execute("UPDATE market_state SET last_seen = ? WHERE platform = ? AND market_key = ?", (observed_at, platform, k))
            continue
        ev = "open" if not st else ("reopen" if not st["open"] else "change")
        eid = _insert_event(con, platform, o, ev, observed_at, poll_id, raw_id, h)
        con.execute("INSERT INTO market_state (platform, market_key, state_sha, open, last_event_id, first_seen, last_seen) "
                    "VALUES (?, ?, ?, 1, ?, ?, ?) ON CONFLICT(platform, market_key) DO UPDATE SET state_sha = excluded.state_sha, "
                    "open = 1, last_event_id = excluded.last_event_id, last_seen = excluded.last_seen",
                    (platform, k, h, eid, observed_at, observed_at))
        n += 1
    open_now = [k for k, st in state.items() if st["open"] and k not in seen]
    empty_key = f"empty_polls:{platform}"
    if not offers and len(open_now) > 3:
        empties = (store.get_meta(con, empty_key, 0) or 0) + 1
        store.set_meta(con, empty_key, empties)
        if empties < 2:                       # one empty board after a full one: wait for a second poll to confirm
            return n
    else:
        store.set_meta(con, empty_key, 0)
    for k in open_now:
        last = con.execute("SELECT data FROM market_events WHERE id = ?", (state[k]["last_event_id"],)).fetchone()
        o = json.loads(last[0]) if last else {"market_key": k}
        eid = _insert_event(con, platform, o, "removed", observed_at, poll_id, raw_id, state[k]["state_sha"])
        con.execute("UPDATE market_state SET open = 0, last_event_id = ?, last_seen = ? WHERE platform = ? AND market_key = ?",
                    (eid, observed_at, platform, k))
        n += 1
    return n


SHARE_S = float(os.environ.get("LOL_MARKETS_SHARE_S", "20"))   # feeds-noblock-1221: an answer this fresh from another
                                                                # poller of the same endpoint is reused (no request)


def _plain_fetch(platform, timeout):
    req = urllib.request.Request(URLS[platform], headers=HEADERS[platform])
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def fetch(platform, timeout=30):
    """One read of a platform's LoL board -> (HTTP status, raw body). feeds-noblock-1221: through the web service's
    shared gate (feedgate: one hold / gap / hourly budget per host for every poller; a "not now" raises feedgate.Held and
    nothing is sent) and its shared results (the same endpoint read by lol/lines within SHARE_S is reused). FEEDGATE=0:
    exactly the plain read as before."""
    from urllib.parse import urlsplit
    try:
        import feedgate
    except ImportError:                                   # pragma: no cover - the package ships with the app
        return _plain_fetch(platform, timeout)
    host = urlsplit(URLS[platform]).hostname
    if not feedgate.gated(host):
        return _plain_fetch(platform, timeout)
    g = feedgate.gate("web")
    got = {}

    def send():
        g.before(host)
        try:
            status, raw = _plain_fetch(platform, timeout)
        except urllib.error.HTTPError as e:
            g.after(host, e.code, e.headers.get("Retry-After") if e.headers else None)
            raise
        g.after(host, status)
        got["status"] = status
        return raw
    raw, _at, _reused = g.shared(feedgate.key(URLS[platform]), SHARE_S, send)
    return got.get("status", 200), raw


WRITE_TRIES = 3          # a poll's writes wait out a long build transaction on the same file (busy timeout 60 s per try)
WRITE_RETRY_S = 5


def _locked(e):
    return isinstance(e, sqlite3.OperationalError) and ("locked" in str(e) or "busy" in str(e))


def poll(con, platform, fetcher=None):
    """One poll of one platform: fetch, parse, append events. Failures are recorded and change nothing else. The fetch runs
    once; when the database is locked (the build's long write on the same file, audit 2026-11-28: 4 lost Underdog polls in
    25 h) the same response is written again after a rollback, up to WRITE_TRIES times - never a second request."""
    t0 = time.time()
    inventory = []
    fetched = _fetch_parse(platform, fetcher, inventory)
    ra = _RETRY_AFTER.pop(platform, None)
    held = _HELD.pop(platform, None)
    if held is not None:
        # feeds-noblock-1221: the shared gate sent nothing (a provider hold, the hourly budget or the pace). Not a poll:
        # no market_polls row, no failure count - the worker looks again when the gate opens
        return {"ok": False, "held": True, "retry_after": held, "error": fetched[3]}
    for attempt in range(WRITE_TRIES):
        try:
            out = _write(con, platform, t0, *fetched)
            _remember_inventory(platform, fetched[0], fetched[4] if out.get("ok") else None, inventory)
            if platform == "underdog":
                _remember_prices(fetched[0], fetched[2], fetched[4] if out.get("ok") else None)
            return dict(out, retry_after=ra) if ra else out
        except sqlite3.OperationalError as e:
            if not _locked(e) or attempt == WRITE_TRIES - 1:
                raise
            try:
                con.rollback()
            except sqlite3.Error:
                pass
            time.sleep(WRITE_RETRY_S)


# Only the latest committed read may supply a quote without a forecast.
# This proof is ephemeral and never changes a state digest, forecast or receipt.
_INVENTORY = {}


def _remember_inventory(platform, at, offers, verified):
    _INVENTORY[platform] = set()
    if not offers or not verified:
        return
    keys = Counter(o["market_key"] for o in offers)
    ids = Counter(str(o.get("line_id")) for o in offers)
    _INVENTORY[platform] = {(_price_key(o, at), state_sha(o)) for o in verified
                            if o.get("line_id") and keys[o["market_key"]] == ids[str(o["line_id"])] == 1}


def verified_quote(r):
    return (_price_key(r, r["checked_at"]), r["state_sha"]) in _INVENTORY.get(r["platform"], ())


_UD_PRICES = {}  # Private to this worker's latest committed poll, never in market_events or a forecast.


def _price_key(o, at):
    return (at, o.get("market_key"), o.get("line_id"), o.get("player"), o.get("match_source_id"),
            o.get("start_time"), o.get("stat"), o.get("scope"), o.get("line"))


def _remember_prices(at, raw, offers):
    global _UD_PRICES
    _UD_PRICES = {}
    if not offers or not any(o.get("odds_type") == "alternate" for o in offers):
        return
    try:
        # League's ordinary balanced market can have unequal payouts. Only
        # provider-labelled alternate lines belong on this card.
        base = [o for o in offers if o.get("odds_type") == "balanced" and o.get("status") == "active"]
        prices = ud_prices.ladders(json.loads(raw), "LOL", (o["line_id"] for o in base), at, 900,
                                   balanced_anchors=True)
        _UD_PRICES = {_price_key(o, at): prices[str(o["line_id"])] for o in base if str(o["line_id"]) in prices}
    except (KeyError, TypeError, ValueError):
        return


def price_ladder(row, now):
    if (row.get("sport") != "lol" or row.get("platform") != "underdog" or row.get("odds_type") != "balanced"
            or row.get("market_type") != "single" or row.get("link_status") != "matched"
            or not row.get("pid") or not row.get("sid") or row.get("scope") not in ud_esports.LOL_SCOPES
            or row.get("stat") not in ("kills", "assists", "fantasy_points")):
        return []
    return ud_prices.fresh(_UD_PRICES.get(_price_key(row, row.get("checked_at"))), row.get("start_time"), now)


_RETRY_AFTER = {}         # audit-1215 #66: platform -> the provider's Retry-After (s) from this poll's refused fetch
_HELD = {}                # feeds-noblock-1221: platform -> seconds until the shared gate lets a read go (nothing was sent)


def _retry_after_s(value):
    """Retry-After header -> seconds (delta-seconds or an HTTP date); None when absent or unreadable."""
    if not value:
        return None
    v = str(value).strip()
    try:
        return max(0.0, float(v))
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        return max(0.0, parsedate_to_datetime(v).timestamp() - time.time())
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _check_market_response(platform, http, body):
    """Only a successful, complete answer can remove open markets."""
    if http != 200 or not isinstance(body, dict) or body.get("error") or body.get("errors"):
        raise ValueError("invalid market response")
    pp = platform == "prizepicks"
    rows = body.get("data" if pp else "over_under_lines")
    if not isinstance(rows, list):
        raise ValueError("missing market list")
    ids = set()
    for row in rows:
        key = row.get("id") if isinstance(row, dict) else None
        if type(key) not in (str, int) or not key or str(key) in ids:
            raise ValueError("invalid market identity")
        ids.add(str(key))
    meta, links = body.get("meta", {}), body.get("links", {})
    if (not isinstance(meta, dict) or not isinstance(links, dict)
            or any(links.get(k) for k in ("next", "prev", "previous"))):
        raise ValueError("incomplete market links")
    for page in (body, meta, body.get("pagination", {}), meta.get("pagination", {})):
        if (not isinstance(page, dict) or any(page.get(k) for k in
                ("partial", "truncated", "errors", "error", "has_more", "next_page"))
                or page.get("current_page") not in (None, 1) or page.get("total_pages") not in (None, 1)
                or page.get("total_count") not in (None, len(rows))):
            raise ValueError("incomplete market page")
    resources = ("included",) if pp else ("appearances", "players")
    if rows and (any(not isinstance(body.get(k), list) or not body[k] for k in resources)
                 or not pp and not any(isinstance(body.get(k), list) and body[k] for k in ("games", "solo_games"))):
        raise ValueError("missing market references")


def _fetch_parse(platform, fetcher, inventory=None):
    at = store.now_iso()
    http, raw, err = None, None, None
    _RETRY_AFTER.pop(platform, None)
    _HELD.pop(platform, None)
    try:
        http, raw = (fetcher or fetch)(platform)
        body = json.loads(raw)
        _check_market_response(platform, http, body)
        offers = PARSERS[platform](body, inventory=inventory)
        if platform == "prizepicks":
            try:
                from . import portraits
                portraits.remember_pp(body)
            except Exception:
                pass  # optional player art never changes a quote or the poll outcome
        if platform == "underdog" and body.get("over_under_lines") and not offers:
            raise ValueError("lines present but none parsed - format change?")
    except urllib.error.HTTPError as e:
        http, err = e.code, f"HTTP {e.code}"
        ra = _retry_after_s(e.headers.get("Retry-After") if e.headers else None)
        if ra:
            _RETRY_AFTER[platform] = ra
    except Exception as e:
        if getattr(e, "held", False) and hasattr(e, "until"):
            _HELD[platform] = max(1.0, float(getattr(e, "wait", 0) or 0))
        err = f"{type(e).__name__}: {str(e)[:200]}"
    return at, http, raw, err, (offers if not err else None)


def _write(con, platform, t0, at, http, raw, err, offers):
    body_sha = store.sha(raw.decode("utf-8", "replace")) if raw else None
    if err:
        last_raw = store.get_meta(con, f"raw_err_at:{platform}")
        raw_id = None
        if raw and (not last_raw or last_raw < store.now_iso(time.time() - 3600)):
            raw_id = store.save_raw(con, platform, URLS[platform], {}, raw, status="error", fetched_at=at)
            store.set_meta(con, f"raw_err_at:{platform}", at)
        con.execute("INSERT INTO market_polls (platform, polled_at, ok, http, n_markets, n_events, error, body_sha, raw_id, seconds) "
                    "VALUES (?, ?, 0, ?, NULL, 0, ?, ?, ?, ?)", (platform, at, http, err, body_sha, raw_id, round(time.time() - t0, 2)))
        con.commit()
        return {"ok": False, "error": err, "http": http}
    pid = con.execute("INSERT INTO market_polls (platform, polled_at, ok, http, n_markets, n_events, error, body_sha, raw_id, seconds) "
                      "VALUES (?, ?, 1, ?, ?, 0, NULL, ?, NULL, NULL)", (platform, at, http, len(offers), body_sha)).lastrowid
    # the raw copy goes in first so every event can point at the exact response it came from; a poll with no event
    # keeps a copy only every RAW_SAMPLE_S (its offers are identical to the last kept copy's except volatile fields)
    last_sample = store.get_meta(con, f"raw_at:{platform}")
    keep_raw = pending(con, platform, offers) > 0 or not last_sample or last_sample < store.now_iso(time.time() - RAW_SAMPLE_S)
    raw_id = store.save_raw(con, platform, URLS[platform], {}, raw, n_rows=len(offers), fetched_at=at) if keep_raw else None
    n = record(con, platform, offers, at, pid, raw_id)
    if raw_id:
        store.set_meta(con, f"raw_at:{platform}", at)
    con.execute("UPDATE market_polls SET n_events = ?, raw_id = ?, seconds = ? WHERE id = ?", (n, raw_id, round(time.time() - t0, 2), pid))
    con.commit()
    return {"ok": True, "markets": len(offers), "events": n}


def status(con):
    out = {}
    for platform in URLS:
        last = con.execute("SELECT polled_at, ok, http, n_markets, n_events, error FROM market_polls WHERE platform = ? "
                           "ORDER BY id DESC LIMIT 1", (platform,)).fetchone()
        last_ok = con.execute("SELECT polled_at, n_markets FROM market_polls WHERE platform = ? AND ok = 1 ORDER BY id DESC LIMIT 1",
                              (platform,)).fetchone()
        day = store.now_iso(time.time() - 86400)
        polls = con.execute("SELECT COUNT(*), SUM(ok) FROM market_polls WHERE platform = ? AND polled_at >= ?", (platform, day)).fetchone()
        ev = {r[0]: r[1] for r in con.execute("SELECT event, COUNT(*) FROM market_events WHERE platform = ? GROUP BY event", (platform,))}
        first = con.execute("SELECT MIN(observed_at) FROM market_events WHERE platform = ?", (platform,)).fetchone()[0]
        open_ = con.execute("SELECT COUNT(*) FROM market_state WHERE platform = ? AND open = 1", (platform,)).fetchone()[0]
        by = [dict(r) for r in con.execute(
            "SELECT stat, scope, market_type, odds_type, COUNT(*) AS markets FROM (SELECT DISTINCT market_key, stat, scope, "
            "market_type, odds_type FROM market_events WHERE platform = ?) GROUP BY stat, scope, market_type, odds_type ORDER BY markets DESC",
            (platform,))]
        out[platform] = {"last_poll": dict(last) if last else None, "last_ok": dict(last_ok) if last_ok else None,
                         "polls_24h": polls[0], "ok_24h": polls[1] or 0, "events": ev, "archive_since": first,
                         "open_markets": open_, "markets_by_kind": by}
    return out
