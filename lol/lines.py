"""LoL pick'em lines: PrizePicks and Underdog (kills / assists / deaths on Map 1, Maps 1-2, Maps 1-3).

PrizePicks - partner-api.prizepicks.com/projections?league_id=121 (LoL), the same partner API the CS2 receiver reads
             (it answers cloud servers; the app host api.prizepicks.com shows a CAPTCHA and is never used).
Underdog   - api.underdogfantasy.com/v1/over_under_lines?sport_id=LOL (public, no login).
Seen 2026-10-17 (Worlds play-ins, BO5): PrizePicks "MAPS 1-3 Kills" (standard / goblin / demon) and "MAPS 1-3 Kills
(Combo)"; Underdog "Kills on Maps 1+2+3", "Assists on Maps 1+2+3", "Fantasy Points on Maps 1+2+3". In BO3 weeks the
same books post Maps 1-2.

The WHOLE stat name is matched exactly (the CS2 audit C14 rule): "<maps> Kills|Assists|Deaths" only - combos, fantasy
points, "Kills + Assists" and any other stat are not graded. A book's line only sets the threshold a projection is
compared with; it never changes the projection.
"""
import json
import os
import re
import threading
import time
from datetime import datetime, timezone

from . import cache, config, net, teams

PP_URL = "https://partner-api.prizepicks.com/projections"
PP_LEAGUE = 121
PP_HEADERS = {"Origin": "https://app.prizepicks.com", "Referer": "https://app.prizepicks.com/",
              "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/140.0.0.0 Safari/537.36"}
UD_URL = "https://api.underdogfantasy.com/v1/over_under_lines"
UD_HEADERS = {"Origin": "https://underdogfantasy.com", "Referer": "https://underdogfantasy.com/",
              "User-Agent": PP_HEADERS["User-Agent"]}
REFRESH = 2 * 60
PROPS = {"kills": "kills", "kill": "kills", "assists": "assists", "assist": "assists", "deaths": "deaths",
         "death": "deaths"}
SCOPES = {"1": "1", "12": "12", "123": "123"}
_PP_STAT = re.compile(r"^maps?\s+(\d(?:\s*[-+&]\s*\d)*)\s+([a-z]+)$", re.I)
_UD_CODE = re.compile(r"^([a-z]+)_on_maps?_(\d(?:_\d)*)$")
_BOARD = {"at": 0.0, "rows": [], "status": {}}
_LOCK = threading.Lock()          # guards _BOARD only - never held during a network read (feeds-noblock-1221)
_START = threading.Lock()         # makes "not busy -> busy" one step: concurrent readers start ONE load
_BUSY = [False]
# feeds-noblock-1221: the LoL center archive (lol/center/markets.py, the worker process) reads the same Underdog endpoint
# every ~2 min; this board reuses that answer when it is at most SHARE_S old instead of sending its own request.
SHARE_S = float(os.environ.get("LOL_LINES_SHARE_S", str(REFRESH + 30)))
# The center's PrizePicks read adds single_stat=true&game_mode=pickem to the query this board sends; whether both return
# the same Kills / Assists / Deaths rows is not proven by a fixture, so the PrizePicks share is OFF unless
# LOL_LINES_PP_SHARED=1 (then this board reads exactly the center's query and reuses its answer).
PP_SHARED_PARAMS = {"league_id": PP_LEAGUE, "per_page": 1000, "single_stat": "true", "game_mode": "pickem"}


def _noblock():
    """LOL_LINES_NOBLOCK=0 restores the old board(): every reader waits on one reader's network read under _LOCK."""
    return os.environ.get("LOL_LINES_NOBLOCK", "1") != "0"


def _shared(book):
    if book == "underdog":
        return os.environ.get("LOL_LINES_UD_SHARED", "1") != "0"
    return os.environ.get("LOL_LINES_PP_SHARED", "0") == "1"


def _scope(maps):
    """'1-3' / '1+2+3' / '1_2_3' -> '123'; '1-2' -> '12'; '1' -> '1'. Anything else (e.g. 'Map 3') -> None."""
    nums = re.findall(r"\d", maps or "")
    if not nums or nums[0] != "1":
        return None
    if len(nums) == 2 and re.search(r"-", maps or ""):            # a range: 1-2, 1-3
        nums = [str(i) for i in range(int(nums[0]), int(nums[1]) + 1)]
    s = "".join(nums)
    return SCOPES.get(s) if s == "".join(str(i) for i in range(1, len(nums) + 1)) else None


