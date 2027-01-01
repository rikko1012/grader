"""Extra book providers (Phase 4): a sport-neutral registry, ONE background poller for direct feeds, and a health record per source.

Config, rules and payouts: book_providers.json (each rule with its source; what no source states stays unknown).
Flags: one per provider (SCOUT_BOOK_SLEEPER, SCOUT_BOOK_DABBLE, SCOUT_BOOK_FANDUEL, SCOUT_BOOK_BETRIVERS, SCOUT_BOOK_ODDSAPI); the running
server turns on the ones that need no key (server.DEFAULT_ON), Render "0" turns one off. Apps that refuse this server, need a login or
a location check, or have no board that answers without an account (Betr, ParlayPlay, Boom, Pick6, Thrive, Fliff ...) are
listed under "blocked" in the config with the evidence: no flag, no poller, a "blocked" row on the admin coverage page.
hs-1 (2026-12-09): HotStreak left "blocked" on the owner's partner attestation; it is a direct board like Splash / EPICK
(SCOUT_BOOK_HOTSTREAK + SCOUT_DFS_HOTSTREAK, board_only) and the only provider that sends one extra header: its API's client
version field (feed.version_header / feed.client_version), see poll_hotstreak.
dfs-2 (2026-12-09): Splash and EPICK are direct pick'em boards like Sleeper / Dabble; each also needs its board flag
(SCOUT_DFS_SPLASH / SCOUT_DFS_EPICK, config "board_flag"), and stays on its own board tab only ("board_only": never in the +EV,
arbitrage or market-edge sheets).
Off, nothing here runs: no thread, no request, no file.

Direct feeds (Sleeper, Dabble, Splash, EPICK, HotStreak) are polled by one daemon thread, never by a member request, so 700 members at once cost nothing
upstream. Each poll:
  - rate limit: no poll before poll_s since the last attempt;
  - conditional GET (If-None-Match): an unchanged answer is a 304 and is not parsed again;
  - retries: up to `tries` attempts inside one poll, only for network errors and 5xx, with a short growing gap;
  - backoff: after a failed poll the next one waits backoff_base_s x 2^(failures-1) (capped at backoff_max_s, +-20% jitter);
    a Retry-After header wins when it is longer. 429 / 403 are never retried inside the poll; a 403 (the site refuses this
    server) waits refused_backoff_s and shows "refused" on the admin page: a refusal is never worked around;
  - freshness: offers carry observed_at (our last good read) and source_at (the provider's own update time). After
    stale_after_s without a good read the provider is "stale" and its lines are hidden, never shown as current
    (transient-failure rule: a blip hides a line, it never changes one).
Sports-service providers (FanDuel, BetRivers, The Odds API) are not polled here: the sports service collects them and their rows
arrive in the NBA / NFL snapshots this server already reads (workspace_sports). Their health is measured from those rows.

This module imports no CS2, LoL or sports code."""
from __future__ import annotations

import gzip
from bisect import bisect_right
import json
import math
import os
import random
import re
import statistics
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import dabble_resume
import epick_hold
import feed_budget
import pickem_extra
import pickem_pages
import sleeper_extra

DABBLE_DENIED = (401, 403, 451)
DABBLE_STOP = (*DABBLE_DENIED, 429)

CONFIG_PATH = Path(__file__).with_name("book_providers.json")
UA = "1TimeScout/1.0 (+https://cs2-scout.onrender.com; partner line reader)"
_CFG = {"doc": None}
_LOCK = threading.Lock()
_THREAD = {"t": None, "dir": None}
_STATE = {}                         # provider id -> dict (see _blank)
SLEEPER_SPORT = {"cs": "cs2", "lol": "lol", "nba": "nba", "nfl": "nfl"}
SLEEPER_CODE = {v: k for k, v in SLEEPER_SPORT.items()}


def config():
    if _CFG["doc"] is None:
        _CFG["doc"] = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    return _CFG["doc"]


def providers():
    import book_tabs
    table = book_tabs.widen(config()["providers"])           # all-props-1222: the sportsbooks' tabs on the other leagues
    # Keep the original NFL-only contract on rollback. The web tier never
    # contacts Hard Rock. Only the existing sports relay supplies NBA rows.
    # SPORTS_HARDROCK_NBA=0 (prices-fix-1221; same name and meaning as on scout-sports-api, set it on both) = NFL only.
    if (os.getenv("SCOUT_BOOK_HARDROCK") == "1" and os.getenv("SCOUT_PICKEM_EXTRA") == "1"
            and os.getenv("SCOUT_RESEARCH_1220", "1") == "1" and os.getenv("SPORTS_HARDROCK_NBA", "1") != "0"):
        hr = table.get("hardrockbet") or {}
        if hr.get("relay_sports"):
            return dict(table, hardrockbet=dict(hr, sports=hr["sports"] + hr["relay_sports"]))
    return table


def enabled(pid):
    """The provider's own flag is "1". dfs-2 boards (Splash, EPICK) also need their board flag (config "board_flag",
    SCOUT_DFS_<KEY>): either one "0" = the provider does not exist on this server (no poller, no tab, no request)."""
    p = providers().get(pid)
    if not p or not p.get("flag") or os.environ.get(p["flag"], os.environ.get(p.get("default_flag", ""), "0")) != "1":
        return False
    return not p.get("board_flag") or os.environ.get(p["board_flag"], "0") == "1"


def enabled_ids():
    return [pid for pid in providers() if enabled(pid)]


def public(pid):
    """What a member page may know about a provider: label, kind, sports and rules with sources. Never a feed URL or a key."""
    p = providers()[pid]
    out = {"id": pid, "label": p["label"], "short": p.get("short"), "kind": p["kind"], "sports": list(p["sports"]),
           "rules": p.get("rules") or {}}
    if p.get("source") == "direct":
        import dfs_platforms
        if dfs_platforms.on(pid):
            out["graded"] = True               # QA 2026-12-10 books-12: a graded DFS tab is never labelled "view only"
    return out


def features():
    """/me: the enabled providers, or None (flag-off pages carry no key at all)."""
    ids = enabled_ids()
    return [public(pid) for pid in ids if pid != "epick" or not state(pid).get("withdrawn")] or None


def norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


# ------------------------------------------------------------------------------------------------------------- state

def _blank(pid):
    return {"id": pid, "offers": [], "at": None, "attempt_at": None, "next_at": 0.0, "failures": 0, "backoff_until": 0.0,
            "last_error": None, "last_status": None, "etag": None, "requests": 0, "not_modified": 0, "parsed_at": None,
            "skipped": {}, "players": {}, "lookups": 0}


def state(pid):
    with _LOCK:
        return _STATE.setdefault(pid, _blank(pid))


def reset():
    """Tests: forget every provider state and the cached config."""
    with _LOCK:
        _STATE.clear()
    _CFG["doc"] = None
    _DABBLE_LAST.clear()
    _DABBLE_BG.clear()


# ------------------------------------------------------------------------------------------------------------ http

class FetchError(Exception):
    def __init__(self, msg, status=None, retry_after=None):
        super().__init__(msg)
        self.status, self.retry_after = status, retry_after


def _retry_after(v):
    try:
        return max(0.0, float(v))
    except (TypeError, ValueError):
        pass
    try:                                    # audit-1215 #37: the HTTP-date form of Retry-After
        from email.utils import parsedate_to_datetime
        return max(0.0, parsedate_to_datetime(str(v)).timestamp() - time.time()) if v else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


_IP_TEXT = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\b(?:[0-9A-Fa-f]{1,4}:){2,7}[0-9A-Fa-f]{0,4}\b")