def pp_market(stat):
    """'MAPS 1-2 Kills' -> ('kills', '12'); combos / other stats -> (None, None)."""
    m = _PP_STAT.match(" ".join(str(stat or "").split()))
    if not m:
        return None, None
    prop, scope = PROPS.get(m.group(2).lower()), _scope(m.group(1))
    return (prop, scope) if prop and scope else (None, None)


def _wager_kind(raw):
    """allowed_wager_types -> 'absent' / 'known' / 'unknown' / 'conflicting': the same reading as
    lol.center.markets.wager_kind (written out here - the scout reader imports nothing from the center)."""
    if raw is None:
        return "absent"
    items = [raw] if isinstance(raw, str) else list(raw) if isinstance(raw, (list, tuple)) else None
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
        print(f"[lol scout] PrizePicks line {pid} quarantined ({why}), no side: allowed_wager_types={shown}", flush=True)


def pp_parse(body):
    inc = {(i.get("type"), i.get("id")): i.get("attributes") or {} for i in body.get("included") or []}
    rows = []
    for p in body.get("data") or []:
        a = p.get("attributes") or {}
        if a.get("status") not in (None, "pre_game") or a.get("is_live"):
            continue
        stat = a.get("stat_display_name") or a.get("stat_type")
        prop, scope = pp_market(stat)
        rel = p.get("relationships") or {}
        pl = inc.get(("new_player", ((rel.get("new_player") or {}).get("data") or {}).get("id")), {})
        if not prop or pl.get("combo") or a.get("line_score") is None:
            continue
        ot = a.get("odds_type") or "standard"
        allowed = a.get("allowed_wager_types")
        kind = _wager_kind(allowed)
        if kind in ("unknown", "conflicting"):
            # Codex decision 5 (2026-12-03): a value Scout cannot read has no side it can state on ANY variant -
            # quarantined (counted + logged, no row), as the LoL center, CS2 and sports readers do
            _quarantine_wager(kind, allowed, p.get("id"))
            continue
        if ot in ("standard", "promo"):                     # owner 2026-12-01: the app takes both sides on a standard line
            under = over = True
        elif kind == "absent":
            over, under = True, False                       # More only, the convention for a field the feed did not send
        else:
            toks = {t.strip() for x in ([allowed] if isinstance(allowed, str) else allowed)
                    for t in x.lower().replace(",", "_or_").split("_or_")}
            over, under = "over" in toks, "under" in toks
        opp = re.sub(r"\s+maps?\s*\d(?:\s*[-+&]\s*\d)*\s*$", "", str(a.get("description") or ""), flags=re.I).strip()
        rows.append({"id": f"pp:{p.get('id')}", "book": "prizepicks", "player": pl.get("display_name") or pl.get("name"),
                     "team": pl.get("team"), "opponent": opp or None, "position": pl.get("position"),
                     "start": a.get("start_time"), "prop": prop, "scope": scope, "line": float(a["line_score"]),
                     "odds_type": ot, "over_available": over, "under_available": under,
                     "updated_at": a.get("updated_at"), "stat_label": stat})
    return rows


def ud_parse(body):
    apps = {x["id"]: x for x in body.get("appearances") or []}
    players = {x["id"]: x for x in body.get("players") or []}
    games = {x["id"]: x for x in body.get("games") or []}
    rows = []
    for ln in body.get("over_under_lines") or []:
        if ln.get("status") not in (None, "active"):
            continue
        st = (ln.get("over_under") or {}).get("appearance_stat") or {}
        m = _UD_CODE.match(str(st.get("stat") or "").lower())
        label = str(st.get("display_stat") or "").lower().split()
        prop = PROPS.get(m.group(1)) if m else None
        scope = SCOPES.get(m.group(2).replace("_", "")) if m else None
        if not prop or not scope or not label or PROPS.get(label[0]) != prop:
            continue
        app = apps.get(st.get("appearance_id")) or {}
        pl = players.get(app.get("player_id")) or {}
        g = games.get(app.get("match_id")) or {}
        try:
            value = float(ln.get("stat_value"))
        except (TypeError, ValueError):
            continue
        title = g.get("full_team_names_title") or g.get("title") or ""
        parts = re.split(r"\s+(?:@|vs\.?)\s+", title, maxsplit=1)
        away, home = (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else ("", "")
        team = home if app.get("team_id") == g.get("home_team_id") else away if app.get("team_id") == g.get("away_team_id") else ""
        opp = away if team == home and team else home if team == away and team else ""
        # audit-1215 #48: only a side the app takes counts as offered (a suspended option is not), as in every other UD reader
        opts = {o.get("choice"): o for o in ln.get("options") or []
                if isinstance(o, dict) and o.get("status") in (None, "active")}

        def _f(o, k):
            try:
                return float((o or {}).get(k))
            except (TypeError, ValueError):
                return None
        rows.append({"id": f"ud:{ln.get('id')}", "book": "underdog",
                     "player": " ".join(x for x in (pl.get("first_name"), pl.get("last_name")) if x).strip(),
                     "team": team or None, "opponent": opp or None, "start": g.get("scheduled_at"), "prop": prop,
                     "scope": scope, "line": value, "odds_type": ln.get("line_type") or "balanced",
                     "over_available": "higher" in opts, "under_available": "lower" in opts,
                     "mult_over": _f(opts.get("higher"), "payout_multiplier"),
                     "mult_under": _f(opts.get("lower"), "payout_multiplier"),
                     "price_over": _f(opts.get("higher"), "decimal_price"),
                     "price_under": _f(opts.get("lower"), "decimal_price"),
                     "updated_at": ln.get("updated_at") or (opts.get("higher") or {}).get("updated_at"),
                     "stat_label": st.get("display_stat")})
    return rows


_READ_AT = {}                     # endpoint URL -> when the body last used was read from the provider (a shared one
                                  # can be up to SHARE_S old): shown per book as status[book]["read_at"]


def _get(url, params, headers, share):
    """The body of one GET (bytes). share: through the web service's shared results (feedgate), so a fresh answer of
    the same endpoint + params from the LoL center is reused (no request); FEEDGATE / FEEDGATE_SHARE=0: a plain read."""
    def send():
        return net.get(url, params=params, headers=headers).content
    if share:
        try:
            import feedgate
        except ImportError:                    # pragma: no cover - the package ships with the app
            feedgate = None
        if feedgate is not None and feedgate.share_enabled():
            body, at, _reused = feedgate.gate("web").shared(feedgate.key(url, params), SHARE_S, send)
            _READ_AT[url] = at
            return body
    _READ_AT[url] = time.time()
    return send()


def _pp_read_all(params, share):
    body = json.loads(_get(PP_URL, params, PP_HEADERS, share))
    if not isinstance(body, dict) or not (body.get("links") or {}).get("next"):
        return body
    # Follow only an explicit continuation, using the fixed provider URL and the
    # same shared request gate. A partial read must not replace a complete one.
    oldest = _READ_AT.get(PP_URL)
    data, inc = {}, {}
    for page in range(1, 6):
        if page > 1:
            body = json.loads(_get(PP_URL, {**params, "page": page}, PP_HEADERS, share))
            if oldest is not None:
                oldest = min(oldest, _READ_AT.get(PP_URL, oldest))
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise ValueError("invalid PrizePicks page")
        before = len(data)
        for batch, dest in ((body["data"], data), (body.get("included") or [], inc)):
            for row in batch:
                key = (row["type"], str(row["id"]))
                if dest.setdefault(key, row) != row:
                    raise ValueError("PrizePicks changed during pagination")
        if not (body.get("links") or {}).get("next"):
            if oldest is not None:
                _READ_AT[PP_URL] = oldest
            return dict(body, data=list(data.values()), included=list(inc.values()))
        if before == len(data):
            break
    raise ValueError("incomplete PrizePicks pages")


def _read(book):
    if book == "prizepicks":
        share = _shared(book)
        params = PP_SHARED_PARAMS if share else {"league_id": PP_LEAGUE, "per_page": 1000}
        return pp_parse(_pp_read_all(params, share))
    return ud_parse(json.loads(_get(UD_URL, {"sport_id": "LOL"}, UD_HEADERS, _shared(book))))


def _load():
    """Read both books (network OUTSIDE _LOCK) and swap the board in one step."""
    rows, status = [], {}
    with _LOCK:
        last = list(_BOARD["rows"])
    for book in ("prizepicks", "underdog"):
        try:
            got = _read(book)
            status[book] = {"ok": True, "lines": len(got), "error": None,
                            "read_at": _READ_AT.get(PP_URL if book == "prizepicks" else UD_URL)}
            archive(book, got)
        except Exception as e:          # noqa: BLE001 - one book down never hides the other
            got = [r for r in last if r["book"] == book]
            status[book] = {"ok": False, "lines": len(got), "error": f"{type(e).__name__}: {e}"[:200]}
            if getattr(e, "held", False):
                status[book]["held"] = True     # the shared gate sent nothing (hold / budget / pace)
        rows += got
    with _LOCK:
        any_ok = any(v.get("ok") for v in status.values())
        at = time.time() if any_ok else _BOARD["at"]
        _BOARD["retry_at"] = 0 if any_ok else time.time() + 15
        _BOARD.update(at=at, rows=rows, status=status)
        return dict(_BOARD)


def _load_bg():
    try:
        _load()
    finally:
        _BUSY[0] = False


def board(refresh=False):
    """Both books' current LoL lines: {"at", "rows", "status": {book: {ok, lines, error}}}. Re-read every REFRESH s;
    a book that fails keeps its last rows (status says so). Every read is archived (archive()).
    feeds-noblock-1221: a reader never waits on another reader's network read. A stale board is returned at once while
    ONE background load runs; only the very first read of the process (nothing to show yet) or refresh=True (CLI,
    tests) loads in the caller's own thread - and even then no other reader waits for it."""
    if not _noblock():
        return _board_locked(refresh)
    now = time.time()
    with _LOCK:
        snap = dict(_BOARD)
    if not refresh and (now < snap.get("retry_at", 0) or (snap["at"] and now - snap["at"] < REFRESH)):
        return snap
    with _START:
        start = not _BUSY[0]
        if start:
            _BUSY[0] = True
    if start:
        if refresh or not snap["at"]:
            try:
                return _load()
            finally:
                _BUSY[0] = False
        try:
            threading.Thread(target=_load_bg, daemon=True, name="lol-lines").start()
        except Exception:                      # noqa: BLE001 - no thread: show the last board, try again next call
            _BUSY[0] = False
    with _LOCK:
        return dict(_BOARD)


def _board_locked(refresh=False):
    """The board before feeds-noblock-1221 (LOL_LINES_NOBLOCK=0): the network read runs under _LOCK."""
    with _LOCK:
        if not refresh and _BOARD["rows"] and time.time() - _BOARD["at"] < REFRESH:
            return dict(_BOARD)
        rows, status = [], {}
        for book in ("prizepicks", "underdog"):
            try:
                got = _read(book)
                status[book] = {"ok": True, "lines": len(got), "error": None}
                archive(book, got)
            except Exception as e:          # noqa: BLE001 - one book down never hides the other
                got = [r for r in _BOARD["rows"] if r["book"] == book]
                status[book] = {"ok": False, "lines": len(got), "error": f"{type(e).__name__}: {e}"[:200]}
            rows += got
        _BOARD.update(at=time.time(), rows=rows, status=status)
        return dict(_BOARD)


def archive(book, rows, now=None):
    """Keep every line ever observed: a new line, a moved line (or changed type / sides) and a removed line each add a
    row to <LOL_DATA_DIR>/lines_archive.jsonl - so the model can later be checked against the lines that were really
    offered (the CS2 real-line studies needed exactly this). Never fatal."""
    now = now or datetime.now(timezone.utc).isoformat(timespec="seconds")
    last = cache.get("lines_last", book) or {}
    cur = {r["id"]: [r["line"], r["odds_type"], r["over_available"], r["under_available"], r.get("mult_over"),
                     r.get("mult_under"), r.get("price_over"), r.get("price_under")] for r in rows}   # a payout move too
    events = []
    for r in rows:
        if last.get(r["id"]) != cur[r["id"]]:
            events.append(dict(r, event="new" if r["id"] not in last else "moved", seen_at=now,
                               prev_line=(last.get(r["id"]) or [None])[0]))
    events += [{"id": i, "book": book, "event": "removed", "seen_at": now, "prev_line": v[0]}
               for i, v in last.items() if i not in cur]
    if not events:
        return 0
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.DATA_DIR / "lines_archive.jsonl", "a", encoding="utf-8") as f:
            for e in events:
                f.write(json.dumps(e, separators=(",", ":")) + "\n")
        cache.put("lines_last", book, cur)
    except OSError:
        return 0
    return len(events)


def lines_for(player, team=None, code=None, rows=None):
    """Every line on the board for this player (exact name; when both sides name a team it must be his team - by name,
    alias or his team's code: PrizePicks lists abbreviations)."""
    rows = rows if rows is not None else board()["rows"]
    key = teams.norm(player)
    return [r for r in rows if teams.norm(r.get("player")) == key
            and (not team or not r.get("team") or teams.matches(r["team"], team, code))]