def _refusal_note(e):
    """What a refusing server said, for the owner's coverage page: which system answered and its own sentence. No address, no cookie."""
    note = {"status": e.code}
    try:
        h = e.headers or {}
        for name, key in (("Server", "server"), ("cf-mitigated", "mitigated"), ("CF-Ray", "ray"), ("Content-Type", "type")):
            if h.get(name):
                note[key] = _IP_TEXT.sub("[address]", str(h.get(name)))[:80]
        raw = e.read(65536) or b""
        if (h.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        text = raw.decode("utf-8", "replace")
        title = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
        if title:
            note["title"] = _IP_TEXT.sub("[address]", " ".join(title.group(1).split()))[:120]
        text = re.sub(r"<(script|style|head)\b.*?</\1>|<[^>]+>", " ", text, flags=re.S | re.I)
        text = _IP_TEXT.sub("[address]", " ".join(text.split()))[:200]
        if text:
            note["text"] = text
    except Exception:                       # noqa: BLE001 - a note never changes how a refusal is handled
        pass
    return note


def http_get(url, etag=None, timeout=12.0, tries=2, opener=None, sleep=time.sleep, headers=None):
    """-> (status, body bytes or None for 304, etag). Retries network errors and 5xx only; raises FetchError otherwise.
    headers: extra request headers a provider's config names (HotStreak's client version field only); the User-Agent, Accept and
    Accept-Encoding are always the repo's own and are never replaced."""
    last = None
    extra = {k: v for k, v in (headers or {}).items() if k.lower() not in ("user-agent", "accept", "accept-encoding", "cookie")}
    for attempt in range(max(1, tries)):
        headers = {**extra, "User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip"}
        if etag:
            headers["If-None-Match"] = etag
        req = urllib.request.Request(url, headers=headers)
        try:
            with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
                raw = r.read(32 * 1024 * 1024 + 1)
                if len(raw) > 32 * 1024 * 1024:
                    raise FetchError("answer too large", r.status)
                if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                return r.status, raw, r.headers.get("ETag")
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return 304, None, etag
            ra = _retry_after(e.headers.get("Retry-After") if e.headers else None)
            last = FetchError(f"HTTP {e.code}", e.code, ra)
            if e.code in (401, 403, 451):
                last.note = _refusal_note(e)
            if e.code < 500 or (ra and (url.startswith(providers()["dabble"]["feed"]["base_url"] + "/")
                                        or url == providers()["epick"]["feed"]["board_url"])):
                raise last
        except FetchError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            last = FetchError(type(e).__name__)
        if attempt + 1 < tries:
            sleep(0.5 * (attempt + 1))
    raise last


# ------------------------------------------------------------------------------------------------------- scheduling

def due(st, feed, now):
    return now >= st["next_at"] and now >= st["backoff_until"]


def on_success(st, feed, now):
    st.update(at=now, failures=0, backoff_until=0.0, last_error=None, next_at=now + feed["poll_s"])


def on_failure(st, feed, now, err, rand=random.random):
    st["failures"] += 1
    wait = min(feed["backoff_max_s"], feed["backoff_base_s"] * 2 ** (st["failures"] - 1)) * (0.8 + 0.4 * rand())
    if getattr(err, "retry_after", None):
        cap = dabble_resume.MAX_UTC - now if st.get("id") in ("dabble", "epick") else 6 * 3600
        wait = max(wait, min(err.retry_after, cap))
    status = getattr(err, "status", None)
    if status in (403, 410) or (st.get("id") == "dabble" and status in DABBLE_DENIED):
        wait = max(wait, feed.get("refused_backoff_s", feed["backoff_max_s"]))
    st.update(backoff_until=now + wait, next_at=now + max(wait, feed["poll_s"]), last_error=str(err)[:80],
              last_status=getattr(err, "status", None))
    if getattr(err, "note", None):
        st["refusal"] = dict(err.note, at=now)
    if st.get("id") == "dabble":            # feeds-noblock-1221: the next Dabble poll is one probe request (_dabble_probe)
        st.pop("recovery_lists", None)
        st.update(probe=True, ramp_step=None, lone_fails=0)


def freshness(st, feed, now):
    """ok / stale / starting: lines are shown only while ok."""
    if st.get("id") == "dabble" and "recovery_lists" in st and (
            not st["at"] or not st["offers"] or now >= int(st["at"] + feed["stale_after_s"])):
        return "starting"
    if not st["at"]:
        return "starting" if not st["failures"] else "failing"
    if st.get("id") == "dabble" and (now < st["at"] or now >= int(st["at"] + feed["stale_after_s"])):
        return "stale"
    if now - st["at"] > feed["stale_after_s"]:
        return "stale"
    return "ok"


# ---------------------------------------------------------------------------------------------------------- Sleeper

def _player_cache_path(data_dir):
    return Path(data_dir) / "book_providers_players.json"


def load_players(data_dir):
    try:
        return json.loads(_player_cache_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_players(data_dir, players):
    p = _player_cache_path(data_dir)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(players, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, p)


def player_name(doc, sport):
    """Display name a board uses: the gamer tag for esports, first + last for NBA / NFL."""
    if sport in ("cs2", "lol"):
        return (doc.get("metadata") or {}).get("username") or doc.get("username") or ""
    return " ".join(x for x in (doc.get("first_name"), doc.get("last_name")) if x)


def parse_sleeper(body, now, players, stats):
    """Raw /lines/available answer -> (offers, skipped counts, wanted player ids). Pure: no network, no clock."""
    offers, skipped, wanted = [], {}, set()

    def skip(why):
        skipped[why] = skipped.get(why, 0) + 1
    for r in body if isinstance(body, list) else []:
        try:
            sport = SLEEPER_SPORT.get(r.get("sport"))
            if sport is None:
                continue
            if r.get("status") != "active" or r.get("game_status") != "pre_game":
                skip("not open before the game"); continue
            if r.get("subject_type") != "player" or r.get("outcome_type") != "over_under":
                skip("not a player over / under"); continue
            if r.get("line_type") != "normal":
                skip("alternate or promo line"); continue
            mapped = (stats.get(sport) or {}).get(r.get("wager_type"))
            if not mapped:
                skip(f"unmapped stat: {sport} {r.get('wager_type')}"[:60]); continue
            sides = {o.get("outcome"): o for o in r.get("options") or [] if o.get("status") == "active"}
            lines = {o.get("outcome_value") for o in sides.values()}
            if len(lines) != 1 or not sides:
                skip("sides disagree on the line"); continue
            line = float(next(iter(lines)))

            def side(name):
                o = sides.get(name)
                try:
                    m = float(o["payout_multiplier"]) if o else None
                except (TypeError, ValueError, KeyError):
                    m = None
                return {"offered": m is not None and m > 1, "payout": m if m and m > 1 else None, "price": None,
                        "line_id": str(o.get("line_id")) if o else None}
            sid = str(r.get("subject_id"))
            pdoc = (players.get(sport) or {}).get(sid)
            if not pdoc:
                wanted.add((sport, sid))
                skip("player name not read yet"); continue
            team = next((o.get("subject_team") for o in sides.values() if o.get("subject_team")), None) or pdoc.get("team")
            upd = r.get("updated_at")
            offers.append({"provider": "sleeper", "book": "sleeper", "sport": sport, "raw_stat": r.get("wager_type"), "stat": mapped[0],
                           "period": mapped[1], "subject_id": sid, "player": pdoc.get("name") or "", "player_norm": norm(pdoc.get("name")),
                           "team": team or "", "team_norm": norm(team), "game_id": str(r.get("game_id") or ""), "line": line,
                           "over": side("over"), "under": side("under"),
                           "source_at": float(upd) / 1000.0 if isinstance(upd, (int, float)) else None, "observed_at": now})
        except (TypeError, ValueError, KeyError, AttributeError):
            skip("unreadable line")
    return offers, skipped, wanted


def poll_sleeper(data_dir, now=None, fetch=http_get, sleep=time.sleep, clock=time.time):
    """One scheduled Sleeper poll. Returns the provider state. Never raises."""
    pid = "sleeper"
    p = providers()[pid]
    feed, st = p["feed"], state(pid)
    now = clock() if now is None else now
    if not due(st, feed, now):
        return st
    st["attempt_at"] = now
    if not st["players"]:
        st["players"] = load_players(data_dir)
    active = sleeper_extra.leagues()
    url = sleeper_extra.lines_url(st, feed["lines_url"], active)
    started = clock() if active else None
    try:
        st["requests"] += 1
        status, raw, etag = fetch(url, etag=st["etag"], timeout=feed["timeout_s"], tries=feed["tries"])
        st["last_status"] = status
        if status == 304:
            if st.get("_body") is None or (active and (not st["etag"] or "_extra_source" not in st)):
                st["etag"] = None
                raise FetchError("not modified, but no copy is held")
            st["not_modified"] += 1
            body = st["_body"]
        else:
            body = json.loads(raw)
            if active:
                sleeper_extra.capture(st, body, active, now, p["stats"])
            st["etag"] = etag
            # keep only our sports' rows without the history arrays (a few hundred KB), never the whole answer
            drop = ("recent_performance", "pick_stats")
            st["_body"] = [{k: v for k, v in r.items() if k not in drop} for r in body
                           if isinstance(r, dict) and isinstance(r.get("sport"), str)
                           and r["sport"] in SLEEPER_SPORT] if isinstance(body, list) else []
            del raw
            body = st["_body"]
    except FetchError as e:
        on_failure(st, feed, now, e)
        return st
    except (TypeError, ValueError):
        if active:
            st["extra_rows"] = {}
            st.pop("_extra_source", None)
            st["etag"] = None
        on_failure(st, feed, now, FetchError("unreadable answer"))
        return st
    stats = p["stats"]
    offers, skipped, wanted = parse_sleeper(body, now, _names(st["players"]), stats)
    # names for players not seen before: a bounded number per poll, spaced out, cached on disk for player_cache_days
    # audit-1215 #11: a refused lookup (429 / 403 / Retry-After) holds the name LOOKUPS only (st["lookups_until"]); the
    # lines poll keeps its own cadence and freshness. Players without a name stay unshown, as before.
    looked, changed = 0, False
    keep_s = feed["player_cache_days"] * 86400
    # Supplemental identities use only the unneeded tail of the same lookup budget.
    extra = sleeper_extra.lookup_order(st, now, keep_s, wanted, feed["player_lookups_per_poll"]) if active else []
    for sport, sid in sorted(wanted) + extra:
        if looked >= feed["player_lookups_per_poll"] or now < (st.get("lookups_until") or 0.0):
            break
        secondary = (sport, sid) not in wanted
        code, timeout = SLEEPER_CODE.get(sport, sport), feed["timeout_s"]
        if secondary:
            left = sleeper_extra.MAX_SECONDS - (clock() - started) - feed["player_lookup_gap_s"]
            if left < 1:
                break
            timeout = min(left, timeout, sleeper_extra.MAX_FETCH)
            sleeper_extra.attempt(st, sport, sid)
        looked += 1
        try:
            st["requests"] += 1
            _, raw, _ = fetch(feed["player_url"].format(sport=code, id=sid), timeout=timeout, tries=1)
            doc = json.loads(raw) if raw else None
        except FetchError as e:
            if e.status in (403, 429) or e.retry_after:
                st["lookup_failures"] = (st.get("lookup_failures") or 0) + 1
                wait = (min(e.retry_after, 6 * 3600) if e.retry_after else
                        min(feed["backoff_max_s"], feed["backoff_base_s"] * 2 ** (st["lookup_failures"] - 1)))
                if e.status == 403:   # a refusal is never worked around: the provider path's 403 floor (on_failure)
                    wait = max(wait, feed.get("refused_backoff_s", feed["backoff_max_s"]))
                st["lookups_until"] = now + wait + (max(0, clock() - started) if secondary else 0)
                st["lookup_status"], st["lookup_error"] = e.status, ("player lookups refused: " + str(e))[:80]
                break
            doc = None
        except ValueError:
            doc = None
        if sport in active and sleeper_extra.remember(st, sport, sid, doc, now):
            st["lookup_failures"], st["lookup_error"] = 0, None
        elif secondary:
            sleeper_extra.failed(st, sport, sid, doc, now)      # not asked again every poll (negative cache with a hold)
        if not secondary and isinstance(doc, dict) and doc.get("player_id"):
            st["players"].setdefault(sport, {})[sid] = {"name": player_name(doc, sport), "team": doc.get("team"), "at": now}
            st["lookup_failures"], st["lookup_error"] = 0, None
            changed = True
        sleep(feed["player_lookup_gap_s"])
    st["lookups"] += looked
    if changed:
        try:
            save_players(data_dir, st["players"])
        except OSError:
            pass
        offers, skipped, _ = parse_sleeper(body, now, _names(st["players"]), stats)
    for sport in list(st["players"]):
        st["players"][sport] = {k: v for k, v in st["players"][sport].items() if now - (v.get("at") or 0) <= keep_s}
    st.update(offers=offers, skipped=skipped, parsed_at=now)
    if active:
        sleeper_extra.publish(st, now, feed)
    on_success(st, feed, now)
    # the admin status names a lookup refusal while its hold lasts; the lines read stays a success (no failure, backoff or stale)
    if st.get("lookup_error") and now < (st.get("lookups_until") or 0.0):
        st.update(last_status=st["lookup_status"], last_error=st["lookup_error"])
    return st


def _names(players):
    return {s: {k: {"name": v.get("name"), "team": v.get("team")} for k, v in d.items()} for s, d in players.items()}


# ----------------------------------------------------------------------------------------------------------- Dabble
# api.dabble.com, read without credentials (2026-11-05). Discovery: /competitions/active/ (a competition by its exact name) ->
# /competitions/{id}/sport-fixtures (fixture ids and start times only, re-read every fixtures_refresh_s; NFL is 4 MB) ->
# /sportfixtures/details/{id} per fixture starting within horizon_h (conditional on its ETag). Lines come only from the structured
# playerProps rows (one per side: player, team, stats keys, value, lineType) joined to prices on (marketId, selectionId); market and
# selection name strings are never parsed. A side without a price row is a stale selection and is not offered.
# Review 2026-11-05: each offer carries its fixture's teams and start (workspace_books.match checks both against the board's match);
# one poll stays inside poll_budget_s and stops after max_failures_in_a_row network failures (the poller thread is shared with
# Sleeper); the fixture cap is per sport and counted; one sport's list failing keeps its previous ids; discovery that finds none
# of the configured competitions is a failure, never a green 0. Dabble's price never enters +EV / arbitrage math (price_comparable).

def _iso_ts(v):
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


def dabble_stat_key(stats):
    """playerProps.stats -> the config key: one stat as is, a combo as its keys joined with '+' in sorted order."""
    if not isinstance(stats, list) or not stats or not all(isinstance(x, str) and x for x in stats):
        return None
    return "+".join(sorted(stats))


def parse_dabble_competitions(doc, wanted):
    """/competitions/active/ -> {sport: competition id}. Exact name first; the configured id only when that name is absent."""
    rows = ((doc or {}).get("data") or {}).get("activeCompetitions") or []
    rows = [c for c in rows if isinstance(c, dict)]
    out = {}
    for sport, want in wanted.items():
        by_name = [c.get("id") for c in rows if c.get("name") == want["name"]]
        if len(by_name) == 1 and by_name[0]:
            out[sport] = by_name[0]
        elif any(c.get("id") == want["id"] for c in rows):
            out[sport] = want["id"]
    return out


def parse_dabble_fixtures(doc, now, horizon_s):
    """/competitions/{id}/sport-fixtures -> [(fixture id, start epoch)] open and starting within horizon_s. Only ids and times kept."""
    out = []
    for f in (doc or {}).get("data") or []:
        if not isinstance(f, dict) or f.get("status") != "Open" or not f.get("id"):
            continue
        t = _iso_ts(f.get("advertisedStart"))
        if t is not None and now < t <= now + horizon_s:
            out.append((str(f["id"]), t))
    return out


# Dabble names NBA / NFL teams in full ("Orlando Magic"); the board uses ESPN codes ("ORL"). An exact full-name table, never fuzzy:
# a name not in it stays as it is and the line is counted "team does not match".
# Full team name -> the BOARD's team code (workspace_sports.team_code / sports/names.py TEAM_ABBR: GSW, NOP, NYK, SAS, UTA, WAS),
# never ESPN's short code: workspace_books.match compares this code with the board player's team, so ESPN's GS / NO / NY / SA /
# UTAH / WSH left every Dabble line of those six NBA teams (and Splash's / Dabble's NFL Washington lines) out as "team does not
# match" (audit-matching-1210: 254 of 1,375 Dabble NBA offers on 2026-12-10). tests/test_dabble_codes_1210.py keeps every
# value equal to workspace_sports.team_code of itself.
DABBLE_TEAM_CODES = {
    "nba": {"Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN", "Charlotte Hornets": "CHA", "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE", "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN", "Detroit Pistons": "DET", "Golden State Warriors": "GSW", "Houston Rockets": "HOU", "Indiana Pacers": "IND", "LA Clippers": "LAC", "Los Angeles Clippers": "LAC", "Los Angeles Lakers": "LAL", "Memphis Grizzlies": "MEM", "Miami Heat": "MIA", "Milwaukee Bucks": "MIL", "Minnesota Timberwolves": "MIN", "New Orleans Pelicans": "NOP", "New York Knicks": "NYK", "Oklahoma City Thunder": "OKC", "Orlando Magic": "ORL", "Philadelphia 76ers": "PHI", "Phoenix Suns": "PHX", "Portland Trail Blazers": "POR", "Sacramento Kings": "SAC", "San Antonio Spurs": "SAS", "Toronto Raptors": "TOR", "Utah Jazz": "UTA", "Washington Wizards": "WAS"},
    "nfl": {"Arizona Cardinals": "ARI", "Atlanta Falcons": "ATL", "Baltimore Ravens": "BAL", "Buffalo Bills": "BUF", "Carolina Panthers": "CAR", "Chicago Bears": "CHI", "Cincinnati Bengals": "CIN", "Cleveland Browns": "CLE", "Dallas Cowboys": "DAL", "Denver Broncos": "DEN", "Detroit Lions": "DET", "Green Bay Packers": "GB", "Houston Texans": "HOU", "Indianapolis Colts": "IND", "Jacksonville Jaguars": "JAX", "Kansas City Chiefs": "KC", "Las Vegas Raiders": "LV", "Los Angeles Chargers": "LAC", "Los Angeles Rams": "LAR", "Miami Dolphins": "MIA", "Minnesota Vikings": "MIN", "New England Patriots": "NE", "New Orleans Saints": "NO", "New York Giants": "NYG", "New York Jets": "NYJ", "Philadelphia Eagles": "PHI", "Pittsburgh Steelers": "PIT", "San Francisco 49ers": "SF", "Seattle Seahawks": "SEA", "Tampa Bay Buccaneers": "TB", "Tennessee Titans": "TEN", "Washington Commanders": "WAS"},
}


def _dabble_team(sport, name):
    return (DABBLE_TEAM_CODES.get(sport) or {}).get(name, name)


def _board_id(value):
    return type(value) is int or (isinstance(value, str) and bool(value.strip()))


def _dabble_records(event, key):
    """Only rows with usable join keys can participate in the price lookup."""
    rows = event.get(key)
    if not isinstance(rows, list):
        return
    field = "id" if key == "markets" else "marketId"
    for row in rows:
        if not isinstance(row, dict) or not _board_id(row.get(field)):
            continue
        if key == "prices" and not _board_id(row.get("selectionId")):
            continue
        if key == "playerProps" and type(row.get("value")) not in (int, float, str):
            continue
        yield row


def parse_dabble(doc, now, sport, stats):
    """One /sportfixtures/details/{id} answer -> (offers, skipped counts). Pure: no network, no clock. Counts are per market."""
    offers, skipped = [], {}

    def skip(why, n=1):
        skipped[why] = skipped.get(why, 0) + n
    d = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(d, dict):
        skip("unreadable fixture")
        return offers, skipped
    props = _dabble_records(d, "playerProps")
    start = _iso_ts(d.get("advertisedStart"))
    if d.get("status") != "Open" or start is None or start <= now:
        skip("not open before the game", max(1, len({r.get("marketId") for r in props})))
        return offers, skipped
    markets = {m["id"]: m for m in _dabble_records(d, "markets")}
    prices = {(x["marketId"], x["selectionId"]): x.get("price") for x in _dabble_records(d, "prices")}
    groups = {}
    for r in props:
        groups.setdefault((r.get("marketId"), r.get("value")), []).append(r)
    smap = stats.get(sport) or {}
    cand, ids = {}, {}
    fid = str(d.get("id") or "")
    # the fixture's own teams and start: the board match checks the line belongs to the board's match, not a namesake's or a later one
    event_teams = sorted({norm(_dabble_team(sport, t.get("name") or "")) for t in d.get("teams") or [] if isinstance(t, dict) and norm(t.get("name") or "")})
    for (mid, value), rows in groups.items():
        try:
            m = markets.get(mid) or {}
            if m.get("status") != "open" or m.get("isDfsAllowed") is not True or m.get("isDisplayed") is False:
                skip("market not open for pick'em"); continue
            sides, bad = {}, False
            for r in rows:
                if r.get("isDisplayed") is False:
                    continue
                lt = r.get("lineType")
                bad = bad or lt in sides or lt not in ("over", "under")
                sides[lt] = r
            if bad or not sides:
                skip("sides unreadable"); continue
            if any(r.get("isOptimal") is False for r in sides.values()):
                skip("alternate line (not the main line)"); continue
            r0 = next(iter(sides.values()))
            key = dabble_stat_key(r0.get("stats"))
            if any(dabble_stat_key(r.get("stats")) != key or r.get("playerId") != r0.get("playerId") for r in sides.values()):
                skip("sides disagree"); continue
            mapped = smap.get(key)
            if not mapped:
                skip(f"unmapped stat: {sport} {key}"[:60]); continue
            name = r0.get("playerName")
            if not isinstance(name, str) or not norm(name):
                skip("no player name"); continue
            line = float(value)

            def side(lt):
                r = sides.get(lt)
                try:
                    x = float(prices.get((mid, r.get("selectionId")))) if r else None
                except (TypeError, ValueError):
                    x = None
                ok = x is not None and x > 1
                return {"offered": ok, "payout": None, "price": x if ok else None}
            over, under = side("over"), side("under")
            if not (over["offered"] or under["offered"]):
                skip("no price on either side"); continue
            team = _dabble_team(sport, r0.get("teamName") or "")
            o = {"provider": "dabble", "book": "dabble", "sport": sport, "raw_stat": key, "stat": mapped[0], "period": mapped[1],
                 "subject_id": str(r0.get("playerId") or ""), "player": name, "player_norm": norm(name), "team": team,
                 "team_norm": norm(team), "game_id": fid, "line": line, "over": over, "under": under, "source_at": None, "observed_at": now,
                 "event_teams": event_teams, "event_start": start}
            cand.setdefault((o["player_norm"], o["stat"], o["period"]), []).append(o)
            ids.setdefault(o["player_norm"], set()).add(o["subject_id"])
        except (TypeError, ValueError, KeyError, AttributeError):
            skip("unreadable line")
    for (pn, _, _), lst in cand.items():
        if len(ids.get(pn, ())) > 1:
            skip("two players share this name", len(lst)); continue
        if len({o["line"] for o in lst}) > 1:
            skip("two main lines for one market", len(lst)); continue
        offers.append(lst[0])
        if len(lst) > 1:
            skip("same line listed twice", len(lst) - 1)
    return offers, skipped


def _json(raw):
    if raw is None:
        raise FetchError("not modified, but no copy is held")
    return json.loads(raw)


class BoardError(FetchError):
    """An explicit error for the whole response, even if the HTTP request succeeded."""


def _board_json(raw):
    """Dabble and EPICK can only recover from a successful board response.

    Check the envelope before reading data, retaining an ETag or declaring
    an empty slate. Do not log provider text or invent an HTTP status.
    """
    doc = _json(raw)
    if not isinstance(doc, dict):
        return doc
    status = doc.get("status")
    if (doc.get("error") or doc.get("errors") or doc.get("success") is False or doc.get("ok") is False
            or (isinstance(status, str) and status.strip().lower() in ("error", "failed", "failure"))):
        raise BoardError("board reported an error")
    return doc


def poll_budget_s(feed):
    """Wall-clock seconds one poll may spend. All direct feeds share the one poller thread, so a slow or timing-out app must
    hand the thread back long before another app's lines go stale (Sleeper stale_after_s 900): at most a third of the
    shortest stale_after_s of any direct feed, and never more than this feed's poll_s."""
    other = [p["feed"]["stale_after_s"] for p in providers().values() if p.get("source") == "direct" and p.get("feed")]
    cap = min([feed["poll_s"], feed["stale_after_s"] / 3] + [s / 3 for s in other])
    return min(feed.get("poll_budget_s") or cap, cap)


def _dabble_list_due(st, feed, now):
    """The fixture lists are re-read every fixtures_refresh_s, and sooner (not before fixtures_min_refresh_s) when a cached start
    has passed: the fixture may have moved later, and a new fixture may have been posted."""
    at = st.get("fixtures_at")
    if at is None or now >= st.get("fixtures_next_at", at + feed["fixtures_refresh_s"]):
        return True
    passed = any(start <= now for _, start in (st.get("fixtures") or {}).values())
    return passed and now - at >= feed["fixtures_min_refresh_s"]


def _dabble_read_lists(st, p, feed, now, fetch, kw, over_budget):
    """Competitions, then one fixture list per sport. Fails the poll only when the competitions read fails or names none of the
    configured competitions (a changed or stripped answer is never a green 'ok' with 0 lines). One sport's list failing keeps
    that sport's previous fixture ids and is counted; the others are read as usual."""
    base = feed["base_url"]
    st["read_phase"] = "competitions"
    st["requests"] += 1
    _, raw, _ = fetch(base + feed["competitions_path"], **kw)
    doc = _board_json(raw)
    comps = parse_dabble_competitions(doc, feed["competitions"])
    if pickem_extra.enabled():
        discovered = pickem_extra.discover(doc)
        if discovered != st.get("extra_competitions"):
            st["extra_rows"] = {}
        st["extra_competitions"] = discovered
    del raw, doc
    if not comps:
        raise FetchError("no configured competition found")
    old, found, sk = st.get("fixtures") or {}, {}, {}
    for sport in p["sports"]:
        if sport not in comps:
            continue
        try:
            if over_budget():
                raise FetchError("time budget")
            st["requests"] += 1
            st["read_phase"] = "fixture list " + sport
            _, raw, _ = fetch(base + feed["fixtures_path"].format(id=comps[sport]), **kw)
            rows = parse_dabble_fixtures(_board_json(raw), now, feed["horizon_h"] * 3600)
            del raw
        except FetchError as e:
            if isinstance(e, BoardError) or e.status in DABBLE_STOP or e.retry_after:
                raise
            sk[f"fixture list failed: {sport}"] = 1
            found.update({f: v for f, v in old.items() if v[0] == sport})
            continue
        except ValueError:
            sk[f"fixture list failed: {sport}"] = 1
            found.update({f: v for f, v in old.items() if v[0] == sport})
            continue
        for fid, start in rows:
            found[fid] = (sport, start)
    nxt = now + (feed["fixtures_min_refresh_s"] if sk else feed["fixtures_refresh_s"])     # a failed list is retried sooner
    st.update(fixtures=found, fixtures_at=now, fixtures_next_at=nxt, competitions=sorted(comps), list_skipped=sk)


# ------------------------------------------------------------------------------------- Dabble request budget (polite)
# feeds-noblock-1221 (owner 2026-12-21: "These are open feeds, we should never get blocks"). Dabble refused this server (403,
# 03:33Z Dec 21) after a config that allowed up to 60 detail reads per 180 s poll (~1,200 requests/h), 4 multi-MB lists without
# validators, a retry per failed read and a full cold re-read after every deploy. Polite mode (default; SCOUT_DABBLE_POLITE=0 =
# the old reads exactly): see book_providers.json dabble.feed.polite.

def _dabble_polite():
    return os.environ.get("SCOUT_DABBLE_POLITE", "1") != "0"


def _dabble_pol(feed):
    pol = dict(feed.get("polite") or {})
    pol.setdefault("ladder", [[48, feed["poll_s"]]])
    pol.setdefault("requests_per_hour", 240)
    pol.setdefault("requests_per_poll", 12)
    for key, env in (("requests_per_hour", "SCOUT_DABBLE_REQ_PER_H"), ("requests_per_poll", "SCOUT_DABBLE_REQ_PER_POLL")):
        try:
            pol[key] = max(1, int(os.environ[env]))
        except (KeyError, ValueError):
            pass
    return pol


def _dabble_budget(st, data_dir, pol, now):
    b = st.get("_budget")
    if b is None or (b.per_hour, b.per_poll) != (pol["requests_per_hour"], pol["requests_per_poll"]):
        sent = b.sent if b is not None else (feed_budget.load(data_dir, "dabble", now) if data_dir else ())
        b = st["_budget"] = feed_budget.Budget(pol["requests_per_hour"], pol["requests_per_poll"], sent)
    return b


def dabble_interval(pol, feed, start, now):
    """Seconds between two detail reads of a fixture starting at `start`: the ladder rung for its distance from start, never
    longer than stale_after_s - poll_s (a fixture is always re-read before its last read is hidden as stale)."""
    hours = (start - now) / 3600.0
    step = next((s for h, s in pol["ladder"] if hours <= h), pol["ladder"][-1][1])
    return max(feed["poll_s"], min(step, feed["stale_after_s"] - feed["poll_s"]))


def _dabble_comps(st, p, feed, now, fetch, kw):
    """The competitions read (the probe request too): conditional on the last ETag when its parsed result is held."""
    st["read_phase"] = "competitions"
    st["requests"] += 1
    held = st.get("comps") and (not pickem_extra.enabled() or "extra_competitions" in st)
    status, raw, etag = fetch(feed["base_url"] + feed["competitions_path"], etag=st.get("comps_etag") if held else None, **kw)
    if status == 304 and held and st.get("comps_etag"):
        st["not_modified"] += 1
        comps = st["comps"]
    else:
        doc = _board_json(raw)
        comps = parse_dabble_competitions(doc, feed["competitions"])
        if pickem_extra.enabled():
            discovered = pickem_extra.discover(doc)
            if discovered != st.get("extra_competitions"):
                st["extra_rows"] = {}
            st["extra_competitions"] = discovered
        del raw, doc
        st["comps_etag"] = etag
    if not comps:
        st.pop("comps", None)
        raise FetchError("no configured competition found")
    st.update(comps=comps, comps_at=now)
    return comps


def _dabble_known_list(doc):
    """Only a readable list can prove an empty slate during recovery."""
    rows = doc.get("data") if isinstance(doc, dict) else None
    return isinstance(rows, list) and all(
        isinstance(row, dict) and isinstance(row.get("status"), str) and row["status"].strip()
        and (row["status"] != "Open" or (row.get("id") and _iso_ts(row.get("advertisedStart")) is not None))
        for row in rows)


def _dabble_known_detail(doc, fid, competition):
    """A nonempty table of broken rows is not a verified empty table."""
    event = doc.get("data") if isinstance(doc, dict) else None
    if (not isinstance(event, dict) or str(event.get("id") or "") != fid
            or event.get("competitionId") != competition
            or not isinstance(event.get("status"), str) or not event["status"].strip()
            or _iso_ts(event.get("advertisedStart")) is None):
        return False
    return event["status"] != "Open" or all(
        event.get(key) == [] or any(_dabble_records(event, key))
        for key in ("markets", "playerProps", "prices"))


def _dabble_read_lists_polite(st, p, feed, now, fetch, kw, over_budget, budget):
    """_dabble_read_lists with the request budget and conditional GETs. Each sport's whole open list (ids and starts only) is held
    with its ETag, so a 304 re-applies the horizon without a body. A list the budget had no room for is read next poll (only the
    lists still owed; competitions read within fixtures_min_refresh_s, e.g. by the probe, are reused)."""
    comps = st.get("comps")
    if not comps or st.get("comps_at") is None or now - st["comps_at"] >= feed["fixtures_min_refresh_s"]:
        if not budget.take(now):
            st["fixtures_next_at"] = now                       # owed: read first next poll
            return
        comps = _dabble_comps(st, p, feed, now, fetch, kw)
        st["lists_read_at"] = now                              # a real answer (200 / 304), the newest-read stamp may use it
    held = st.setdefault("fixture_lists", {})                  # sport -> (etag, [(fid, start)] all open, competition id)
    owed = st.pop("lists_owed", None)
    old, found, sk, still = st.get("fixtures") or {}, {}, {}, []
    horizon = now + feed["horizon_h"] * 3600
    recovery = st.get("recovery_lists")
    reserve = False

    def keep_old(sport):
        found.update({f: v for f, v in old.items() if v[0] == sport})
    for sport in p["sports"]:
        if sport not in comps:
            continue
        prev = held.get(sport)
        prev = prev if prev and prev[2] == comps[sport] else None
        if owed is not None and sport not in owed:
            keep_old(sport)                                    # read earlier in this round
            continue
        if over_budget() or (reserve and budget.left(now) == 1) or not budget.take(now):
            still.append(sport)
            keep_old(sport)
            continue
        try:
            st["requests"] += 1
            st["read_phase"] = "fixture list " + sport
            status, raw, etag = fetch(feed["base_url"] + feed["fixtures_path"].format(id=comps[sport]),
                                      etag=prev[0] if prev and prev[0] else None, **kw)
            if status == 304 and prev and prev[0]:
                st["not_modified"] += 1
                rows, moved_ok = prev[1], True
            else:
                doc = _board_json(raw)
                known = _dabble_known_list(doc)
                if recovery is not None and not known:
                    raise ValueError("unverified fixture list")
                rows, moved_ok = parse_dabble_fixtures(doc, now, 10 ** 9), False
                # An earlier partial answer must not prove an empty slate on a later 304.
                held[sport] = (etag if known else None, rows, comps[sport])
                del doc
            del raw
            st["lists_read_at"] = now
            if recovery is not None:
                recovery[sport] = comps[sport]
        except FetchError as e:
            if isinstance(e, BoardError) or e.status in DABBLE_STOP or e.retry_after:
                raise
            sk[f"fixture list failed: {sport}"] = 1
            keep_old(sport)
            continue
        except ValueError:
            sk[f"fixture list failed: {sport}"] = 1
            keep_old(sport)
            continue
        for fid, start in rows:
            if now < start <= horizon:
                o = old.get(fid)                               # unchanged list: a start the fixture's own read moved stays
                found[fid] = o if moved_ok and o and o[0] == sport and o[1] > now else (sport, start)
                # Reserve one of the first three requests for a real fixture.
                # Only after finding an open event. Remaining lists stay owed.
                reserve = recovery is not None and st.get("ramp_step") == 0
    if still:
        st["lists_owed"] = still
        sk["fixture list waits (request budget)"] = len(still)
    elif recovery is not None and any(recovery.get(s) != cid for s, cid in comps.items()):
        # A failed list from an earlier part of this round remains unproven.
        sk["unconfirmed fixture list"] = 1
    nxt = now if still else now + (feed["fixtures_min_refresh_s"] if sk else feed["fixtures_refresh_s"])
    st.update(fixtures=found, fixtures_at=now, fixtures_next_at=nxt, competitions=sorted(comps), list_skipped=sk)


def _dabble_probe(st, p, feed, now, fetch, kw, budget, hold):
    """After a failure or a restored hold: ONE request (competitions). A 200 opens the detail reads from the next poll on (ramped);
    anything else is a new hold. The published offers, their times and `at` are untouched: a probe reads no price."""
    if not budget.take(now):
        st["next_at"] = now + feed["poll_s"]
        return st
    try:
        _dabble_comps(st, p, feed, now, fetch, kw)
    except FetchError as e:
        hold(e)
        return st
    except ValueError:
        hold(FetchError("unreadable answer"))
        return st
    st.update(probe=False, probe_ok_at=now, ramp_step=0, backoff_until=0.0, last_error=None, last_status=None,
              read_phase=None, next_at=now + feed["poll_s"])
    if os.getenv("SCOUT_DABBLE_RECOVERY_1228", "1") == "1":
        # Discovery says which lists to read. It proves neither a price
        # nor an empty slate. Never inherit a partially completed list round.
        st["recovery_lists"] = {}
        st.pop("lists_owed", None)
    return st


def _dabble_deadlines(offers, feed):
    # Index once per publication. A cached response must expire even when another
    # fixture was read more recently or the provider goes into a long backoff.
    ends = {}
    for o in offers:
        ends.setdefault(o["sport"], set()).add(dabble_resume.expiry(o, feed["stale_after_s"]))
    return {s: tuple(sorted(times)) for s, times in ends.items()}


def _dabble_key(sports):
    """Dabble's publication stamp for these sports. () when Dabble is off, lists none of these sports, or has no current
    offer for any of them (prices-fix-1221: a Dabble poll no longer touches answers Dabble contributes nothing to)."""
    if not enabled("dabble"):
        return ()
    listed = set(providers()["dabble"].get("sports") or ())
    sports = tuple(s for s in sports if s in listed)
    if not sports:
        return ()
    st = state("dabble")
    at, now = st["at"], time.time()
    if at is None:
        return ("dabble", None)
    ends = st.get("deadlines") or {}
    if not any(ends.get(s) for s in sports):
        return ()
    return ("dabble", at, st.get("withdrawn_at"), tuple(bisect_right(ends.get(s, ()), now) for s in sports))


# prices-fix-1221: the last 200 answer of each stale-served Dabble route (base key -> (stamp, status, body, built_at)) and the
# base keys whose next-stamp build is running in the background. Every Dabble poll (180 s) and offer deadline is a new stamp;
# as a new srv.shared key it had no stale copy, so all members waited on one cold 8-12 s build (market edge: 503s).
_DABBLE_LAST = {}
_DABBLE_BG = {}                     # base key -> start time of its running background build
_DABBLE_BG_LOCK = threading.Lock()
DABBLE_RETRY_S = 5.0                # a failed background build is not restarted sooner than this


def _dabble_refresh(srv, key, compute, stamp, options):
    try:
        if key[:2] == ("ws_market_edge", "nba"):
            # This poll already has a usable answer. Leave the last slot for
            # members and let them retry a skipped refresh as soon as it expires.
            import background_turn
            with background_turn.discovery():
                srv.shared(key + stamp, compute, **options)
        else:
            srv.shared(key + stamp, compute, **options)
    except Exception:               # noqa: BLE001 - a failed refresh keeps the last answer until its window ends
        pass
    finally:
        with _DABBLE_BG_LOCK:
            started = _DABBLE_BG.get(key)
            if started is not None:
                _DABBLE_BG[key] = -started          # finished: negative start = no refresh running, retry guard kept


def _dabble_hard(stamp):
    """The part of a stamp that removes a quote (withdrawal, an offer deadline passed): never served stale. A poll alone
    (new 'at') only refreshes prices."""
    return stamp[:1] + stamp[2:] if len(stamp) > 2 else stamp


def shared_with_dabble(srv, key, compute, sports, **options):
    """Use the normal shared builds, keyed by Dabble's publication stamp so a Dabble change or deadline always rebuilds.
    Routes with a stale window (stale=): when only a Dabble poll changed the stamp (same withdrawals, no offer deadline
    passed), members get the previous answer at once while ONE background build makes the new one - within srv.shared's own
    stale bound (ttl + stale after it was built), after which callers wait as before. So a poll refreshes Dabble prices
    behind the answer, as every other book's prices are refreshed. A passed offer deadline or a withdrawal still waits for a
    new build: a Dabble quote is never carried across it. Routes without stale= (card line, Dabble tab) are unchanged; a slow
    build crossing a boundary is retried once."""
    stamp = _dabble_key(sports)
    stale = options.get("stale")

    def built():
        out = compute()
        if stale and out and out[0] == 200:
            prev = _DABBLE_LAST.get(key)
            if not (prev and len(prev[0]) > 2 and len(stamp) > 2 and prev[0][1] > stamp[1]):   # a late older build never
                _DABBLE_LAST[key] = (stamp, out[0], out[1], time.time())                     # replaces a newer answer
        return out

    if stale:
        last = _DABBLE_LAST.get(key)
        now = time.time()
        ttl = options.get("ttl", getattr(srv, "RESULT_TTL", 0))
        if (last is not None and last[0] != stamp and _dabble_hard(last[0]) == _dabble_hard(stamp)
                and now < last[3] + ttl + stale):
            with _DABBLE_BG_LOCK:
                started = _DABBLE_BG.get(key)
                go = started is None or (started < 0 and now + started >= DABBLE_RETRY_S)
                if go:
                    _DABBLE_BG[key] = now
            if go:
                try:
                    threading.Thread(target=_dabble_refresh, args=(srv, key, built, stamp, options),
                                     name="dabble-refresh", daemon=True).start()
                except BaseException:                   # no thread: give the slot back; the last answer stands
                    with _DABBLE_BG_LOCK:
                        _DABBLE_BG[key] = -now
            return last[1], last[2]
    def _fallback_dabble(cur_stamp):
        if not stale or not getattr(srv, "tab_last_good_on", lambda: False)():
            return None
        last = _DABBLE_LAST.get(key)
        now = time.time()
        if last is None or last[1] != 200 or _dabble_hard(last[0]) != _dabble_hard(cur_stamp):
            return None
        # Only fall back while the cached entry still sits in srv._RESULTS (respects test clears/pops)
        # and is strictly inside its own hard_until / Dabble deadline.
        import smoke_ns
        body = last[2]
        full_key = smoke_ns.shared_key(key + last[0])
        rg = getattr(srv, "_RG", None)
        res = getattr(srv, "_RESULTS", None)
        if rg is not None and res is not None:
            with rg:
                entry = res.get(full_key)
            body = getattr(srv, "_fallback_body", lambda *_: None)(entry, now)      # without the rows past their own end
            if body is None:
                return None
        else:
            ttl_val = options.get("ttl", getattr(srv, "RESULT_TTL", 0))
            if now >= last[3] + ttl_val + stale:
                return None
        with _DABBLE_BG_LOCK:
            started = _DABBLE_BG.get(key)
            go = started is None or (started < 0 and now + started >= DABBLE_RETRY_S)
            if go:
                _DABBLE_BG[key] = now
        if go:
            try:
                threading.Thread(target=_dabble_refresh, args=(srv, key, built, cur_stamp, options),
                                 name="dabble-refresh", daemon=True).start()
            except BaseException:
                with _DABBLE_BG_LOCK:
                    _DABBLE_BG[key] = -now
        return last[1], body

    for _ in range(2):
        try:
            result = srv.shared(key + stamp, built, **options)
        except Exception:
            fb = _fallback_dabble(stamp)
            if fb is not None:
                return fb
            raise
        if result and result[0] == 503:
            fb = _fallback_dabble(stamp)
            if fb is not None:
                return fb
        current = _dabble_key(sports)
        if stamp == current or (stale and _dabble_hard(stamp) == _dabble_hard(current)):
            return result
        stamp = current
    fb = _fallback_dabble(stamp)
    if fb is not None:
        return fb
    return 503, b'{"error":"refresh_required"}'


def _resume_dabble(data_dir, now):
    if not enabled("dabble"):
        return None
    st = state("dabble")
    if not st.get("resume_checked"):
        st["resume_checked"] = True
        if st["attempt_at"] is None:
            try:
                p = providers()["dabble"]
                got = dabble_resume.load(data_dir, p, now, norm)
                if got:
                    # Reuse only when normal discovery independently returns this
                    # exact fixture and start. No disk value can direct a fetch.
                    cache = {}
                    for o in got["offers"]:
                        c = cache.setdefault(o["game_id"], dict(at=o["observed_at"], offers=[], skipped={}, etag=None))
                        c["offers"].append(o)
                    got["by_fixture"] = cache
                    st.update(got, deadlines=_dabble_deadlines(got["offers"], p["feed"]), resumed_at=now)
                    if got["failures"]:
                        st.update(probe=True, ramp_step=None)   # feeds-noblock-1221: a restored hold ends with one probe
            except Exception as exc:   # corrupt or unavailable cache: keep the ordinary scheduled probe
                st["resume_error"] = type(exc).__name__
            # feeds-noblock-1221: the hard-coded 2026-12-21 03:33-09:34Z refusal window (a one-off migration guard that faked a
            # 403 on any restart inside it) is gone: the checkpoint carries a real hold, the probe ends it with one request.
    return st


def _dabble_withdrawn(st, feed, now):
    # A later request in a partially successful poll can be refused. Never
    # resurrect an old price after its fixture closed, moved or changed.
    if "fixtures" not in st or not st["offers"]:
        return
    def signature(o):
        return tuple(o[k] for k in ("sport", "game_id", "subject_id", "team", "raw_stat", "line")) + (
            o["over"]["price"], o["under"]["price"])

    valid = {signature(o) for c in st["by_fixture"].values() for o in c["offers"]}
    rows = [o for o in st["offers"] if st["fixtures"].get(o["game_id"]) == (o["sport"], o["event_start"])
            and signature(o) in valid]
    if len(rows) != len(st["offers"]):
        st.update(offers=rows, deadlines=_dabble_deadlines(rows, feed), withdrawn_at=now)


def poll_dabble(data_dir, now=None, fetch=http_get, sleep=time.sleep, clock=time.time):
    """One scheduled Dabble poll. Returns the provider state. Never raises. Holds only the parsed offers per fixture (no bodies)."""
    pid = "dabble"
    p = providers()[pid]
    feed, st = p["feed"], state(pid)
    scheduled = now is None
    now = clock() if now is None else now
    if not due(st, feed, now):
        return st
    st["attempt_at"] = now
    base, kw = feed["base_url"], {"timeout": feed["timeout_s"], "tries": feed["tries"]}
    cache = st.setdefault("by_fixture", {})          # fixture id -> {"etag", "offers", "skipped", "at"}
    t0, budget = clock(), poll_budget_s(feed)
    over_budget = lambda: clock() - t0 > budget      # noqa: E731 - wall clock of this poll, never the injected `now`

    def hold(error):
        # Real reads can span multiple fixtures. Count the entire Retry-After
        # from the response, without changing the time of a published quote.
        on_failure(st, feed, max(now, clock()) if scheduled else now, error)

    # feeds-noblock-1221: polite mode (SCOUT_DABBLE_POLITE=0 = the old reads exactly)
    polite = _dabble_polite()
    pol = _dabble_pol(feed) if polite else None
    reqs = _dabble_budget(st, data_dir, pol, now) if polite else None
    if polite:
        kw["tries"] = int(pol.get("tries", 1))
        ramp, step = pol.get("ramp") or [], st.get("ramp_step")
        reqs.start_poll(ramp[step] if step is not None and step < len(ramp) else None)
        if st.get("probe"):
            return _dabble_probe(st, p, feed, now, fetch, kw, reqs, hold)
    attempted = 0
    recovery = st.get("recovery_lists") if polite else None

    try:
        if _dabble_list_due(st, feed, now):
            if polite:
                _dabble_read_lists_polite(st, p, feed, now, fetch, kw, over_budget, reqs)
            else:
                _dabble_read_lists(st, p, feed, now, fetch, kw, over_budget)
        live = sorted((start, fid, sport) for fid, (sport, start) in (st.get("fixtures") or {}).items() if start > now)
        offers, skipped, ok, failed, in_a_row = [], dict(st.get("list_skipped") or {}), 0, 0, 0
        per, kept = {}, []
        for x in live:                                             # the cap is per sport: a heavy NBA / NFL day never drops CS2 / LoL
            per[x[2]] = per.get(x[2], 0) + 1
            if per[x[2]] <= feed["max_fixtures_per_sport"]:
                kept.append(x)
            else:
                skipped[f"over the fixture cap: {x[2]}"] = skipped.get(f"over the fixture cap: {x[2]}", 0) + 1
        live = kept
        # least recently read first, so a poll cut short by its time budget reads the others next time
        order = sorted(live, key=lambda x: ((cache.get(x[1]) or {}).get("at") or 0, x[0]))
        tried = st.setdefault("detail_tried", {}) if polite else {}   # review: fid -> last FAILED read (non-refusal)
        for fid in [f for f in tried if f not in {x[1] for x in live}]:
            del tried[fid]

        def last_try(fid):
            return max((cache.get(fid) or {}).get("at") or 0, tried.get(fid) or 0)
        if polite:                                                 # most overdue first (never read = due now), then nearest
            order = sorted(live, key=lambda x: (last_try(x[1]) + dabble_interval(pol, feed, x[0], now), x[0]))
        if recovery is not None:
            # A pre-hold list may refer to a withdrawn competition. Never
            # spend the reserved detail on that list or one we still owe.
            held = st.get("fixture_lists") or {}
            order = [x for x in order if x[2] in held and x[2] not in st.get("lists_owed", ())
                     and held[x[2]][2] == st["comps"].get(x[2])]
        stopped = waits = 0
        for i, (start, fid, sport) in enumerate(order):
            c = cache.get(fid)
            if c and any((o["sport"], o["event_start"], o["game_id"]) != (sport, start, fid) for o in c["offers"]):
                cache.pop(fid, None)
                c = None
            if polite and last_try(fid) and now - last_try(fid) < dabble_interval(pol, feed, start, now):
                pass                                               # not due by the ladder: its last read stands (until stale);
                #                                                    a failed read waits its rung too (never re-asked every poll)
            elif attempted and (stopped or over_budget()):
                stopped += 1                                       # not read this poll: its last read stays until stale
            elif polite and (waits or not reqs.take(now)):
                waits += 1                                         # no request budget left: read first next poll
            else:
                if attempted:
                    sleep(feed["detail_gap_s"])
                attempted += 1
                try:
                    st["requests"] += 1
                    st["read_phase"] = "fixture details " + sport
                    status, raw, etag = fetch(base + feed["details_path"].format(id=fid), etag=(c or {}).get("etag"), **kw)
                    if status == 304 and c and c.get("etag"):
                        st["not_modified"] += 1
                        # A later fixture may fail. Do not mutate the published generation.
                        c = cache[fid] = dict(c, at=now, offers=[dict(o, observed_at=now) for o in c["offers"]])
                    else:
                        doc = _board_json(raw)
                        del raw
                        if polite and not _dabble_known_detail(doc, fid, st["comps"].get(sport)):
                            if recovery is not None:
                                raise ValueError("unverified fixture detail")
                            etag = None
                        o, sk = parse_dabble(doc, now, sport, p["stats"])
                        moved = _iso_ts((doc.get("data") or {}).get("advertisedStart")) if isinstance(doc, dict) else None
                        if moved is not None and moved != start:   # the fixture's own start wins over the cached list
                            st["fixtures"][fid] = (sport, moved)
                        c = cache[fid] = {"etag": etag, "offers": o, "skipped": sk, "at": now}
                    ok += 1
                    in_a_row = 0
                    tried.pop(fid, None)
                except FetchError as e:
                    if isinstance(e, BoardError) or e.status in DABBLE_STOP or e.retry_after:
                        raise
                    failed += 1
                    in_a_row += 1
                    if polite:
                        tried[fid] = now
                    if in_a_row >= feed["max_failures_in_a_row"]:
                        raise FetchError(f"{in_a_row} fixture reads failed in a row ({str(e)[:30]})")
                except ValueError:
                    failed += 1
                    if polite:
                        tried[fid] = now
            if c and now - c["at"] <= feed["stale_after_s"]:      # a fixture not read this time keeps its last read until stale
                offers.extend(c["offers"])
                for k, v in c["skipped"].items():
                    skipped[k] = skipped.get(k, 0) + v
        for fid in [f for f in cache if f not in {x[1] for x in live}]:
            del cache[fid]                                         # started, gone or over the cap: forget it
        if failed:
            skipped["fixture read failed"] = failed
        if stopped:
            skipped["not read this poll (time budget)"] = stopped
        if waits:
            skipped["not read this poll (request budget)"] = waits
        # polite: a poll often reads one or two due fixtures, so ONE failed read (a withdrawn fixture still listed, a timeout)
        # is not a provider failure (it waits its rung, above); two or more reads all failing is
        if (attempted >= 2 if polite else live) and not ok:
            raise FetchError("every fixture read failed")
        if polite and attempted and not ok:                       # one lone failed read: no success, no failure yet; a
            st["lone_fails"] = st.get("lone_fails", 0) + 1        # second poll in a row with only failed reads is one
            if st["lone_fails"] >= 2:
                raise FetchError("fixture reads failed on 2 polls in a row")
        elif polite and ok:
            st["lone_fails"] = 0
    except FetchError as e:
        _dabble_withdrawn(st, feed, now)
        hold(e)
        return st
    except ValueError:
        _dabble_withdrawn(st, feed, now)
        hold(FetchError("unreadable answer"))
        return st
    if len(offers) > feed["max_offers"]:
        skipped["over the row cap"] = len(offers) - feed["max_offers"]
        offers = offers[:feed["max_offers"]]
    # review: only a real answer counts (a fixture read or a list / competitions answer); a poll whose lists were all
    # budget-skipped (fixtures_at still advances) is not a read
    newest = max([c["at"] for c in cache.values() if c.get("at") is not None]
                 + ([st["lists_read_at"]] if st.get("lists_read_at") is not None else []), default=None) if polite else now
    if polite and newest is None:
        # feeds-noblock-1221: nothing read yet and no request budget this poll (e.g. a restart inside a spent hour): no
        # publication, no "ok" for reads that never happened; the next poll tries again.
        st.update(skipped=skipped, read_phase=None, next_at=now + feed["poll_s"])
        return st
    if recovery is not None:
        # A list-only poll can finish recovery only if every active list was
        # confirmed and empty. A partial list cannot reset failure history or
        # refresh the last-good stamp. Preserve any earlier per-price expiry.
        complete = (not st.get("list_skipped") and all(recovery.get(s) == cid for s, cid in st["comps"].items()))
        checked = complete and all((cache.get(fid) or {}).get("at", 0) > st["probe_ok_at"] for _, fid, _ in live)
        priced = ok and any(o["observed_at"] == now and now < dabble_resume.expiry(o, feed["stale_after_s"])
                            for o in offers)
        if not (checked or priced):
            _dabble_withdrawn(st, feed, now)
            st.update(skipped=skipped, read_phase=None, next_at=now + feed["poll_s"])
            if reqs.poll_used and step is not None:
                st["ramp_step"] = None if step + 1 >= len(ramp) else step + 1
            return st
        st.pop("recovery_lists", None)
    prev_at = st.get("at")
    st.update(offers=offers, skipped=skipped, parsed_at=now, fixtures_read=len(live),
              deadlines=_dabble_deadlines(offers, feed), resumed_at=None, read_phase=None, last_status=None)
    if polite and attempted and not ok:
        # review: a poll whose only read failed is not a success (failures / backoff untouched, `at` unchanged); the held
        # reads stay until each one's own expiry, and the next poll is at the ordinary interval
        st["next_at"] = now + feed["poll_s"]
        return st
    on_success(st, feed, now)
    if polite:
        # the newest real read, never a poll that read nothing; never backwards (a newest-read fixture that started and left the
        # cache must not lower the stamp: shared_with_dabble keeps a newer stamp's answer over an older one)
        st["at"] = max(min(now, newest), prev_at or 0) or None
    if polite:
        st["ramp_step"] = None if step is None or step + 1 >= len(ramp) else step + 1
    if pickem_extra.enabled():
        free = len(p["sports"]) * feed["max_fixtures_per_sport"] - len(live)
        if failed or stopped or st.get("list_skipped"):
            free = 0
        extra_fetch = fetch
        if polite:                                         # the extra reads come out of the same request budget
            free = 0 if waits else min(free, reqs.left(now))

            def extra_fetch(url, **k):
                if not reqs.take(now):                     # never a request past the budget (pickem_extra: invalid answer)
                    raise ValueError("request budget")
                return fetch(url, **k)
        try:
            pickem_extra.refresh(st, p, now, extra_fetch, sleep, clock, t0 + budget, free)
        except FetchError as e:
            # Core lines were confirmed. A supplemental refusal still stops
            # the entire provider and is persisted by the ordinary poller.
            hold(e)
        except Exception as e:
            st.update(extra_status=type(e).__name__, extra_rows={})
    else:
        for key in ("extra_competitions", "extra_cache", "extra_lists", "extra_rows", "extra_status", "extra_attempts"):
            st.pop(key, None)
    return st


def _prob(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if 0.0 < x < 1.0 else None


# ----------------------------------------------------------------------------------------------------------- Splash
# dfs-2 (owner 2026-12-09 "I need more DFS boards"): api.splashsports.com props-service, read without credentials (plain GET,
# honest UA, 200 behind CloudFront on 2026-12-09). One GET per page of 40 player cards per league (the server caps limit at 40);
# each card is a prop plus its related_props (same shape). Both sides carry the platform's own implied probability
# (pick_config.options[].probability), which feeds Splash's peer-to-peer entry multiplier: it is shown as that chance, never as
# odds or a pick multiplier (price_comparable false), and it decides the 65% hold (dfs_platforms).

def parse_splash(doc, now, stats, leagues, seen=None, team_by=None):
    """One /v1/props page -> (offers, skipped counts). Pure: no network, no clock. seen = prop ids already read this poll.
    team_by = {sport: "alias" | "full_name"} (feed config): which exact team code matches that board's codes."""
    offers, skipped = [], {}
    seen = set() if seen is None else seen

    def skip(why, n=1):
        skipped[why] = skipped.get(why, 0) + n
    if not isinstance(doc, dict) or not isinstance(doc.get("data"), list):
        skip("unreadable page")
        return offers, skipped
    inc = doc.get("included") if isinstance(doc.get("included"), dict) else {}
    try:                                     # a games / teams table that is not a list of objects with plain ids = unreadable page
        games = {g.get("id"): g for g in inc.get("games") or [] if isinstance(g, dict)}
        teams = {t.get("id"): t for t in inc.get("teams") or [] if isinstance(t, dict)}
    except (TypeError, AttributeError):
        skip("unreadable page")
        return [], skipped

    def team_code(sport, tid, alias=None):
        """The board's code for a Splash team, exact, never fuzzy. "alias" = Splash's own code (NBA on 2026-12-09: WAS, NOP,
        NYK - the board's codes); "full_name" = market + name through Dabble's full-name table (NFL: Splash says LA / JAC where
        the board says LAR / JAX). A name not in the table stays as it is and the line is counted "team does not match"."""
        t = teams.get(tid) or {}
        if (team_by or {}).get(sport) == "full_name":
            full = " ".join(x for x in (t.get("market"), t.get("name")) if isinstance(x, str) and x)
            if full:
                return (DABBLE_TEAM_CODES.get(sport) or {}).get(full, full)
        a = t.get("alias") or alias
        return a if isinstance(a, str) else ""
    for card in doc["data"]:
        if not isinstance(card, dict):
            continue
        if card.get("has_more_related"):
            skip("related props cut short by the feed")
        rel = card.get("related_props") or []
        if not isinstance(rel, list):
            skip("unreadable line")
            rel = []
        for r in [card] + [x for x in rel if isinstance(x, dict)]:
            try:
                pid_ = r.get("id")
                if not pid_ or pid_ in seen:
                    continue
                seen.add(pid_)
                sport = leagues.get(r.get("league"))
                if sport is None:
                    skip("league not on the board"); continue
                g = games.get(r.get("game_id")) or {}
                start = r.get("game_start")
                start = float(start) / 1000.0 if isinstance(start, (int, float)) and not isinstance(start, bool) else None
                if r.get("status") != "active" or g.get("status") != "SCHEDULED" or start is None or start <= now:
                    skip("not open before the game"); continue
                mapped = (stats.get(sport) or {}).get(r.get("type"))
                if not mapped:
                    skip(f"unmapped stat: {sport} {r.get('type')}"[:60]); continue
                name = r.get("entity_name")
                if not isinstance(name, str) or not norm(name):
                    skip("no player name"); continue
                opts = {}
                for o in (r.get("pick_config") or {}).get("options") or []:
                    d = o.get("direction") if isinstance(o, dict) else None
                    if d in opts or d not in ("over", "under"):
                        opts = None
                        break
                    opts[d] = _prob(o.get("probability"))
                if not opts:
                    skip("sides unreadable"); continue

                def side(d):
                    p = opts.get(d)
                    return {"offered": p is not None, "payout": None, "price": round(p, 4) if p is not None else None}
                over, under = side("over"), side("under")
                if not (over["offered"] or under["offered"]):
                    skip("no chance on either side"); continue
                line = float(r["line"])
                team = team_code(sport, r.get("team_id"))
                home, away = g.get("home") or {}, g.get("away") or {}
                event_teams = sorted({norm(team_code(sport, x.get("id"), x.get("alias"))) for x in (home, away) if isinstance(x, dict)} - {""})
                offers.append({"provider": "splash", "book": "splash", "sport": sport, "raw_stat": r.get("type"), "stat": mapped[0],
                               "period": mapped[1], "subject_id": str(r.get("entity_id") or ""), "player": name, "player_norm": norm(name),
                               "team": team, "team_norm": norm(team), "game_id": str(r.get("game_id") or ""), "line": line,
                               "over": over, "under": under, "source_at": None, "observed_at": now,
                               "event_teams": event_teams, "event_start": start})
            except (TypeError, ValueError, KeyError, AttributeError):
                skip("unreadable line")
    return offers, skipped


def poll_splash(data_dir, now=None, fetch=http_get, sleep=time.sleep, clock=time.time):
    """One scheduled Splash poll: each configured league, page by page (max_pages_per_league), inside poll_budget_s.
    Returns the provider state. Never raises: a refusal, an unreadable page or any other bad answer is on_failure (backoff; the
    last good lines stay until stale). Holds only the parsed offers (no bodies)."""
    pid = "splash"
    p = providers()[pid]
    feed, st = p["feed"], state(pid)
    scheduled = now is None
    now = clock() if now is None else now
    if not due(st, feed, now):
        return st
    st["attempt_at"] = now
    before, deadline = st["requests"], clock() + poll_budget_s(feed)
    kw = {"timeout": feed["timeout_s"], "tries": feed["tries"]}
    offers, skipped, seen, first = [], {}, set(), True
    try:
        for league, sport in feed["leagues"].items():
            offset = 0
            for page in range(feed["max_pages_per_league"]):
                if not first:
                    if clock() > deadline:
                        raise FetchError("time budget")
                    sleep(feed["page_gap_s"])
                first = False
                st["requests"] += 1
                _, raw, _ = fetch(feed["props_url"].format(league=league, limit=feed["page_size"], offset=offset), **kw)
                doc = _json(raw)
                del raw
                o, sk = parse_splash(doc, now, p["stats"], {league: sport}, seen, feed.get("team_by"))
                if sk.get("unreadable page"):
                    raise FetchError("unreadable answer")   # never a success with no lines: the last good lines stay until stale
                offers.extend(o)
                for k, v in sk.items():
                    skipped[k] = skipped.get(k, 0) + v
                n, total = len(doc.get("data") or []), doc.get("total")
                del doc
                offset += n
                if not n or not isinstance(total, int) or offset >= total:
                    break
            else:
                skipped[f"over the page cap: {sport}"] = 1
    except FetchError as e:
        on_failure(st, feed, now, e)
        return st
    except ValueError:
        on_failure(st, feed, now, FetchError("unreadable answer"))
        return st
    except Exception as e:                    # noqa: BLE001 - any other bad answer is a failure with backoff, never a raise
        on_failure(st, feed, now, FetchError(f"unreadable answer ({type(e).__name__})"))
        return st
    if len(offers) > feed["max_offers"]:
        skipped["over the row cap"] = len(offers) - feed["max_offers"]
        offers = offers[:feed["max_offers"]]
    st.update(offers=offers, skipped=skipped, parsed_at=now)
    on_success(st, feed, now)
    pickem_pages.pages(st, p, pickem_pages.SPLASH, fetch, sleep, clock, deadline, st["requests"] - before, now, scheduled)
    return st


# ------------------------------------------------------------------------------------------------------------ EPICK
# dfs-2: EPICK's logged-out board (epick-services.prod.epickfantasy.com/prophetx/board, plain GET, honest UA, 200 on 2026-12-09).
# It is a ProphetX exchange front end: each player-total contract has an order-book price per side. One ~10 MB answer per poll
# (every sport and game line), so poll_s is long, the body is dropped right after parsing and only NBA / NFL player totals with a
# mapped stat are kept. The player's name is read only by removing the exact per-market suffix the config lists for that market
# type ("<name> Total Points"); any other form is counted, never guessed. A side is read from the selection's own name
# ("over 15.5" / "under 15.5", strike equal to the contract's), never from its position. The price is the exchange's decimal
# price AFTER its fee (priceFormatsAfterFee, what a winning order is paid; the pre-fee price would put a side paying past 65% under
# the hold): shown as that price, never in +EV / arbitrage math (price_comparable false). A side listed with no after-fee price
# keeps no price and its letter is held (dfs_platforms.price_held).

def _after_fee(sel):
    """A selection's decimal price after ProphetX's fee (priceFormatsAfterFee, else adjustedPriceFormats): what a winning order
    is paid per 1 staked. None when the board does not give it (the side is then listed with no price)."""
    for k in ("priceFormatsAfterFee", "adjustedPriceFormats"):
        f = sel.get(k)
        try:
            x = float(f.get("decimal")) if isinstance(f, dict) else None
        except (TypeError, ValueError):
            x = None
        if x is not None and x > 1:
            return x
    return None


def parse_epick(doc, now, stats, tournaments):
    """The /prophetx/board answer -> (offers, skipped counts). Pure: no network, no clock."""
    offers, skipped = [], {}

    def skip(why, n=1):
        skipped[why] = skipped.get(why, 0) + n
    if not isinstance(doc, dict) or not isinstance(doc.get("markets"), list) or not isinstance(doc.get("sportEvents") or [], list):
        skip("unreadable board")
        return offers, skipped
    events = {}
    for e in doc.get("sportEvents") or []:
        try:                                 # an id or tournament that is not a plain value is counted, never a raise
            if isinstance(e, dict) and e.get("tournamentName") in tournaments and e.get("eventId") is not None:
                events[e["eventId"]] = e
        except TypeError:
            skip("unreadable event")
    cand, ids = {}, {}
    for grp in doc["markets"]:
        try:
            e = events.get(grp.get("eventId")) if isinstance(grp, dict) else None
        except TypeError:
            skip("unreadable market group"); continue
        if e is None:
            continue
        ms = grp.get("markets") or []
        if not isinstance(ms, list):
            skip("unreadable market group"); continue
        sport = tournaments[e["tournamentName"]]
        smap = stats.get(sport) or {}
        start = _iso_ts(e.get("scheduled"))
        for m in ms:
            try:
                if not isinstance(m, dict) or not str(m.get("subType") or "").startswith("player_"):
                    continue
                mapped = smap.get(m.get("subType"))
                if not mapped:
                    skip(f"unmapped stat: {sport} {m.get('subType')}"[:60]); continue
                if e.get("status") != "not_started" or start is None or start <= now or m.get("status") != "active":
                    skip("not open before the game"); continue
                suffix, stat, period = mapped
                name = m.get("name")
                if not isinstance(name, str) or not name.endswith(suffix) or not norm(name[:-len(suffix)]):
                    skip("player name not in the expected form"); continue
                name = name[:-len(suffix)].strip()
                cs = [c for c in m.get("marketContracts") or [] if isinstance(c, dict) and c.get("status") == "active"]
                if len(cs) != 1:
                    skip("not exactly one line"); continue
                c = cs[0]
                line = float(c["strike"])
                listed, best = set(), {}
                for sel in [s for lst in c.get("selections") or [] if isinstance(lst, list) for s in lst if isinstance(s, dict)]:
                    word = str(sel.get("name") or "").split(" ", 1)[0].lower()
                    if word not in ("over", "under") or sel.get("strike") != c["strike"]:
                        continue
                    try:
                        dec = float((sel.get("priceFormats") or {}).get("decimal"))
                        qty = float(sel.get("quantity") or 0)
                    except (TypeError, ValueError):
                        continue
                    if not (dec > 1 and qty > 0):
                        continue
                    listed.add(word)
                    af = _after_fee(sel)
                    if af is not None and af > best.get(word, 0):
                        best[word] = af

                def side(word):
                    x = best.get(word)       # listed with no after-fee price: offered, price None (dfs_platforms holds its letter)
                    return {"offered": word in listed, "payout": None, "price": round(x, 4) if x is not None else None}
                over, under = side("over"), side("under")
                if not (over["offered"] or under["offered"]):
                    skip("no price on either side"); continue
                event_teams = sorted({norm(x.get("abbreviation") or "") for x in e.get("competitors") or []
                                      if isinstance(x, dict)} - {""})
                o = {"provider": "epick", "book": "epick", "sport": sport, "raw_stat": m.get("subType"), "stat": stat, "period": period,
                     "subject_id": str(m.get("playerId") or ""), "player": name, "player_norm": norm(name), "team": "", "team_norm": "",
                     "game_id": str(e.get("eventId")), "line": line, "over": over, "under": under,
                     "source_at": _iso_ts(c.get("quoteVerifiedAt") or m.get("updatedAt")), "observed_at": now,
                     "event_teams": event_teams, "event_start": start}
                cand.setdefault((o["game_id"], o["player_norm"], stat, period), []).append(o)
                ids.setdefault((o["game_id"], o["player_norm"]), set()).add(o["subject_id"])
            except (TypeError, ValueError, KeyError, AttributeError):
                skip("unreadable line")
    for (gid, pn, _, _), lst in cand.items():
        if len(ids.get((gid, pn), ())) > 1:
            skip("two players share this name", len(lst)); continue
        if len({o["line"] for o in lst}) > 1:
            skip("two lines for one market", len(lst)); continue
        offers.append(lst[0])
        if len(lst) > 1:
            skip("same line listed twice", len(lst) - 1)
    return offers, skipped


def _epick_returned(doc):
    """Only a readable board may clear a withdrawal. A clean empty slate
    or a real event in an unsupported sport also demonstrates recovery.
    Broken neighbors alone never suppress a readable group.
    """
    if not isinstance(doc, dict):
        return False
    events, groups = doc.get("sportEvents"), doc.get("markets")
    if not isinstance(events, list) or not isinstance(groups, list):
        return False
    ids = {e["eventId"] for e in events if isinstance(e, dict)
           and _board_id(e.get("eventId"))
           and isinstance(e.get("tournamentName"), str) and e["tournamentName"].strip()
           and isinstance(e.get("status"), str) and e["status"].strip() and _iso_ts(e.get("scheduled")) is not None}
    if not groups:
        return bool(ids) or not events
    for group in groups:
        if (not isinstance(group, dict) or not _board_id(group.get("eventId"))
                or group["eventId"] not in ids or not isinstance(group.get("markets"), list)):
            continue
        if not group["markets"] or any(
                isinstance(m, dict) and isinstance(m.get("status"), str) and m["status"].strip()
                and isinstance(m.get("subType"), str) and m["subType"].strip() for m in group["markets"]):
            return True
    return False


def poll_epick(data_dir, now=None, fetch=http_get, sleep=time.sleep, clock=time.time):
    """One scheduled EPICK poll (one GET, conditional on its ETag). Returns the provider state. Never raises: a refusal, an
    unreadable board or any other bad answer is on_failure (backoff; the ETag is kept only from a board that parsed)."""
    pid = "epick"
    p = providers()[pid]
    feed, st = p["feed"], state(pid)
    scheduled = now is None
    now = clock() if now is None else now
    epick_hold.restore(data_dir, st, feed, now)
    if not due(st, feed, now):
        return st
    st["attempt_at"] = now
    try:
        st["requests"] += 1
        status, raw, etag = fetch(feed["board_url"], etag=st["etag"], timeout=feed["timeout_s"], tries=feed["tries"])
        st["last_status"] = status
        if status == 304 and not (st.get("parsed_at") and st.get("etag")):
            raise FetchError("no copy", 304)
        if status not in (200, 304):
            raise FetchError(f"HTTP {status}", status)
        if status == 304 and st.get("parsed_at"):
            st["not_modified"] += 1
            for o in st["offers"]:
                o["observed_at"] = now
            offers, skipped = st["offers"], st["skipped"]
        else:
            doc = _board_json(raw)
            del raw
            if st.get("withdrawn") and not _epick_returned(doc):
                raise FetchError("unreadable answer")
            offers, skipped = parse_epick(doc, now, p["stats"], feed["tournaments"])
            if skipped.get("unreadable board"):
                raise FetchError("unreadable answer")   # never a success with no lines (nor its ETag): last good lines stay until stale
            pickem_pages.epick_publish(st, p, doc, len(offers), now)
            del doc
            st["etag"] = etag
    except Exception as e:  # noqa: BLE001 - a bad answer never kills the worker
        if isinstance(e, FetchError):
            err = e
            if "no copy" in str(e):
                st["etag"] = None
        else:
            err = FetchError("unreadable answer" if isinstance(e, ValueError)
                             else f"unreadable answer ({type(e).__name__})")
        # Count the whole hold from receipt, retaining the actual request time.
        received = max(now, clock()) if scheduled else now
        on_failure(st, feed, received, err)
        epick_hold.failed(data_dir, st, feed, now, err, received=received)
        return st
    if len(offers) > feed["max_offers"]:
        skipped = dict(skipped, **{"over the row cap": len(offers) - feed["max_offers"]})
        offers = offers[:feed["max_offers"]]
    st.update(offers=offers, skipped=skipped, parsed_at=now)
    epick_hold.recovered(data_dir, st)
    on_success(st, feed, now)
    return st


# -------------------------------------------------------------------------------------------------------- HotStreak
# hs-1 (owner 2026-12-09, "Turn on all these we are partnered with all DFS & sports books" - the owner's partner attestation):
# HotStreak's GraphQL board (api3.hotstreak.gg/graphql, plain GETs, honest repo UA, no cookies, no login). Its API answers HTTP 426
# "You must download the new app update." unless the request names the web client's API version (X-HS3-Version, the value the
# web app's own bundle sends: HS3_CLIENT_VERSION "8" on 2026-12-09). That one client-version field is sent, from config
# (feed.client_version / feed.version_header, bumped without code); no other browser header is copied. A 426 is "client version
# outdated": a long wait (outdated_backoff_s), never a retry loop.
# Per poll: one games read (every listed game: league, start, its two opponents' team codes), then for each configured league the
# search pages filtered to that league (the board's own sports only: NCAA shares the Basketball sport, so the league decides).
# Each search result is one participant (one player in one game) with markets64 = base64(zlib(protobuf snapshot.Markets)): per
# market (field 1) its id (1), category id (2) and a ladder of probabilities (3), each {line 1, over 2, under 3, suspended 4} -
# field numbers read from the web app's own decoder. HotStreak shows a side as 1 / p (its "decimal" odds, e.g. 1.65x) or as p
# itself (its "probability" format, round(100 p)%); a side is not pickable in its app when suspended or when 1 / p < 1. The
# app's default line is the rung whose over and under are closest (its medianProbability); every other rung is an alternate the
# member can slide to. Kept per market: that default line, and a compact ladder (array of line / over / under) of the rungs that
# are not suspended within ladder_keep rungs of it - the board tab shows the rung at the PrizePicks / Underdog line when HotStreak
# offers it (workspace_books.build via ladder_pick), else the default line.

HOTSTREAK_GAMES_Q = "query games { games { id scheduledAt status league { id name } opponents { id team { abbreviation } } } }"
HOTSTREAK_SEARCH_Q = ("query search($page: Int, $filters: SearchFilterInput) { search(page: $page, filters: $filters) "
                      "{ totalCount results { markets64 participant { id opponentId player { id fullName } } } } }")


class _PBError(ValueError):
    pass


def _pb_varint(b, i):
    x = s = 0
    while True:
        if i >= len(b) or s > 63:
            raise _PBError("varint")
        c = b[i]
        i += 1
        x |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return x, i


def _pb_fields(b):
    """One protobuf message -> [(field number, wire type, value)]. Only wire types 0 / 1 / 2 / 5; anything else is unreadable."""
    import struct
    i, out = 0, []
    while i < len(b):
        k, i = _pb_varint(b, i)
        f, w = k >> 3, k & 7
        if w == 0:
            v, i = _pb_varint(b, i)
        elif w == 1:
            if i + 8 > len(b):
                raise _PBError("double")
            v = struct.unpack("<d", b[i:i + 8])[0]
            i += 8
        elif w == 2:
            n, i = _pb_varint(b, i)
            if i + n > len(b):
                raise _PBError("bytes")
            v = b[i:i + n]
            i += n
        elif w == 5:
            if i + 4 > len(b):
                raise _PBError("float")
            v = struct.unpack("<f", b[i:i + 4])[0]
            i += 4
        else:
            raise _PBError(f"wire type {w}")
        out.append((f, w, v))
    return out


def hotstreak_markets(b64, max_bytes):
    """markets64 -> [(market id, category id, [(line, over, under, suspended)])]. Raises ValueError on anything unreadable
    (bad base64, bad zlib, an answer past max_bytes once inflated, a malformed message)."""
    import base64
    import binascii
    import zlib
    try:
        raw = base64.b64decode(b64, validate=True)
        z = zlib.decompressobj()
        data = z.decompress(raw, max_bytes)
        if z.unconsumed_tail:
            raise _PBError("markets past the size cap")
    except (binascii.Error, zlib.error, TypeError) as e:
        raise _PBError(type(e).__name__) from e
    out = []
    for f, w, v in _pb_fields(data):
        if f != 1 or w != 2:
            continue
        mid, cat, rungs = None, None, []
        for ff, ww, vv in _pb_fields(v):
            if ff == 1 and ww == 2:
                mid = vv.decode("utf-8", "strict")
            elif ff == 2 and ww == 2:
                cat = vv.decode("utf-8", "strict")
            elif ff == 3 and ww == 2:
                r = {1: None, 2: None, 3: None, 4: 0}
                for a, wa, x in _pb_fields(vv):
                    if a in (1, 2, 3) and wa == 1:
                        r[a] = x
                    elif a == 4 and wa == 0:
                        r[4] = x
                rungs.append((r[1], r[2], r[3], bool(r[4])))
        out.append((mid, cat, rungs))
    return out


def _gid_num(gid, kind):
    """'Z2lkOi8vaHMzL0NhdGVnb3J5LzEy' (base64 of 'gid://hs3/Category/12') -> '12'; None unless it is exactly that form."""
    import base64
    import binascii
    try:
        s = base64.b64decode(str(gid) + "=" * (-len(str(gid)) % 4), validate=True).decode("ascii")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    pre = f"gid://hs3/{kind}/"
    n = s[len(pre):] if s.startswith(pre) else ""
    return n if n.isdigit() else None


def hotstreak_side(p, suspended):
    """One side of one rung as the board stores it: HotStreak's per-pick multiplier 1 / p in "payout" (its app's own number).
    Not offered when the rung is suspended, p is missing / not positive, or 1 / p < 1 (HotStreak disables that button)."""
    ok = not suspended and isinstance(p, float) and math.isfinite(p) and p > 0 and 1.0 / p >= 1.0
    return {"offered": ok, "payout": round(1.0 / p, 4) if ok else None, "price": None}


def ladder_pick(o, lines):
    """The rung of a HotStreak offer to show beside a board record: the first of `lines` (the board's standard PrizePicks /
    Underdog lines of that player and stat, preferred platform first) that the kept ladder lists, else the default line.
    -> a new offer dict (the shared state offer is never changed) with that rung's line and sides, and "rung": "board" | "main"."""
    lad = o.get("ladder")
    rungs = {}
    if lad is not None:
        for i in range(0, len(lad) - 2, 3):
            rungs.setdefault(lad[i], (lad[i + 1], lad[i + 2]))
    for ln in lines:
        try:
            x = float(ln)
        except (TypeError, ValueError):
            continue
        if x in rungs:
            ov, un = rungs[x]
            ov = None if math.isnan(ov) else ov
            un = None if math.isnan(un) else un
            return dict(o, line=x, over=hotstreak_side(ov, False), under=hotstreak_side(un, False), rung="board")
    return dict(o, rung="main")


def parse_hotstreak(doc, now, stats, sport, opponents, team_codes, ladder_keep=20, max_bytes=2_000_000, seen=None):
    """One search page -> (offers, skipped counts). Pure: no network, no clock. opponents = {opponent id: {"game", "start",
    "status", "league", "team", "teams"}} from the games read (only this league's games). seen = participant / category pairs
    already read this poll."""
    from array import array
    offers, skipped = [], {}
    seen = set() if seen is None else seen

    def skip(why, n=1):
        skipped[why] = skipped.get(why, 0) + n
    s = ((doc.get("data") or {}).get("search") if isinstance(doc, dict) and isinstance(doc.get("data"), dict) else None)
    if not isinstance(s, dict) or not isinstance(s.get("results"), list) or (isinstance(doc, dict) and doc.get("errors")):
        skip("unreadable page")
        return offers, skipped
    smap = stats.get(sport) or {}
    codes = team_codes.get(sport) or {}
    for res in s["results"]:
        try:
            if not isinstance(res, dict):
                skip("unreadable result"); continue
            part = res.get("participant") or {}
            pl = part.get("player") or {}
            name = pl.get("fullName")
            if not isinstance(name, str) or not norm(name):
                skip("no player name"); continue
            g = opponents.get(part.get("opponentId"))
            if g is None:
                skip("game not listed"); continue
            if g["status"] != "pregame" or g["start"] is None or g["start"] <= now:
                skip("not open before the game"); continue
            b64 = res.get("markets64")
            if not isinstance(b64, str) or not b64:
                skip("no markets"); continue
            try:
                markets = hotstreak_markets(b64, max_bytes)
            except (ValueError, UnicodeDecodeError):
                skip("unreadable markets"); continue
            team = codes.get(g["team"], g["team"])
            for mid, cat, rungs in markets:
                n = _gid_num(cat, "Category")
                mapped = smap.get(n) if n else None
                if not mapped:
                    skip(f"unmapped stat: {sport} {n or '?'}"[:60]); continue
                key = (part.get("id"), n)
                if key in seen:
                    skip("market listed twice"); continue
                seen.add(key)
                both = [r for r in rungs if isinstance(r[0], float) and math.isfinite(r[0]) and isinstance(r[1], float) and isinstance(r[2], float)]
                if not both:
                    skip("no ladder"); continue
                # HotStreak's own default line: the rung whose two probabilities are closest (first one on a tie, as its app)
                main = min(both, key=lambda r: abs(r[1] - r[2]))
                lad = sorted({r[0]: r for r in rungs if isinstance(r[0], float) and math.isfinite(r[0])}.values(), key=lambda r: r[0])
                at = next(i for i, r in enumerate(lad) if r[0] == main[0])
                keep = array("d")
                for r in lad[max(0, at - ladder_keep):at + ladder_keep + 1]:
                    if r[3]:
                        continue                          # a suspended rung cannot be picked in the app: never shown
                    keep.extend((r[0], r[1] if isinstance(r[1], float) else math.nan, r[2] if isinstance(r[2], float) else math.nan))
                over, under = hotstreak_side(main[1], main[3]), hotstreak_side(main[2], main[3])
                if not (over["offered"] or under["offered"] or len(keep)):
                    skip("every rung suspended"); continue
                offers.append({"provider": "hotstreak", "book": "hotstreak", "sport": sport, "raw_stat": n, "stat": mapped[0],
                               "period": mapped[1], "subject_id": str(pl.get("id") or ""), "player": name, "player_norm": norm(name),
                               "team": team, "team_norm": norm(team), "game_id": str(g["game"]), "line": main[0],
                               "over": over, "under": under, "source_at": None, "observed_at": now,
                               "event_teams": sorted({norm(codes.get(t, t)) for t in g["teams"]} - {""}), "event_start": g["start"],
                               "ladder": keep, "market_id": str(mid or "")})
        except (TypeError, ValueError, KeyError, AttributeError, StopIteration):
            skip("unreadable result")
    return offers, skipped


def hotstreak_games(doc, leagues):
    """The games read -> ({league name: league id}, {opponent id: game facts}) for the configured leagues only. ValueError when
    the answer is not a games list."""
    gs = ((doc.get("data") or {}).get("games") if isinstance(doc, dict) and isinstance(doc.get("data"), dict) else None)
    if not isinstance(gs, list) or (isinstance(doc, dict) and doc.get("errors")):
        raise ValueError("unreadable games")
    ids, opp = {}, {}
    for g in gs:
        try:
            lg = (g.get("league") or {})
            if lg.get("name") not in leagues:
                continue
            ids.setdefault(lg["name"], lg.get("id"))
            ops = [o for o in g.get("opponents") or [] if isinstance(o, dict)]
            teams = [str((o.get("team") or {}).get("abbreviation") or "") for o in ops]
            for o, t in zip(ops, teams):
                if o.get("id"):
                    opp[o["id"]] = {"game": g.get("id"), "start": _iso_ts(g.get("scheduledAt")), "status": g.get("status"),
                                    "league": lg["name"], "team": t, "teams": teams}
        except (TypeError, AttributeError, KeyError):
            continue
    return ids, opp


def _hs_url(feed, query, variables=None, op=None):
    import urllib.parse
    q = {"query": query}
    if variables is not None:
        q["variables"] = json.dumps(variables, separators=(",", ":"))
    if op:
        q["operationName"] = op
    return feed["graphql_url"] + "?" + urllib.parse.urlencode(q)


def poll_hotstreak(data_dir, now=None, fetch=http_get, sleep=time.sleep, clock=time.time):
    """One scheduled HotStreak poll: the games read, then each configured league's search pages inside poll_budget_s. Returns the
    provider state. Never raises: a 426 (client version outdated), a refusal, an unreadable answer or any other bad answer is
    on_failure (backoff; the last good lines stay until stale). Holds only the parsed offers and their compact ladders."""
    pid = "hotstreak"
    p = providers()[pid]
    feed, st = p["feed"], state(pid)
    scheduled = now is None
    now = clock() if now is None else now
    if not due(st, feed, now):
        return st
    st["attempt_at"] = now
    before, deadline = st["requests"], clock() + poll_budget_s(feed)
    kw = {"timeout": feed["timeout_s"], "tries": feed["tries"], "headers": {feed["version_header"]: str(feed["client_version"])}}
    offers, skipped, seen = [], {}, set()
    try:
        st["requests"] += 1
        _, raw, _ = fetch(_hs_url(feed, HOTSTREAK_GAMES_Q, op="games"), **kw)
        doc = _json(raw)
        del raw
        league_ids, opponents = hotstreak_games(doc, feed["leagues"])
        try:
            extra = pickem_pages.leagues(doc, now) if pickem_extra.enabled(pid) else {}
        except (KeyError, AttributeError, ValueError, TypeError):
            extra = {}
        del doc
        for league, sport in feed["leagues"].items():
            lid = league_ids.get(league)
            if not lid:
                skipped[f"no games listed: {sport}"] = 1
                continue
            opp, got = {k: v for k, v in opponents.items() if v["league"] == league}, 0
            for page in range(1, feed["max_pages_per_league"] + 1):
                if clock() > deadline:
                    raise FetchError("time budget")
                sleep(feed["page_gap_s"])
                st["requests"] += 1
                _, raw, _ = fetch(_hs_url(feed, HOTSTREAK_SEARCH_Q, {"page": page, "filters": {"league": lid, "activeMarketsOnly": True}},
                                          "search"), **kw)
                doc = _json(raw)
                del raw
                o, sk = parse_hotstreak(doc, now, p["stats"], sport, opp, feed.get("team_codes") or {}, feed["ladder_keep"],
                                        feed["max_markets_bytes"], seen)
                if sk.get("unreadable page"):
                    raise FetchError("unreadable answer")   # never a success with no lines: the last good lines stay until stale
                offers.extend(o)
                for k, v in sk.items():
                    skipped[k] = skipped.get(k, 0) + v
                res = doc["data"]["search"]
                n, total = len(res.get("results") or []), res.get("totalCount")
                del doc
                got += n
                if not n or not isinstance(total, int) or got >= total:
                    break
            else:
                skipped[f"over the page cap: {sport}"] = 1
    except FetchError as e:
        if e.status == 426:
            # the API wants a newer client version: say so, wait long, never retry in a loop (bump feed.client_version)
            on_failure(st, feed, now, FetchError("client version outdated (HTTP 426)", 426, e.retry_after))
            wait = feed.get("outdated_backoff_s", feed["backoff_max_s"])
            st.update(backoff_until=max(st["backoff_until"], now + wait), next_at=max(st["next_at"], now + wait))
        else:
            on_failure(st, feed, now, e)
        return st
    except ValueError:
        on_failure(st, feed, now, FetchError("unreadable answer"))
        return st
    except Exception as e:                    # noqa: BLE001 - any other bad answer is a failure with backoff, never a raise
        on_failure(st, feed, now, FetchError(f"unreadable answer ({type(e).__name__})"))
        return st
    if len(offers) > feed["max_offers"]:
        skipped["over the row cap"] = len(offers) - feed["max_offers"]
        offers = offers[:feed["max_offers"]]
    st.update(offers=offers, skipped=skipped, parsed_at=now)
    on_success(st, feed, now)
    pickem_pages.pages(st, p, extra, fetch, sleep, clock, deadline, st["requests"] - before, now, scheduled)
    return st


_KALSHI_EV = re.compile(r"^[A-Z0-9]+-\d{2}[A-Z]{3}\d{2}([A-Z]{4,8})$")
_KALSHI_TEAM_ALIAS = {
    "nba": {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "PHO": "PHX", "BRK": "BKN", "CHO": "CHA"},
    "nfl": {"LA": "LAR", "JAC": "JAX", "WSH": "WAS"},
}
_KALSHI_CODES = {
    "nba": frozenset({
        "ATL", "BKN", "BOS", "CHA", "CHI", "CLE", "DAL", "DEN", "DET", "GSW", "HOU", "IND", "LAC", "LAL", "MEM",
        "MIA", "MIL", "MIN", "NOP", "NYK", "OKC", "ORL", "PHI", "PHX", "POR", "SAC", "SAS", "TOR", "UTA", "WAS",
        "GS", "NO", "NY", "SA", "PHO", "BRK", "CHO",
    }),
    "nfl": frozenset({
        "ARI", "ATL", "BAL", "BUF", "CAR", "CHI", "CIN", "CLE", "DAL", "DEN", "DET", "GB", "HOU", "IND", "JAX",
        "KC", "LV", "LAC", "LAR", "MIA", "MIN", "NE", "NO", "NYG", "NYJ", "PHI", "PIT", "SF", "SEA", "TB", "TEN",
        "WAS", "LA", "JAC", "WSH",
    }),
}


def _kalshi_split_teams(sport, pair_str):
    codes = _KALSHI_CODES.get(sport, ())
    for i in range(2, len(pair_str) - 1):
        a, b = pair_str[:i], pair_str[i:]
        if a in codes and b in codes:
            return a, b
    return None, None


def kalshi_newest():
    """The owner's switch, off: SCOUT_KALSHI_NEWEST_1230=1 on cs2-scout. It also decides which contracts the graded Kalshi tab has and which of its
    lines a card shows, so letters can change by it. Off: the tab, its contracts and their cards are read as before it."""
    return os.getenv("SCOUT_KALSHI_NEWEST_1230") == "1"


def _kalshi_as_before(m, series, now):
    """The tab's check of one contract from before kalshi_contract.read: ((player, line, Over ask, Under ask), None) or (None, why)."""
    def number(v):
        try:
            x = float(v)
            return x if math.isfinite(x) else None
        except (TypeError, ValueError):
            return None
    if not isinstance(m, dict) or m.get("status") not in ("active", "open"):
        return None, "not open"
    title = str(m.get("title") or "")
    if ":" not in title:
        return None, "no player title"
    line = number(m.get("floor_strike"))
    if line is None or line < 0:
        return None, "no strike"
    over, under = (x if (x := number(m.get(k))) is not None and 0.0 < x < 1.0 else None for k in ("yes_ask_dollars", "no_ask_dollars"))
    if over is None and under is None:
        return None, "no two-sided price"
    return (title.split(":", 1)[0].strip(), line, over, under), None


def kalshi_props_offers(doc, sport, series_ticker, mapped, now, strict=None):
    """Parse one Kalshi public /trade-api/v2/markets response for a player prop series. strict (kalshi_newest() unless given): one acceptance
    check for all readers; an answer that lists one contract more than once has it once when all its copies are sound and say the same, else
    not at all; so for one player and line under two tickers."""
    from price_contracts import kalshi_contract
    strict = kalshi_newest() if strict is None else strict
    check, when = (kalshi_contract.read, kalshi_contract.epoch) if strict else (_kalshi_as_before, _iso_ts)
    offers, skipped = [], {}
    skip = lambda why: skipped.__setitem__(why, skipped.get(why, 0) + 1)
    markets = (doc or {}).get("markets") if isinstance(doc, dict) else None
    if not isinstance(markets, list):
        raise ValueError("unreadable kalshi markets")
    aliases = _KALSHI_TEAM_ALIAS.get(sport, {})
    for m in markets:
        try:
            got, why = check(m, series_ticker, now)
            if got is None:
                skip(why); continue
            player, line, over_p, under_p = got
            over_ok, under_ok = over_p is not None, under_p is not None
            if not norm(player):
                skip("no player name"); continue
            ev = str(m.get("event_ticker") or "")
            tk = str(m.get("ticker") or "")
            parts = tk.split("-")
            em = _KALSHI_EV.match(ev)
            teams = []
            team = ""
            if em:
                raw1, raw2 = _kalshi_split_teams(sport, em.group(1))
                if raw1 and raw2:
                    t1 = aliases.get(raw1, raw1)
                    t2 = aliases.get(raw2, raw2)
                    teams = sorted({norm(t1), norm(t2)} - {""})
                    seg = parts[2] if len(parts) >= 3 else ""
                    if seg.startswith(raw1):
                        team = t1
                    elif seg.startswith(raw2):
                        team = t2
            if not team or len(teams) != 2:
                skip("unresolved team"); continue
            start = when(m.get("occurrence_datetime")) or when(m.get("expected_expiration_time"))
            if start is None or start <= now:
                skip("started or no start"); continue
            offers.append({
                "provider": "kalshi_props", "book": "kalshi_props", "sport": sport,
                "raw_stat": series_ticker, "stat": mapped[0], "period": mapped[1],
                "subject_id": tk, "player": player, "player_norm": norm(player),
                "team": team, "team_norm": norm(team), "game_id": ev, "line": line,
                "over": {"offered": over_ok, "price": over_p if over_ok else None, "payout": None},
                "under": {"offered": under_ok, "price": under_p if under_ok else None, "payout": None},
                "source_at": None, "observed_at": now, "event_teams": teams, "event_start": start,
                "market_id": tk, "closes": kalshi_contract.epoch(m.get("close_time")) if strict else None,
            })
        except Exception:                         # noqa: BLE001 - one odd entry never costs the others of this answer
            skip("unreadable market")
    if not strict:
        return offers, skipped
    copies, lines = {}, {}
    for m in markets:
        if isinstance(m, dict) and isinstance(m.get("ticker"), str):
            copies[m["ticker"]] = copies.get(m["ticker"], 0) + 1
    if any(n > 1 for n in copies.values()):
        read = {}
        for o in offers:
            read.setdefault(o["subject_id"], []).append(o)
        offers = [rows[0] for t, rows in read.items() if len(rows) == copies[t] and all(o == rows[0] for o in rows)]
        if len(offers) < len(read):
            skipped["listed twice, not the same"] = len(read) - len(offers)
    for o in offers:
        lines.setdefault((o["game_id"], o["player_norm"], o["line"]), []).append(o)
    if len(lines) < len(offers):
        skipped["one line, two contracts"] = sum(len(rows) for rows in lines.values() if len(rows) > 1)
        offers = [rows[0] for rows in lines.values() if len(rows) == 1]
    if doc.get("cursor") not in (None, ""):       # only an empty cursor ends the list, however short the page
        skip("a further page not read")
    return offers, skipped


class _KalshiHeld(FetchError):
    """Another reader triggered the shared cooldown before this turn could send."""


def _kalshi_get(url, timeout=None, tries=1):
    """One request through kalshi.py's gate: one address, one spacing and one 429 hold for every Kalshi reader of this service."""
    import kalshi
    import requests
    try:
        r = kalshi._get(url)
    except kalshi.RateLimited as e:
        if e.held:
            raise _KalshiHeld(str(e), retry_after=e.retry_after) from e
        raise FetchError("HTTP 429", 429, e.retry_after)
    except requests.RequestException as e:
        raise FetchError(type(e).__name__, getattr(getattr(e, "response", None), "status_code", None))
    return r.status_code, r.content, None


KALSHI_LIVE = None              # server.py: () -> the sports service's {"state", "markets", "closed", "grades"} (its Kalshi price stream), or None


def _kalshi_same(o, listed):
    """Do the stream and the public list mean the same bet by this ticker? If not, nobody can tell which is right: no price."""
    return listed is None or (all(o[k] == listed[k] for k in ("player_norm", "team_norm", "line", "stat", "game_id"))
                              and abs(o["event_start"] - listed["event_start"]) <= 21600)


def _kalshi_stream(st, feed, now):
    """kalshi-live-1230: once a minute, the prices the sports service hears from Kalshi's own live stream; no request to Kalshi. Every market
    goes through kalshi_props_offers with the moment its own price arrived. The public lists are read exactly as without it.

    Only an answer of a running stream replaces what was held: a market it no longer has, or that has no valid price now, is closed as of
    then. A failed read changes nothing; what was held ends by its own age. Without the stream: one more look in ten minutes; None: the
    sports service has not said that it has a key, and it was not asked.

    Its permission to enter the graded tab (grades) counts only while the last answer is one of a running stream that gives it."""
    def revoke():
        if st.get("stream_grades"):
            st["stream_grades"] = False
    if KALSHI_LIVE is None or os.getenv("SPORTS_KALSHI_FEED") == "0":
        return revoke()
    if now < st.get("stream_next", 0):
        return
    try:
        doc = KALSHI_LIVE()
        if doc is None:
            return revoke()
        state, markets, ended = doc.get("state"), doc["markets"] if doc.get("state") else [], doc.get("closed") or {}
    except Exception as e:                    # noqa: BLE001 - the public reader is the answer to any failure here
        state, markets, ended = f"not reachable ({type(e).__name__})", [], {}
    up = state in ("live", "connecting", "waiting")
    st["stream_next"], st["stream_state"] = now + (60 if up else 600), state
    if not up:
        return revoke()
    known = {(sport, t): mapped for part in ("series", "stream_series") for sport, smap in (feed.get(part) or {}).items() for t, mapped in smap.items()}
    held, got = st.get("stream") or {}, {}
    closed = {t: at for t, at in (st.get("stream_closed") or {}).items() if now - at < 3600}
    listed = {o["subject_id"]: o for x in (st.get("series") or {}).values() for o in x.get("offers") or ()}

    def close(ticker, at):
        closed[ticker] = max(at, closed.get(ticker, 0))
    for m in markets:
        mapped, seen = known.get((m.get("league"), m.get("series"))), m.get("seen")
        if mapped and type(seen) in (int, float) and 0 < seen <= now + 5:
            one, _ = kalshi_props_offers({"markets": [m]}, m["league"], m["series"], mapped, min(seen, now), strict=True)
            if one and _kalshi_same(one[0], listed.get(one[0]["subject_id"])):
                got[one[0]["subject_id"]] = one[0]
            else:
                close(m.get("ticker"), min(seen, now))
    for t, at in ended.items():
        if type(at) in (int, float) and at <= now + 5:
            close(t, min(at, now))
    for t in held.keys() - got.keys() if state == "live" else ():        # older readings of it are not taken up again
        close(t, held[t]["observed_at"])
    ends = {}
    for o in got.values():
        if o["closes"]:
            ends.setdefault(o["sport"], set()).add(o["closes"])
    st.update(stream=got, stream_closed=closed, stream_closes=ends, stream_at=now, stream_grades=doc.get("grades") is True)
    if st["stream_grades"] and got:
        st["at"] = now


def _kalshi_read(old, doc, got, sound, now, limit=1200):
    """What one successful answer changes in what is held of its series. It replaces only what it covers: the whole series when the list
    ends with it (no cursor), else the contracts on this page. sound: {ticker: close time} of the contracts that gave an offer; every other
    one on the page has no price, whatever is wrong with it. seen: {ticker: (last sound reading, or 0; last other one, or 0; close time)}.
    whole: the time of the last complete list. A withdrawal therefore stands until a newer sound reading of that very contract, and a page
    that does not list a contract says nothing about it."""
    page = {t for m in doc["markets"] if isinstance(m, dict) and isinstance(t := m.get("ticker"), str)}
    whole = doc.get("cursor") in (None, "")
    seen = {} if whole else {t: x for t, x in (old.get("seen") or {}).items() if now - max(x[0], x[1]) < 3600}
    seen.update({t: (now, 0, sound[t]) if t in sound else (0, now, None) for t in page})
    # the contracts it did not list, at their own age: for the view only rows and cards. The graded tab has the last answer's alone, as before
    kept = [] if whole else [o for part in ("offers", "kept") for o in old.get(part) or () if o["subject_id"] not in page and now - o["observed_at"] <= limit]
    return {"offers": got, "kept": kept, "seen": seen, "whole": now if whole else old.get("whole", 0),
            "closes": frozenset(x[2] for x in seen.values() if x[2])}          # a handful: the contracts of a game share theirs


def _kalshi_forget(lists, now, limit):
    """Carried rows leave memory on their own reading's age, also when no read succeeds any more."""
    for ticker, x in list(lists.items()):
        kept = x.get("kept") or ()
        if any(now - o["observed_at"] > limit for o in kept):
            lists[ticker] = dict(x, kept=[o for o in kept if now - o["observed_at"] <= limit])


def _kalshi_verdict(lists, ticker, seen, now, limit):
    """(is a price of this contract read at `seen` no price now, its coming close time or None) by this service's own lists. While a list
    is current, only a sound reading of its own ends a withdrawal or a passed close time: another reader's newer price does not. When the
    list is older than `limit`, a price read after it counts again."""
    x = lists.get(ticker.split("-", 1)[0]) or {}
    priced, bare, closes = (x.get("seen") or {}).get(ticker, (0, 0, None))
    bare = bare or (x.get("whole", 0) if priced < x.get("whole", 0) else 0)
    if closes and closes <= now:
        bare, closes = max(bare, closes), None
    return bool(bare and (bare >= (seen or 0) or now - x["at"] <= limit)), closes


def _kalshi_ends(st, lists, ticker, seen, now, limit):
    """_kalshi_verdict, with what the live stream said of the contract since: the stream's own sound reading is one too, and a market it
    closed stays closed until a newer sound reading, streamed or of this service's own list."""
    gone, closes = _kalshi_verdict(lists, ticker, seen, now, limit)
    x = lists.get(ticker.split("-", 1)[0]) or {}
    priced, bare, ends = (x.get("seen") or {}).get(ticker, (0, 0, None))
    read = max(bare, x.get("whole", 0), ends if ends and ends <= now else 0) if gone else priced
    live, shut = (st.get("stream") or {}).get(ticker), (st.get("stream_closed") or {}).get(ticker, 0)
    if live and live["observed_at"] > max(shut, read) and now - live["observed_at"] <= limit:
        return (True, None) if live["closes"] and live["closes"] <= now else (False, live["closes"])
    if shut > priced and (shut >= (seen or 0) or now - shut <= limit):
        return True, None
    return gone, closes


def poll_kalshi_props(data_dir, fetch=_kalshi_get, clock=time.time, sleep=time.sleep):
    """One turn of Kalshi's public player prop series (NBA and NFL): one request for the oldest due series.

    2026-12-23: nine requests in a row on their own path ran this feed and the older Kalshi readers into HTTP 429. Now a series is
    read per turn of the poller (5 s apart), each at most once in poll_s. A hold keeps what was read: a series leaves on its own age."""
    p = providers()["kalshi_props"]
    feed, st, now = p["feed"], state("kalshi_props"), clock()
    _kalshi_stream(st, feed, now)
    _kalshi_forget(st.get("series") or {}, now, feed["stale_after_s"])
    if now < max(st["next_at"], st["backoff_until"]):
        return st
    todo = [(sport, ticker, mapped) for sport, smap in (feed.get("series") or {}).items() for ticker, mapped in smap.items()]
    if not todo:
        return st
    held = st.setdefault("series", {})
    read_at = lambda x: (held.get(x[1]) or {}).get("at") or 0
    # A real 429 spends this ticker's turn. It cannot advance a quote's
    # timestamp or delay another due ticker beyond the shared hold.
    refused = st.setdefault("series_limited_at", {})

    def due_at(item):
        last = max(read_at(item), refused.get(item[1], 0))
        return last + feed["poll_s"] if last else 0

    earliest = min(todo, key=due_at)
    if now < (next_allowed := due_at(earliest)):
        st["next_at"] = next_allowed
        return st
    sport, ticker, mapped = earliest
    sent = True
    try:
        code, raw, _ = fetch(feed["markets_url"].format(series=ticker), timeout=feed["timeout_s"], tries=1)
        if code != 200:
            raise FetchError(f"HTTP {code}", code)
        doc = json.loads(raw.decode("utf-8", "replace"))
        got, skipped = kalshi_props_offers(doc, sport, ticker, mapped, now)
        read = _kalshi_read(held.get(ticker) or {}, doc, got, {o["subject_id"]: o["closes"] for o in got}, now, feed["stale_after_s"]) if kalshi_newest() else {"offers": got}
    except _KalshiHeld as e:
        sent = False
        resume = clock() + e.retry_after + 5
        st.update(backoff_until=resume, next_at=resume)
        return st
    except FetchError as e:
        on_failure(st, feed, now, e)
        if e.status == 429:
            # Start the interval after the response, including any wait for the dispatch gate.
            refused[ticker] = max(now, clock())
            if e.retry_after:          # the gate already lengthens its own hold: wait it out once, no second doubling
                resume = refused[ticker] + e.retry_after + 5
                st.update(failures=1, backoff_until=resume, next_at=resume)
            st["next_at"] = max(st["next_at"], min(map(due_at, todo)))
        return st
    except Exception as e:                    # noqa: BLE001 - any other bad answer is a failure with backoff, never a raise
        on_failure(st, feed, now, FetchError(f"unreadable answer ({type(e).__name__})"))
        return st
    finally:
        if sent:
            st["attempt_at"] = now
            st["requests"] += 1
    refused.pop(ticker, None)
    held[ticker] = dict(read, at=now, skipped=skipped)
    fresh = [held[x[1]] for x in todo if now - read_at(x) <= feed["stale_after_s"]]
    offers, skipped = [o for x in fresh for o in x["offers"]], {}
    for x in fresh:
        for k, v in x["skipped"].items():
            skipped[k] = skipped.get(k, 0) + v
    if len(offers) > feed["max_offers"]:
        skipped["over the row cap"] = len(offers) - feed["max_offers"]
        offers = offers[:feed["max_offers"]]
    st.update(offers=offers, skipped=skipped, parsed_at=now)
    on_success(st, feed, now)
    st["next_at"] = max(now, min(map(due_at, todo)))
    return st


POLLERS = {"sleeper": poll_sleeper, "dabble": poll_dabble, "splash": poll_splash, "epick": poll_epick, "hotstreak": poll_hotstreak, "kalshi_props": poll_kalshi_props}


def offers(pid, sport=None, now=None):
    """Current offers of a direct provider, [] when it is off or not fresh (a stale feed hides its lines)."""
    if not enabled(pid) or pid not in POLLERS:
        return []
    st, feed = state(pid), providers()[pid]["feed"]
    now = time.time() if now is None else now
    if freshness(st, feed, now) != "ok":
        return []
    if pid == "dabble":
        return [o for o in st["offers"] if (sport is None or o["sport"] == sport)
                and dabble_resume.number(o.get("observed_at")) and 0 < o["observed_at"] <= now
                and now < dabble_resume.expiry(o, feed["stale_after_s"])]
    if pid == "kalshi_props":                 # read a series at a time: each leaves on its own age
        rows = [o for o in st["offers"] if (sport is None or o["sport"] == sport) and now - o["observed_at"] <= feed["stale_after_s"]
                and not (o.get("closes") and o["closes"] <= now)]                       # its close time is a hard end, read again or not
        if st.get("stream_grades"):           # SPORTS_KALSHI_FEED_GRADES=1 on the sports service; else this tab, which is graded, is the list's alone:
            #                                   a price moved or a rung closed by the stream would move the letters of the whole ladder
            rows = [o for o in rows if (st.get("stream_closed") or {}).get(o["subject_id"], 0) < o["observed_at"]]
            rows = list(_kalshi_newest(rows, st, feed, sport, now).values())[:feed["stream_max_offers"]]
        return rows
    return [o for o in st["offers"] if sport is None or o["sport"] == sport]


def _kalshi_newest(rows, st, feed, sport, now):
    """{ticker: offer}: of each contract the newer reading, public list or live stream, each within its own age limit."""
    out = {o["subject_id"]: o for o in rows}
    for t, o in (st.get("stream") or {}).items():
        if ((sport is None or o["sport"] == sport) and now - o["observed_at"] <= feed["stale_after_s"] and not (o["closes"] and o["closes"] <= now) and st["stream_closed"].get(t, 0) < o["observed_at"]
                and not (t in out and out[t]["observed_at"] >= o["observed_at"])):
            out[t] = o
    return out


def kalshi_reading(sport, now, stream=True):
    """What this service last read of Kalshi's player props: ({ticker: offer}, verdict, mark). verdict(ticker, seen): _kalshi_verdict; a
    failed read does not change it. mark changes with every read. stream=False: the public lists alone, as without the live stream.
    Without kalshi_newest() the lists stay out of it: the live stream alone, for rows and lines that have no letter."""
    if not enabled("kalshi_props") or not kalshi_newest() and not (stream and kalshi_streaming()):
        return {}, lambda ticker, seen: (False, None), None
    st = state("kalshi_props")
    lists, limit = dict(st.get("series") or {}) if kalshi_newest() else {}, providers()["kalshi_props"]["feed"]["stale_after_s"]
    rows = {o["subject_id"]: o for x in lists.values() for o in x.get("kept") or () if o["sport"] == sport and now - o["observed_at"] <= limit}
    if kalshi_newest():
        rows.update((o["subject_id"], o) for o in offers("kalshi_props", sport, now))
    if not stream:
        return rows, lambda ticker, seen: _kalshi_verdict(lists, ticker, seen, now, limit), None
    rows = _kalshi_newest(rows.values(), st, providers()["kalshi_props"]["feed"], sport, now)
    closed = st.get("stream_closed") or {}
    return rows, lambda ticker, seen: _kalshi_ends(st, lists, ticker, seen, now, limit), (
        len(rows), max((o["observed_at"] for o in rows.values()), default=0), max((x["at"] for x in lists.values()), default=0), max(closed.values(), default=0), len(closed))


def kalshi_closed(sport, since, now):
    """Did a contract of this sport reach the close time this service last read for it, after `since`?"""
    if not enabled("kalshi_props"):
        return False
    st = state("kalshi_props")
    held, live = st.get("series") or {}, (st.get("stream_closes") or {}).get(sport) or ()
    return any(since < t <= now for name in (providers()["kalshi_props"]["feed"].get("series") or {}).get(sport) or () for t in (held.get(name) or {}).get("closes") or ()) or any(
        since < t <= now for t in live)


def kalshi_gone(ticker, seen, now, stream=True):
    """Is a price of this contract read at `seen` no price any more? For the copies a card or a tab keeps between two builds.
    stream=False: by the public lists alone, for the graded tab's own lines."""
    if not isinstance(ticker, str) or not enabled("kalshi_props"):
        return False
    st = state("kalshi_props")
    lists, limit = (st.get("series") or {}) if kalshi_newest() else {}, providers()["kalshi_props"]["feed"]["stale_after_s"]
    return (_kalshi_ends(st, lists, ticker, seen, now, limit) if stream or st.get("stream_grades") else _kalshi_verdict(lists, ticker, seen, now, limit))[0]


def kalshi_streaming():
    """Has the live stream said anything the public lists did not?"""
    st = _STATE.get("kalshi_props") or {}
    return bool(st.get("stream") or st.get("stream_closed"))


def poll_one(pid, fn, data_dir, now=None):
    """One poller tick of one provider. The pollers never raise; if one still does, the poller thread never dies on it AND the
    provider backs off (on_failure), so a bad answer is never re-read on every 5 s tick."""
    checkpoint = _resume_dabble(data_dir, time.time() if now is None else now) if pid == "dabble" else None
    before = checkpoint["attempt_at"] if checkpoint else None
    try:
        fn(data_dir)
    except Exception as e:                    # noqa: BLE001 - the poller never dies on one bad answer
        st = state(pid)
        st["last_error"] = type(e).__name__
        try:
            on_failure(st, providers()[pid]["feed"], time.time() if now is None else now, FetchError(type(e).__name__))
        except Exception:                     # noqa: BLE001 - a provider without backoff settings keeps the error only
            pass
    reqs = state(pid).get("_budget") if pid == "dabble" else None
    if reqs is not None and checkpoint and checkpoint["attempt_at"] != before:
        try:                                  # feeds-noblock-1221: a restart keeps the last hour's Dabble send times
            feed_budget.save(data_dir, pid, reqs, checkpoint["attempt_at"])
        except Exception as exc:              # noqa: BLE001 - disk pressure never adds a request
            checkpoint["budget_error"] = type(exc).__name__
    if checkpoint and checkpoint["attempt_at"] != before:
        try:
            dabble_resume.save(data_dir, checkpoint, providers()[pid])
            checkpoint.pop("resume_error", None)
        except Exception as exc:  # disk pressure cannot change the poll result or trigger an extra request
            checkpoint["resume_error"] = type(exc).__name__


def start(data_dir):
    """Start the provider poller and an independent Novig reader when any direct provider is on. Idempotent; a no-op with every flag off."""
    import novig_quotes
    if not novig_quotes.running() and not any(enabled(pid) for pid in POLLERS):
        return False
    with _LOCK:
        t = _THREAD["t"]
        nt = _THREAD.get("novig")
        if (nt is None or not nt.is_alive()) and novig_quotes.running() and os.getenv("SCOUT_NOVIG_PARALLEL") != "0":
            def run_novig():
                while novig_quotes.running():
                    try:
                        novig_quotes.tick()
                    except Exception:
                        pass
                    time.sleep(5)
            _THREAD["novig"] = threading.Thread(target=run_novig, name="novig-quotes", daemon=True)
            try:
                _THREAD["novig"].start()
            except RuntimeError:
                _THREAD.pop("novig", None)  # use the original serial reader
        if t is not None and t.is_alive():
            return True

        _THREAD["dir"] = data_dir

        def run():
            if enabled("epick"):
                epick_hold.restore(_THREAD["dir"], state("epick"), providers()["epick"]["feed"], time.time())
            _resume_dabble(_THREAD["dir"], time.time())  # before the first potentially slow Sleeper read
            while novig_quotes.running() or any(enabled(pid) for pid in POLLERS):
                if novig_quotes.running() and (_THREAD.get("novig") is None or not _THREAD["novig"].is_alive()):
                    try:
                        novig_quotes.tick()
                    except Exception:
                        pass
                for pid, fn in POLLERS.items():
                    if enabled(pid):
                        poll_one(pid, fn, _THREAD["dir"])
                time.sleep(5)
        _THREAD["t"] = threading.Thread(target=run, name="book-providers", daemon=True)
        _THREAD["t"].start()
    return True


# ----------------------------------------------------------------------------------------------------------- health

def _median(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 1) if xs else None


def health(now=None):
    """One row per configured provider for the admin coverage page. Direct providers report their own poller; sports-service
    providers are filled in by the caller from the NBA / NFL snapshots."""
    now = time.time() if now is None else now
    out = []
    for pid, p in providers().items():
        row = {"id": pid, "label": p["label"], "kind": p["kind"], "flag": p["flag"], "enabled": enabled(pid), "source": p["source"],
               "sports": list(p["sports"])}
        if pid in POLLERS:
            st, feed = state(pid), p["feed"]
            row.update(state="off" if not row["enabled"] else freshness(st, feed, now), last_ok=st["at"], attempt_at=st["attempt_at"],
                       failures=st["failures"], backoff_until=st["backoff_until"] if st["backoff_until"] > now else None,
                       next_poll_in_s=round(max(0.0, st["next_at"] - now), 1) if row["enabled"] else None, last_error=st["last_error"],
                       last_status=st["last_status"], requests=st["requests"], not_modified=st["not_modified"],
                       feed_age_s=round(now - st["at"], 1) if st["at"] else None, offers=len(st["offers"]),
                       by_sport={s: sum(o["sport"] == s for o in st["offers"]) for s in p["sports"]},
                       median_staleness_s=_median([now - o["source_at"] for o in st["offers"] if o.get("source_at")]),
                       skipped=dict(sorted(st["skipped"].items(), key=lambda kv: -kv[1])[:12]),
                       poll_s=feed["poll_s"], stale_after_s=feed["stale_after_s"])
            if row["enabled"] and st["backoff_until"] > now:
                refused = st["last_status"] == 403 or (pid == "dabble" and st["last_status"] in DABBLE_DENIED)
                row["state"] = "refused" if refused else "backoff"
                if st.get("refusal"):                   # what the refusing server said (admin coverage page only)
                    row["refusal"] = st["refusal"]
            if pid == "epick" and row["enabled"]:
                row.update({k: st[k] for k in ("withdrawn", "resumed_at", "resume_error") if st.get(k)})
                if st.get("withdrawn"):
                    row["withdrawn_retry_at"] = st["next_at"]
            if pid == "dabble" and row["enabled"]:
                # Keep the real due time visible even after a refusal expires.
                # A successful discovery changes this to the next scheduled
                # poll. Neither is a price observation.
                if "recovery_lists" in st:
                    row.update(state="starting", note="Discovery succeeded. Waiting for verified fixture details or an empty slate.")
                if st["failures"] and (st.get("probe") or st.get("ramp_step") is not None or "recovery_lists" in st):
                    row["recovery_retry_at"] = max(st["next_at"], st["backoff_until"])
                # A fixture may lock before the next detail poll or while a
                # refusal is on hold. Count only quotes still visible to readers.
                current = offers(pid, now=now)
                row.update(offers=len(current), by_sport={s: sum(o["sport"] == s for o in current) for s in p["sports"]})
                row.update({k: st[k] for k in ("resumed_at", "resume_error", "read_phase", "budget_error") if st.get(k)})
                if st.get("_budget") is not None:          # feeds-noblock-1221: the request budget, as ops reads it
                    b = st["_budget"]
                    row.update(requests_last_hour=b.count_hour(now), requests_per_hour_cap=b.per_hour,
                               requests_per_poll_cap=b.per_poll, probe_pending=bool(st.get("probe")),
                               ramp_step=st.get("ramp_step"), polite=_dabble_polite())
            if row["enabled"] and st.get("extra_status") and pickem_extra.enabled(pid):
                row.update(extra_status=st["extra_status"],
                           extra_rows={s: sum(r["seen"] <= now < r["expires"] for r in rows)
                                       for s, rows in st.get("extra_rows", {}).items()
                                       if pid != "sleeper" or s in sleeper_extra.leagues()})
        elif p.get("source") == "thunderpick":           # tp-props-1: read from the Thunderpick poller, never polled here
            row.update(state="off" if not row["enabled"] else "via Thunderpick poller", stale_after_s=p["feed"]["stale_after_s"],
                       note=p["feed"].get("note"))
        else:
            row.update(state="off" if not row["enabled"] else "via sports service", stale_after_s=p["feed"]["stale_after_s"],
                       note=p["feed"].get("note"))
        out.append(row)
    for pid, b in (config().get("blocked") or {}).items():
        out.append({"id": pid, "label": b["label"], "kind": b.get("kind"), "flag": None, "enabled": False, "source": "none",
                    "sports": [], "state": "blocked", "note": b.get("reason"), "checked_at": b.get("checked_at"), "evidence": b.get("evidence")})
    return out
