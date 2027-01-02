"""Research workspace, NBA and NFL: the sports board, research, checks, settlement and results, read over HTTP from the sports API.

This module never imports sports (sports/tests/test_sports_isolation.py). Every read goes through server.py's one sports hook,
Handler._sports_route, with a stand-in for the request: in proxy and inprocess modes the hook answers the read itself; in the
default service mode it answers not_here and names the sports service, and the read goes there with a token minted by the same
hook. The token stays in this process: it is never logged and never reaches a page.

Letters, chances and leans come from the published sports row. Held rows stay held; released research letters carry no
staking recommendation. This adapter never upgrades the model's validation status or derives a letter from a probability.

For 700 members: one snapshot per league every BOARD_TTL s, single flight, revalidated by ETag so an unchanged board costs one
small request per part and no parse. A live pick check is shared per exact leg for CHECK_TTL s behind CHECK_SLOTS. The index keeps
each record as bytes: at most MAX_RECORDS records per league are held, every PrizePicks / Underdog line among them (_select: over
the limit only the least useful sportsbook / exchange rows are left out, counted on the board, never in feed order)."""
from history_point import derived_forecast, period_forecast
from offer_contracts.projection_hold import initial_reason, original_side_reason
import board_parity
import quote_identity
import research_trends
import supplemental_books
import payout_modifiers
import card_grade_inputs
import line_usual
import offer_sides
import units_all
import contextvars
import gzip
import hashlib
import workspace_h2h
from game_day import game_day
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse

LEAGUES = ("nba", "nfl")
PICKEM = ("underdog", "prizepicks")
LABEL = {"underdog": "Underdog", "prizepicks": "PrizePicks"}
BOOK_LABEL = {"fanduel": "FanDuel", "betrivers": "BetRivers", "kalshi": "Kalshi", "polymarket": "Polymarket", "pinnacle": "Pinnacle", "draftkings": "DraftKings",
              "betmgm": "BetMGM", "caesars": "Caesars", "bovada": "Bovada", "unibet_au": "Unibet (AU)", "pointsbet_au": "PointsBet (AU)", "fanatics": "Fanatics", "espnbet": "ESPN BET", "hardrockbet": "Hard Rock", "bet365": "bet365"}
PERIOD = {"full_game": "Full game", "1h": "First half", "2h": "Second half", "1q": "First quarter",
          "first_half": "First half", "second_half": "Second half", "q1": "First quarter", "q2": "Second quarter",
          "q3": "Third quarter", "q4": "Fourth quarter"}        # sports scopes (contracts SCOPES) + the older short keys
ORDINARY_V = {None, "", "standard", "balanced", "main", "ladder_rung"}


def line_type_of(q):
    """The line's real type for members (audit 2026-11-05 S1/S2): 'standard' only for an ordinary line that lists
    both sides; an Underdog higher-only line is 'over only', never Standard; goblin / demon / alternate as named."""
    v, o = q.get("v"), q.get("o") or [1, 1]
    if v == "ladder_rung" and q.get("p") not in PICKEM:
        return "alternate"
    if v == "one_sided" or (v in ORDINARY_V and q.get("p") == "underdog" and len(o) == 2 and o[0] != o[1]):
        return "over only" if o and o[0] else "under only"
    return "standard" if v in ORDINARY_V else str(v).replace("_", " ")


def one_sided_label(q):
    """Owner 2026-11-06 (sports cap-2): "Over only" / "Under only" for a STORED one-sided line (variant one_sided), else
    None. Such a line is shown with its line and price and never graded, staked, put on a slip or tracked. A two-sided
    line whose other side is suspended right now keeps its grading (its type is the stored variant)."""
    if q.get("v") != "one_sided":
        return None
    o = q.get("o") or [0, 0]
    return "Over only" if o and o[0] else "Under only"


def full_game_key(k):
    return ((k or "").rsplit("|", 1)[-1] or "full_game") == "full_game"
HOLD_LABEL = "Model estimate"     # sweep-1212: the approved owner wording (was "Research estimate"; old receipts are reworded where printed)
# ua-1 (owner 2026-11-30 "Every prop, Leans 0.5U"): a lettered line, and a side with no letter yet, carries the grade's stake. Display
# only: the sports forecast's own stake (in its content hash) stays 0 and Auto-build keeps gating on the letter.
UA_REASON = "Stake from the grade: " + units_all.SPORTS_TABLE_TEXT + "."
N4_STAKE_TEXT = "No stake: the market prices this side at least as high."     # = sports/board_view.N4_STAKE_TEXT
PB_STAKE_TEXT = "No stake: this side's grade holds only when pushes are excluded."     # = board_view.PB_STAKE_TEXT
# pb-2 (= sports/board_view PBASIS_* / CHANCE_EXCL_LABEL, Codex decision 2026-12-03 A): every record states its probability
# basis (record["scout"]["chance_basis"]); an "excl_push" record (NBA whole line, the server's x.pbasis) also carries
# record["scout"]["shown"] = {basis, label, p_side, p_over, p_under, p_push}: the chances every surface PRINTS (conditional on
# no push), the push chance beside them. scout.p_side / p_over / p_under / p_push stay the RAW unconditional chances that EV,
# payout and break-even code reads with its platform push rule (gradecore/parity no_push, the hub's break-even gap).
PBASIS_EXCL, PBASIS_INCL, CHANCE_EXCL_LABEL = "excl_push", "incl_push", "Chance excluding pushes"
# record["scout"]["no_stake"] (present only when set): "no_edge" (n4s-1, x.pe False) or "push_basis" (pb-1, x.pb) - the
# one key the stake, the card ("Behind the grade"), the hub sort tier and Auto-build (slip_quality) read
# ga-1 (gradecore/open_grades, owner 2026-12-21 "grade any prop", LETTERS ONLY): a letter a closed gate held or demoted before
# (sports x.ga) shows with its chance at 0U and is never an Auto-build leg, POTD or staked pick. = web/sports/table.js
GA_STAKE_TEXT = "No stake on this grade."
NO_STAKE_TEXT = {"no_edge": N4_STAKE_TEXT, "push_basis": PB_STAKE_TEXT, "grade_only": GA_STAKE_TEXT}


def _env_on(name):
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "off", "no")


def ga_row_flags_on():
    """ga-guards-1221 (default on; rollback SCOUT_GA_ROW_FLAGS=0): an NBA / NFL ga row carries slip_ok False + research_only True
    as the new-sport (NHL / CBB) ga rows do (workspace_newsports._record), plus manual_track True: the member's own tracking of the
    line stays open exactly as #499 left it (check_leg: no stake, no EV); every automated path refuses it."""
    return _env_on("SCOUT_GA_ROW_FLAGS")


def ga_units0_on():
    """ga-guards-1221 (default on; rollback SCOUT_GA_UNITS0=0): a ga row's displayed units read 0, never null (a letter on a side
    the app does not offer kept units None). Display / record layer only: receipts and the pick log are never rewritten."""
    return _env_on("SCOUT_GA_UNITS0")


def ga_auto_refuse_on():
    """ga-guards-1221 (default on; rollback SCOUT_GA_AUTO_REFUSE=0): check_leg(automated=True) refuses a ga leg."""
    return _env_on("SCOUT_GA_AUTO_REFUSE")


GA_AUTO_TEXT = "Model grade only. This line is excluded from slips."     # = web/upgrade.js addRefusal


def _ga_x(x):
    """The index row is a ga letter: its own x.ga mark (set from scout.ga whenever the record has one), or the record it carries."""
    if x.get("ga"):
        return True
    rec = x.get("rec")
    if isinstance(rec, str):
        try:
            rec = json.loads(rec)
        except ValueError:
            rec = None
    sc = (rec or {}).get("scout") or {} if isinstance(rec, dict) else {}
    return bool(sc.get("ga") or sc.get("no_stake") == "grade_only")


def ga_guard_record(rec):
    """ga-guards-1221 on a record marked scout.ga. Grade, side, chances, read_rev and the offer revision are untouched."""
    s = rec["scout"]
    if ga_units0_on():
        if s.get("units") is None:
            s["units"] = 0
        if s.get("units_model") is None:
            s["units_model"] = 0
    if ga_row_flags_on():
        rec.update(slip_ok=False, research_only=True, manual_track=True)
    return rec
# qa-boards-1210 (boards-6): cf-1 rows (the stat has no fitted calibration; x.cr) - why the stake is 0, in members' words
CF1_STAKE_TEXT = "No stake: this stat's chances have no fitted calibration, so no stake is drawn from them."
HOLD_DETAIL = "{LG} grades are switched off."     # only under the owner's kill switch SPORTS_CONTAIN_<LG>=1 (ct-1b)
SERVICE_USER = "workspace-reader"       # the hook's member for reads no one member owns: shared boards, settled results
BOARD_TTL, CHECK_TTL, PLAYER_TTL, RESULTS_TTL = 20, 5, 120, 300
HISTORY_TTL = 600                       # bandwidth 2026-11-13: a player's game log changes only when a game ends; /api/sports/history was
                                        # re-read every 120 s per player by every book board build (96k reads, 716 MB a day)
INTERNAL_RETRY_S = 300                  # the private-network address refused a connection: the public URL for this long
CALL_TIMEOUT, CHECK_TIMEOUT = 5.0, 3.0
RESP_MAX = 16 * 1024 * 1024
MAX_RECORDS = 7000                      # boardfix-1130: was 6000 (a 6,524-quote slate lost 129 pick'em lines); measured on that slate's
                                        # parts: snapshot held 41.7 MB vs 43.4 MB before (book rows now shared per market line), build
                                        # peak 96.7 vs 95.6 MB, body 10.8 MB / 533 KB gzip vs 10.1 MB / 503 KB
PICKEM_MAX = MAX_RECORDS                 # PrizePicks / Underdog rows: all of them up to this (a slate lists ~1,100), so a board never holds
                                        # more than MAX_RECORDS rows; past it (never seen) the latest starts leave, counted
STALE_S = 30 * 60                       # the board's own build older than this: lines are shown with their time, nothing is tracked
CHECK_SLOTS, PLAYER_SLOTS = 6, 3
SETTLE_LEGS = 8                         # sports/slips/validate MAX_LEGS: one settle read per this many legs
SETTLE_PAGE = 120                       # legs the store hands over per tier per pass; two tiers read at most SETTLE_CALLS
SETTLE_CALLS = 32
BREAK_S = 3.0                           # each failed board/part is paused independently
RESEARCH_MAX_GAMES = 30
_PID_RE = re.compile(r"^(nba|nfl):player:[a-z]+:[A-Za-z0-9._-]{1,40}$")
_REV_RE = re.compile(r":r\d+:[0-9a-f]+$")
_CHECK = threading.BoundedSemaphore(CHECK_SLOTS)
_PLAYER = threading.BoundedSemaphore(PLAYER_SLOTS)
_TOKEN = {"token": None, "exp": 0.0, "base": None}
_TOKEN_LOCK = threading.Lock()
_BREAK = {"until": 0.0}
# A timed-out optional panel or empty cold board cannot trip every other
# sport on sign-in. Only bounded, known keys are allowed into this map.
_BOARD_BREAK = {
    # A failed member research read cannot answer whether a different slip
    # can be tracked. Keep real validation outages on their own cooldown.
    # NBA/NFL use one shared endpoint. No per-pick keys or payloads here.
    ("/api/sports/picks/check", "", ""): {"until": 0.0},
    **{("/api/sports/newsports/validate", sport, ""): {"until": 0.0}
       for sport in ("mlb", "nhl", "wnba", "cfb", "cbb", "cod", "valorant")},
    **{("/api/sports/board", league, part): {"until": 0.0}
       for league in LEAGUES for part in ("primary", "more", "view", "inventory", "prices")},
    **{("/api/sports/expansion/board", sport, part): {"until": 0.0}
       for sport in ("soccer", "tennis") for part in ("", "research")},
    **{("/api/sports/newsports/board", sport, ""): {"until": 0.0}
       for sport in ("mlb", "nhl", "wnba", "cfb", "cbb", "cod", "valorant")},
    # The optional directory refresh must not stall a player file or slip
    # validation if a sports worker times out while loading its saved index.
    **{("/api/sports/research-catalog", sport, ""): {"until": 0.0}
       for sport in ("nba", "nfl", "soccer", "tennis", "mlb", "nhl", "wnba", "cfb", "cbb", "cod", "valorant")},
    # B5 loads stored revisions only after a card is visible. A cold or slow
    # archive must not block the player's current line or a live slip check.
    **{("/api/sports/archive", league, ""): {"until": 0.0} for league in LEAGUES},
}


def _hold(path, query):
    q = query or {}
    if path == "/api/sports/picks/check":
        key = (path, "", "")
    elif path == "/api/sports/board":
        key = (path, q.get("league"), q.get("part", "primary"))
    elif path == "/api/sports/archive":
        key = (path, q.get("league"), "")
    elif path == "/api/sports/expansion/board" and q.get("research") == "1":
        key = (path, q.get("sport"), "research")
    else:
        key = (path, q.get("sport"), "")
    return _BOARD_BREAK.get(key, _BREAK) if all(isinstance(v, str) for v in key) else _BREAK


def _prop(query):
    return tuple(str((query or {}).get(k) or "") for k in ("event", "player", "stat", "scope"))


def _failed(path, query):
    """A read timed out or got a 5xx: its endpoint waits BREAK_S. speed-02: one slow line history (/api/sports/archive) pauses
    that prop alone; when a second, different prop fails with no answer in between, the service is the slow part and the
    league's histories pause together. One remembered prop per league, so a crowd on many props never grows this."""
    hold, until = _hold(path, query), time.time() + BREAK_S
    if path == "/api/sports/archive" and hold is not _BREAK and hold.get("streak") in (None, _prop(query)):
        hold.update(streak=_prop(query), prop=_prop(query), prop_until=until)
    else:
        hold["until"] = until


def _waiting(path, query):
    hold, now = _hold(path, query), time.time()
    return now < hold["until"] or (now < hold.get("prop_until", 0.0) and hold.get("prop") == _prop(query))


SLOW_HOLD_S = 30                        # two slow answers in a row: no second try for this long (never double the load on a slow service)
_INTERNAL = {"down_until": 0.0, "slow_until": 0.0, "slow": 0, "fallbacks": 0, "ok": 0, "public": 0, "last_ok_at": None, "last_error": None, "last_error_at": None}
_BOARD_READS = frozenset(("/api/sports/board", "/api/sports/expansion/board", "/api/sports/newsports/board"))
_RECOVERY_LOCK = threading.Lock()
_RECOVERY = {"after": 0.0, "busy": False, "blocked": False, "epoch": 0}


def internal_base():
    """Bandwidth 2026-11-13: on Render the sports service is reached over the private network (Connect -> Internal:
    scout-sports-api:10000), which Render does not bill as bandwidth; through the public URL every server-to-server read was
    billed twice (the sports service's HTTP egress and this service's outbound). SPORTS_API_INTERNAL=0 turns it off; a URL
    there is used as written. Off Render (no RENDER env): '' - the public base as before."""
    v = (os.environ.get("SPORTS_API_INTERNAL") or "").strip()
    if v.lower() in ("0", "off", "false", "no"):
        return ""
    if v:
        return v.rstrip("/")
    return "http://scout-sports-api:10000" if os.environ.get("RENDER") else ""
_NOT_MODIFIED = object()


def same_on():
    """boards-1223 (SCOUT_BOARD_SAME, default on; "0" = every read in full, as before): the soccer / tennis and new-sport boards ask the
    sports service with the ETag they hold and keep their board while the document is the same."""
    return os.environ.get("SCOUT_BOARD_SAME", "1").strip().lower() not in ("0", "false", "off", "no")


def _empty():
    return {"at": 0.0, "body": None, "index": {}, "props": {}, "feeds": {}, "etags": {}, "as_of": None, "gen": 0, "injuries": {}, "av_events": {}}


_SNAP = {lg: _empty() for lg in LEAGUES}


def reset():
    """Tests: forget every board and the token."""
    for lg in LEAGUES:
        _SNAP[lg] = _empty()
    import workspace_listings
    workspace_listings.LIVE.clear()
    import workspace_ready
    workspace_ready.reset()
    _MOVES.clear()
    with _SETTLED_LOCK:
        _SETTLED_MOVES.clear()
    _TOKEN.update(token=None, exp=0.0, base=None)
    _BREAK["until"] = 0.0
    for hold in _BOARD_BREAK.values():
        hold.clear()
        hold["until"] = 0.0
    _INTERNAL.update(down_until=0.0, slow_until=0.0, slow=0, fallbacks=0, ok=0, public=0, last_ok_at=None, last_error=None, last_error_at=None)
    _RECOVERY.update(after=0.0, busy=False, blocked=False, epoch=0)


class Down(Exception):
    """The sports API did not answer usefully. Nobody is told a result: the caller keeps what it has and says so."""


# ---------------------------------------------------------------------------------------------------------------- the hook

class _Hook:
    """The parts of a request Handler._sports_route reads. allowed() is true because the workspace already passed its member."""
    headers = {}

    def __init__(self):
        self.out = None

    def member(self):
        return {"user": SERVICE_USER}

    def allowed(self):
        return True

    def authed(self, token):
        return False

    def send(self, code, body=b"", ctype="application/json", headers=None):
        self.out = (code, body, ctype, headers or {})


class _AdminHook(_Hook):
    """The owner's own server-to-server read (workspace_api grade-review, owner audit 2026-11-06 T8): the hook mints an st1
    token of role admin, which the sports service requires on /api/sports/admin/*. Used only on an owner-only route."""

    def member(self):
        return {"user": "owner-grade-review"}

    def authed(self, token):
        return True


def admin_token(srv):
    """A short-lived st1 admin token minted by server.py's one sports hook (never cached, never logged), or None when the
    hook cannot mint one (SPORTS_TOKEN_SECRET not set, sports down). Call ONLY after the owner check."""
    hk = _AdminHook()
    try:
        srv.Handler._sports_route(hk, urlparse("/api/sports/token"), {})
    except Exception:                               # noqa: BLE001 - the caller says the report is unavailable
        return None
    if hk.out is None or hk.out[0] != 200:
        return None
    tok = (_json(hk.out[1]) or {}).get("token")
    return tok if isinstance(tok, str) and tok.startswith("st1.") else None


def _hook(srv, path, query=None):
    qs = urlencode(query or {})
    hk = _Hook()
    srv.Handler._sports_route(hk, urlparse(path + ("?" + qs if qs else "")), dict(query or {}))
    if hk.out is None:
        raise Down("no answer")
    return hk.out


def _json(body):
    if isinstance(body, (bytes, bytearray)):
        try:
            return json.loads(body)
        except (ValueError, UnicodeDecodeError):
            return None
    return body


def _token(srv):
    now = time.time()
    if _TOKEN["token"] and _TOKEN["exp"] - 60 > now:
        return _TOKEN["token"], _TOKEN["base"]
    with _TOKEN_LOCK:
        if _TOKEN["token"] and _TOKEN["exp"] - 60 > now:
            return _TOKEN["token"], _TOKEN["base"]
        st, body, _, _ = _hook(srv, "/api/sports/token")
        doc = _json(body) or {}
        if st != 200 or not doc.get("token"):
            raise Down(f"token {st}")
        _TOKEN.update(token=doc["token"], exp=float(doc.get("exp") or 0), base=(doc.get("api_base") or "").rstrip("/"))
    return _TOKEN["token"], _TOKEN["base"]


def _open(url, head, timeout):
    return urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=timeout)


def _fallback_board(ib, base, path_q, head, timeout):
    """After both connections failed, spend one normal board GET on private recovery.

    No timer, retry or extra request. The public hold still expires on its original
    schedule. Concurrent reads keep using public while this one is in flight.
    """
    with _RECOVERY_LOCK:
        epoch, after = _RECOVERY["epoch"], _RECOVERY["after"]
        gate = _INTERNAL["down_until"]
        early = after and after <= time.time() < gate and not _RECOVERY["busy"] and not _RECOVERY["blocked"]
        if early:
            _RECOVERY["busy"] = True
        else:
            _INTERNAL["public"] += 1
    reached = gateway_down = blocked = False
    try:
        reply = _open((ib if early else base) + path_q, head, timeout)
        if early and getattr(reply, "status", None) == 200:
            kind = reply.headers.get("Content-Type", "").partition(";")[0].strip().lower()
            reached = kind == "application/json"
        return reply
    except urllib.error.HTTPError as e:
        headers = e.headers or {}
        kind = headers.get("Content-Type", "").partition(";")[0].strip().lower()
        blocked = e.code in (401, 403, 429, 451) or headers.get("Retry-After") is not None
        gateway_down = e.code == 502 and kind in ("", "text/plain", "text/html") and not blocked
        reached = e.code == 304 and bool(head.get("If-None-Match"))
        raise
    except (urllib.error.URLError, ConnectionError) as e:
        gateway_down = isinstance(getattr(e, "reason", e), (ConnectionRefusedError, ConnectionResetError))
        raise
    finally:
        with _RECOVERY_LOCK:
            if early:
                _RECOVERY["busy"] = False
            if blocked and gate == _INTERNAL["down_until"]:
                _RECOVERY.update(blocked=True, after=0.0, epoch=_RECOVERY["epoch"] + 1)
            if epoch == _RECOVERY["epoch"]:
                # Ignore late answers from an older outage. A working public
                # route, auth/limit response or app failure cancels an early turn.
                if early or not gateway_down:
                    _RECOVERY.update(after=0.0, epoch=epoch + 1)
                    if early and reached:
                        _INTERNAL.update(down_until=0.0, last_ok_at=time.time(), ok=_INTERNAL["ok"] + 1)
                elif not _RECOVERY["after"] and not _RECOVERY["blocked"]:
                    _RECOVERY["after"] = time.time() + 10.0


def _open_routed(base, path_q, head, timeout):
    """The private-network address first (when on), else / after a refused connection the public base. Only a failure to
    connect falls back (5 min unless public boards are also unreachable). An HTTP answer from the private service stands.
    bugfix-1216: urllib wraps a failed connection in URLError, so a bare TimeoutError means the service took the request and was
    slow to answer. That is no broken network: one more private try, the route stays private. Before, each slow answer sent
    every read over the public URL, billed as bandwidth, for 5 minutes (live Dec 16: 27k public reads against 12k private)."""
    ib = internal_base()
    if ib and time.time() >= _INTERNAL["down_until"]:
        try:
            try:
                r = _open(ib + path_q, head, timeout)
            except TimeoutError:
                _INTERNAL["slow"] += 1
                if time.time() < _INTERNAL["slow_until"]:
                    raise
                try:
                    r = _open(ib + path_q, head, timeout)
                except TimeoutError:
                    _INTERNAL["slow_until"] = time.time() + SLOW_HOLD_S
                    raise
        except TimeoutError:
            raise                                   # slow, not refused: this read failed (_service pauses its board), the route stands
        except urllib.error.HTTPError:
            _INTERNAL["ok"] += 1                    # the service answered over the private network (a 304 / 4xx is its answer)
            _INTERNAL["last_ok_at"] = time.time()
            raise
        except (urllib.error.URLError, OSError, ValueError) as e:
            now = time.time()
            with _RECOVERY_LOCK:
                _RECOVERY.update(after=0.0, blocked=False, epoch=_RECOVERY["epoch"] + 1)
                _INTERNAL.update(down_until=now + INTERNAL_RETRY_S, fallbacks=_INTERNAL["fallbacks"] + 1, last_error_at=now,
                                 last_error=f"{type(e).__name__}: {str(e)[:120]}")
            sys.stderr.write(f"  sports private network failed ({_INTERNAL['last_error']}); public URL for {INTERNAL_RETRY_S} s\n")
        else:
            _INTERNAL["ok"] += 1
            _INTERNAL["last_ok_at"] = time.time()
            return r
    if ib:
        if path_q.partition("?")[0] in _BOARD_READS:
            return _fallback_board(ib, base, path_q, head, timeout)
        _INTERNAL["public"] += 1
    return _open(base + path_q, head, timeout)


def transport_status(now=None):
    """/health: how server-to-server sports reads travel. state ok = private network answering; warn = the private address
    failed and no private read has succeeded since (reads are on the public URL, billed as bandwidth); off = not on Render or
    SPORTS_API_INTERNAL=0; idle = no read yet."""
    now = time.time() if now is None else now
    ib = internal_base()
    ok_at, err_at = _INTERNAL["last_ok_at"], _INTERNAL["last_error_at"]
    if not ib:
        state = "off"
    elif err_at and (not ok_at or ok_at < err_at):
        state = "warn"
    elif ok_at:
        state = "ok"
    else:
        state = "idle"
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None
    mode = "off" if not ib else "public" if _INTERNAL["down_until"] > now else "private"
    return {"state": state, "mode": mode, "internal": ib or None, "internal_ok": _INTERNAL["ok"], "public_reads": _INTERNAL["public"],
            "slow_answers": _INTERNAL["slow"],
            "public_fallback": _INTERNAL["fallbacks"], "fallbacks": _INTERNAL["fallbacks"], "last_ok_at": iso(ok_at), "last_error": _INTERNAL["last_error"],
            "last_error_at": iso(err_at), "public_until": iso(_INTERNAL["down_until"]) if _INTERNAL["down_until"] > now else None}


_KALSHI_FEED = {"key": False}


def _kalshi_said(path, headers):
    """A board answer of the sports service says whether it has Kalshi's key (X-Kalshi-Feed). No request is made to find out."""
    if path == "/api/sports/board":
        _KALSHI_FEED["key"] = bool(headers and headers.get("X-Kalshi-Feed") == "1")


def kalshi_live(srv):
    """Kalshi's live prices from the sports service (book_providers.KALSHI_LIVE), or None without a request while it has no key."""
    return call(srv, "/api/sports/kalshi/live")[0] if _KALSHI_FEED["key"] else None


def _service(srv, path, query, etag, timeout):
    tok, base = _token(srv)
    if not base:
        raise Down("no sports service")
    path_q = path + ("?" + urlencode(query) if query else "")
    head = {"Authorization": f"Bearer {tok}", "Accept": "application/json", "Accept-Encoding": "gzip"}
    if etag:
        head["If-None-Match"] = etag
    try:
        import background_turn
        with background_turn.wait_turn():
            with _open_routed(base, path_q, head, timeout) as r:
                raw = r.read(RESP_MAX + 1)
                hdrs = r.headers
        if len(raw) > RESP_MAX:
            raise Down("response over the cap")
        if hdrs.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        if path == "/api/sports/archive":
            _hold(path, query).pop("streak", None)            # it answers: the failures were not in a row
        _kalshi_said(path, hdrs)
        return 200, raw, hdrs.get("ETag")
    except urllib.error.HTTPError as e:
        if e.code == 304:
            _kalshi_said(path, e.headers)
            return 304, None, etag
        if e.code in (401, 403):                # a token refused now: the next read mints a new one
            _TOKEN.update(token=None, exp=0.0)
        if e.code >= 500:
            _failed(path, query)
        return e.code, e.read(65536), None
    except (urllib.error.URLError, OSError, ValueError, EOFError) as e:
        _failed(path, query)
        raise Down(type(e).__name__) from None


def call(srv, path, query=None, etag=None, timeout=CALL_TIMEOUT):
    """One GET on the sports API. -> the parsed answer, or _NOT_MODIFIED with an etag. Anything but a 200 raises Down, naming it."""
    if _waiting(path, query):
        raise Down("waiting after a failure")
    try:
        st, body, _, hdrs = _hook(srv, path, query)
    except Down:
        raise
    except Exception as e:                      # the hook itself failing is that one sports read failing
        raise Down(type(e).__name__) from None
    got = None
    if st == 200:
        _kalshi_said(path, hdrs)
    if st == 404 and (_json(body) or {}).get("error") == "not_here":
        st, body, got = _service(srv, path, query, etag, timeout)
        if st == 304:
            return _NOT_MODIFIED, etag
    if st != 200:
        raise Down(f"{path} {st}")
    doc = _json(body)
    if doc is None:
        raise Down("not json")
    return doc, got or hdrs.get("ETag")


def on(h, q, owner):
    """May this member see NBA and NFL here: the same answer the sports token route gives them. With the flags off, sports is
    never imported, and an owner's admin token is one more way in only when sports is switched on at all."""
    import os
    if h._sports_on("/api/sports/token", q):
        return True
    live = any(os.environ.get(k, "").strip().lower() in ("1", "true", "yes", "on", "owner") for k in ("SPORTS_UI", "SPORTS_API"))
    return bool(live and owner)


# ---------------------------------------------------------------------------------------------------------------- rows

def offer_id(record_id, platform):
    x = str(record_id or "")
    if x.startswith("offer:"):
        x = x[len("offer:"):]
    if x.startswith(platform + ":"):
        x = x[len(platform) + 1:]
    return _REV_RE.sub("", x)


def row_id_of(platform, record_id):
    """The board row id of one feed offer (offer:<platform>:<id>[:r<rev>] -> s-<24 hex>): stable across revisions."""
    return "s-" + hashlib.sha256(f"{platform}|{offer_id(record_id, platform)}".encode()).hexdigest()[:24]


def book_label(p):
    return LABEL.get(p) or BOOK_LABEL.get(str(p).split(":")[-1]) or str(p).split(":")[-1].title()


BOOK_SHORT = {"fanduel": "FD", "betrivers": "BR", "kalshi": "KA", "polymarket": "PM", "pinnacle": "PN", "draftkings": "DK", "betmgm": "MG", "caesars": "CZ", "bovada": "BV", "fanatics": "FN", "espnbet": "EB",
              "hardrockbet": "HR", "bet365": "36", "unibet_au": "UA", "pointsbet_au": "PA"}


def book_short(p):
    return BOOK_SHORT.get(str(p).split(":")[-1]) or book_label(p)[:2].upper()


def _kind(p):
    return "multiplier" if p == "underdog" else "modifier" if p == "prizepicks" else "decimal"


def _nn(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _market_kind(model):
    return model in ("mc-1", "sharp-1", "sharp-2") or str(model or "").startswith("mkt-")


def scout_at(q, fc):
    """The Grader view at this quote's line (web/sports/table.js scoutAt): its own forecast, else the line read; the calibrated
    chance on the quote wins. The forecast id is only set for a forecast made for this offer."""
    f = fc.get(q.get("f") or "")
    sc = None
    if f and not _market_kind(f.get("m")) and _nn(f.get("po")) and _nn(f.get("pu")):
        sc = {"po": f["po"], "pu": f["pu"], "pp": f.get("pp") or 0.0, "mu": f.get("mu"), "iv": f.get("iv"), "model": f.get("m"), "fid": q.get("f"), "at": f.get("at"), "md": f.get("md"), "rc": f.get("rc")}
    elif q.get("lr") and _nn(q["lr"].get("po")) and _nn(q["lr"].get("pu")):
        lr, s = q["lr"], fc.get(q["lr"].get("f") or "") or {}
        sc = {"po": lr["po"], "pu": lr["pu"], "pp": lr.get("pp") or 0.0, "mu": s.get("mu"), "iv": s.get("iv"), "model": s.get("m") or "sm-1", "fid": None, "at": s.get("at"), "md": s.get("md"), "rc": s.get("rc")}
    ca = q.get("ca")
    if sc and ca and _nn(ca.get("po")) and _nn(ca.get("pu")):
        sc.update(po=ca["po"], pu=ca["pu"], pp=ca["pp"] if _nn(ca.get("pp")) else sc["pp"])
        if _nn(ca.get("mu")) and _nn(sc.get("mu")):       # pa-1b: the corrected NFL projection, its range moved with it
            d, iv = ca["mu"] - sc["mu"], sc.get("iv")
            sc.update(mu=ca["mu"], iv=[round(max(0.0, v + d), 2) if _nn(v) else v for v in iv] if isinstance(iv, (list, tuple)) else iv)
    return sc


def market_at(mk, q):
    """The market chance at this offer's own line, never another line's number (web/sports/table.js marketAt)."""
    if not mk:
        return None
    if q.get("r") in (mk.get("at") or {}):
        c = mk["at"][q["r"]]
    elif mk.get("c") and mk.get("l") == q.get("l"):
        c = mk["c"]
    else:
        return None
    return c if c and (c.get("n") or 0) > 0 and _nn(c.get("po")) and _nn(c.get("pu")) else None


# = sports/board_view.PUSH_COND_LEAGUES (this module never imports sports): an NBA whole line (the shown chance's push
# pp > 0) leans on P(side | no push) = p / (1 - pp), as the server's cf-2 signal does (n4s-1 contract, 2026-12-03)
PUSH_COND_LEAGUES = ("nba",)


def lean_of(sc, line, lg=None):
    if not sc:
        return None
    po, pu, pp = sc["po"], sc["pu"], sc.get("pp")
    if lg in PUSH_COND_LEAGUES and _nn(pp) and 0 < pp < 1:
        po, pu = po / (1 - pp), pu / (1 - pp)
    if po > 0.5 and (sc["mu"] is None or sc["mu"] > line):
        return "over"
    if pu > 0.5 and (sc["mu"] is None or sc["mu"] < line):
        return "under"
    return None


def lean_and_hold(m, q, sc, mkc):
    """(lean, held text): what the sports board shows on this quote. A held row has no lean; cf-2's server signal decides the rest.
    A contained market's text is the sports page's own label, so the page here says the fact in HOLD_DETAIL instead."""
    if not sc:
        return None, None
    x = q.get("x") or {}
    if x.get("b"):
        return None, x.get("t") if x.get("b") != "gate" else ""
    if m.get("nv"):
        return None, ""
    if x.get("v") == "cf-2":
        return x.get("ln") or None, None
    lean = lean_of(sc, q.get("l"))
    if lean and mkc:
        d = (sc["po"] - mkc["po"]) if lean == "over" else (sc["pu"] - mkc["pu"])
        if d <= 1e-9:
            lean = None
    return lean, None


def _tally(a):
    return {"over": a[0], "under": a[1], "push": a[2], "n": a[3]} if a and a[3] else None


def _board_columns(v, line, opp):
    """SCOUT_BOARD_H2H: the sheet's H2H and Season counts at this line (sports/board_view.h2h_season_lines), display only."""
    if line is None:
        return {"h2h": None, "season": None}
    h, s = _tally((v.get("linesH2h") or {}).get(line_key(line))), _tally((v.get("linesSeason") or {}).get(line_key(line)))
    return {"h2h": dict(h, opponent=opp) if h else None, "season": dict(s, season=str(v.get("season"))) if s and v.get("season") is not None else None}


def line_key(x):
    x = float(x)
    return str(int(round(x))) if abs(x - round(x)) < 1e-9 else str(round(x, 1))


# B8 (audit 2026-11-05): ONE team code per team on every surface - the same table as sports/names.py TEAM_ABBR and
# web/sports/labels.js TEAM_ABBR (this module never imports sports; sports/tests/test_audit_sports_1105.py keeps the
# three equal). The board's event teams carry ESPN's codes (logo URLs use them); members always read UTA, never UTAH.
TEAM_ABBR = {
    "nba": {"GS": "GSW", "NY": "NYK", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS"},
    "nfl": {"WSH": "WAS"},
}


def team_code(lg, abbr):
    if not abbr:
        return abbr
    a = str(abbr).strip().upper()
    return TEAM_ABBR.get(lg, {}).get(a, a)


def _team(v, lg=None):
    a = (v or {}).get("abbr")
    return team_code(lg, a) if a and lg else (a or (v or {}).get("name") or "")


def _hash(*fields):
    return hashlib.sha256(json.dumps(fields, default=str).encode()).hexdigest()[:16]


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def offer_rev(q):
    return "d-" + _hash(q.get("r"), q.get("l"), q.get("v"), q.get("o"), q.get("m"), q.get("d"))


def read_rev(lean, sc, hold, grade=None):
    fields = (lean, None if not sc else sc["po"], None if not sc else sc["pu"], hold)
    return "r-" + _hash(*(fields + (grade,) if grade is not None else fields))


def _side_prices(q, i):
    offered = bool((q.get("o") or [0, 0])[i])
    mult = (q.get("m") or [None, None])[i]
    dec = (q.get("d") or [None, None])[i]
    # An app can carry both its decimal quote and a separate entry modifier.
    # Do not substitute one for the other when pricing the actual pick.
    payout = mult if q.get("p") in ("underdog", "prizepicks") else (dec if dec is not None else mult)
    out = {"offered": offered, "payout": payout, "price": dec}
    ask = _exchange_ask(q.get("k"), i)
    if offered and ask is not None:
        out["ask"] = ask                    # an exchange's own price to buy this side, 0-1 (owner 2026-11-12: every row shows its odds)
    return out


def _exchange_ask(k, i):
    """An exchange's own price to buy one side, from its YES quote [bid, ask]: Over = the YES ask, Under = 1 - the YES bid (the
    NO ask). None when that number is missing or outside 0-1. Read from the quote as it is, never from another line."""
    if not isinstance(k, (list, tuple)) or len(k) != 2:
        return None
    v = k[1] if i == 0 else (None if k[0] is None else 1 - k[0])
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 < v < 1:
        return None
    return round(v, 4)


# owner 2026-11-12 ("make sure they all have grades"): a sports row without a letter names why in a few plain words on the row
# (hold.short); the full sentence stays in hold.reason. The rules themselves are unchanged (sports/board_view, availability).
HOLD_SHORT = {"own_family_only": "No independent price", "cap": "Priced far from even", "gate": "Letters switched off", "ratio_low": "Projection far below line",
              "ratio_high": "Projection far above line", "l10_contra": "Last 10 games disagree", "floor": "Not enough player data",
              "certain": "Forecast out of range", "thin": "Fewer than 3 games", "stale": "No game in the last year",
              "small_low": "Projection far below line", "role_low": "Projection far below line",
              "role_high": "Projection far above line", "av_out": "Ruled out", "av_injured_reserve": "Injured reserve",
              "av_suspended": "Suspended", "av_inactive": "Inactive",
              # os-2 (grade_rules.side_hold): PrizePicks does not list Grader's side on this line (sweep 2026-11-23: was a bare "No grade")
              "side": "Side not offered", "starter_change": "Starting lineup changed",
              # ue-1204 (sports/board_view.unsupported_check): the model's own tag - this player's recent games are outside the
              # population it was fitted and tested on, and its chance is extreme
              "unsupported": "Outside tested range",
              # bd-1204 (sports/board_view.books_disagree): the books price Grader's extreme side at 65% or less at this line
              "books_disagree": "Books disagree",
              # po-1204 (sports/board_view.price_age_hold): the book's price is older than the too-old limit (30 min)
              "price_old": "Price too old"}


def chance_withhold_on():
    """cw-1204 reader (SCOUT_CHANCE_WITHHOLD, default on; "0" rolls the hub side back). Keyed on the marker Sports stamps
    (q.x.wh), never on a code list here: the two services deploy and roll back separately."""
    return os.environ.get("SCOUT_CHANCE_WITHHOLD", "1").strip().lower() not in ("0", "false", "off", "no")


WITHHELD_STAKE = "No stake: Grader shows no chance on this line"      # = workspace_expansion.WITHHELD_STAKE


def withhold_record(rec, x=None):
    """cw-1204: a held quote whose estimate Sports marked unsupported (q.x.wh) shows no chance anywhere a member reads it:
    the record's P(Over) / P(Under) / side chance / printed basis and the index entry's chances are cleared. combined-1204
    fix 1a (= workspace_expansion.withhold_record, ecw-1): runs AFTER os-3 (offer_sides.apply), so the line keeps the os-3
    kind / actionable / "Only X offered" fact it has with the flag off, and every chance os-3 printed is scrubbed:
    offer_fact.model_p, the percent in offer_fact.label (and its copy at the head of validation.detail), and a payout_cover
    stake text. The forecast store, the sports snapshot, as-shown entries and tracked receipts keep every number."""
    s_ = rec["scout"]
    s_.update(p_side=None, p_over=None, p_under=None, p_push=None, chance_withheld=True)
    s_.pop("shown", None)
    s_.pop("chance_basis", None)
    if x is not None:
        x.update(po=None, pu=None, pp=None, wh=1)
    fact = s_.get("offer_fact")
    if not isinstance(fact, dict):
        return
    fact = s_["offer_fact"] = dict(fact)
    fact.pop("model_p", None)
    old = fact.get("label")
    if old is not None:
        ms, text = fact.get("model_side"), str(fact.get("text") or "")
        new = (f"Model: {offer_sides.WORD[ms]} · {text[:1].lower()}{text[1:]}" if ms in offer_sides.WORD and text
               else text or None)
        fact["label"] = new
        v = s_.get("validation")
        if isinstance(v, dict) and str(v.get("detail") or "").startswith(old):
            s_["validation"] = dict(v, detail=(new or "") + str(v["detail"])[len(old):])
    if "stake" in fact:
        if s_.get("stake_reason") == fact["stake"]:
            s_["stake_reason"] = WITHHELD_STAKE
        fact["stake"] = WITHHELD_STAKE


def no_status_labels_on():
    """fix-labels-1220 (owner no-status-label rule): soccer / tennis / new-sports / Dota rows waiting on a refresh or a re-publish
    read as definite facts ("Research", "Line only", "Model estimate", "No forecast"), never "Updating" / "Checking price" /
    "Player research". Default ON; SCOUT_NO_STATUS_LABELS=0 restores the old wording (rows, sides, chances and stakes are the
    same either way)."""
    return os.environ.get("SCOUT_NO_STATUS_LABELS", "1") != "0"


def ruled_out_one_sided_on():
    """sweep-1220 D7: a one-sided primary line of a player Sports holds as ruled out (av-1 x.b) reads "Ruled out" (default ON;
    SCOUT_RULED_OUT_ONE_SIDED=0 = "Over only" / "Under only" as before). Label, side, chance and grade unchanged."""
    return os.environ.get("SCOUT_RULED_OUT_ONE_SIDED", "1") != "0"


def _av_events_of(head):
    """sweep-1220 D7: Sports' per-game av-1 list (sports/snapshots._av_events: {event id: {player id: {"b", "t", "v"}}}) as a
    plain dict, only entries whose code this module names (HOLD_SHORT av_*); a board without the key (older Sports,
    SPORTS_BOARD_AV_EVENTS=0) or a malformed one gives {}. Never a hold on a quote: workspace_listings reads it for listed
    rows only."""
    raw = head.get("av_events") if isinstance(head, dict) else None
    out = {}
    if not isinstance(raw, dict):
        return out
    for eid, held in raw.items():
        if not isinstance(eid, str) or not isinstance(held, dict):
            continue
        for pid, x in held.items():
            code = x.get("b") if isinstance(x, dict) else None
            if isinstance(pid, str) and isinstance(code, str) and code.startswith("av_") and code in HOLD_SHORT:
                t = x.get("t")
                out.setdefault(eid, {})[pid] = (code, t if isinstance(t, str) and t else None)
    return out


def no_forecast(nf, stat_label):
    """(reason, short) for a line with no Grader forecast, from the sports pipeline's own reason (quote nf, snapshots
    no_forecast_reason). Model coverage and a line newer than the last forecast run are told apart; nothing is guessed."""
    nf = str(nf or "")
    if nf.startswith("Market not supported"):
        return f"Grader's model does not cover {stat_label}.", "Stat not graded"
    if nf.startswith("Line not modelled"):
        return "Grader does not grade this kind of line.", "Line not graded"
    if nf.startswith(("No Grader forecast:", "No Scout forecast:")):     # rows written before the rename
        return "Grader has no forecast for this player and stat: " + nf.split(":", 1)[1].strip(), "No forecast"
    if "after the last forecast run" in nf:
        # svc-1220 (D1): no fixed cadence claim - after a deploy the real gap was 50+ min, not 30
        return "This line appeared after Grader's last forecast run.", "New line"
    return "Grader has no forecast for this line.", "No forecast"


def _read_of(doc, m, q):
    """The Grader read of one quote, exactly as record_of shows it: (one-sided label, forecast, market, side, hold, letter).
    Shared with _select (boardfix-1130 review), so the cap ranks rows by the side / letter members would see."""
    fc = doc.get("fc") or {}
    one = one_sided_label(q)
    sc = None if one else scout_at(q, fc)       # owner 2026-11-06: a one-sided line is shown, never graded
    mkc = market_at(m.get("mk"), q)
    lean, held = (None, None) if one else lean_and_hold(m, q, sc, mkc)
    # A pre-fix snapshot may have counted an empty exchange endpoint. Keep
    # existing holds, but suppress a tainted price until Sports recomputes it.
    # bk describes the headline only, never infer anything for another rung.
    used = (mkc or {}).get("used") or ()
    if ("kalshi" in used or "polymarket" in used) and q.get("l") == m["mk"].get("l"):
        from workspace_ev import _exchange
        for b in m["mk"].get("bk") or ():
            if (b.get("in") and b.get("p") in ("kalshi", "polymarket") and b["p"] in used
                    and (b.get("kind") != "mid" or None in _exchange(b.get("over")))):
                mkc = None
                break
    # Letters are published by Sports, never reconstructed from probabilities here.
    # ct-1b (owner 2026-11-08): NBA and NFL letters are released; only the owner's kill switch SPORTS_CONTAIN_<LG>=1
    # holds them (sports/containment.py; the quote then carries x.b "gate"). Stakes stay 0. Sanity/market holds still win.
    signal = q.get("x") or {}
    grade = signal.get("gr") if held is None and lean and signal.get("v") == "cf-2" else None
    if grade not in ("A", "B", "C", "Lean"):
        grade = None
    return one, sc, mkc, lean, held, grade


def _pickem_start(q):
    """Only a typed start compacted by Sports, never an exchange expiry or price timestamp."""
    value = q.get("source_start_utc")
    if q.get("p") in PICKEM and isinstance(value, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z", value):
        return _ts(value)


def record_of(lg, doc, m, q, view):
    """One display record from one quote of one market row: the row's values only, nothing recomputed."""
    ev = (doc.get("events") or {}).get(m.get("e")) or {}
    home, away = _team(ev.get("home"), lg), _team(ev.get("away"), lg)
    team = team_code(lg, m.get("tm")) or ""
    tid = m.get("tid")
    opp = away if tid and tid == (ev.get("home") or {}).get("team_id") else home if tid and tid == (ev.get("away") or {}).get("team_id") else ""
    # tonight's opponent team id: the card's H2H matches on it, as the board's (board_view.h2h_season_lines) does
    oid = (ev.get("away") or {}).get("team_id") if tid and tid == (ev.get("home") or {}).get("team_id") else (ev.get("home") or {}).get("team_id") if tid and tid == (ev.get("away") or {}).get("team_id") else None
    # the player's own team as the event names it (ESPN's abbreviation): the board's team logo (audit 2026-11-05), display only
    # raw ESPN abbreviation (GS, UTAH...), not the display code: ESPN's logo files are named by it
    tabbr = _team(ev.get("home")) if tid and tid == (ev.get("home") or {}).get("team_id") else _team(ev.get("away")) if tid and tid == (ev.get("away") or {}).get("team_id") else ""
    scope = (m.get("k") or "").rsplit("|", 1)[-1] or "full_game"
    p = q.get("p")
    one, sc, mkc, lean, held, grade = _read_of(doc, m, q)
    held = None if held is None else held or HOLD_DETAIL.format(LG=lg.upper())
    signal = q.get("x") or {}
    short = None
    av_one = bool(one and ruled_out_one_sided_on() and str(signal.get("b") or "").startswith("av_") and signal.get("b") in HOLD_SHORT)
    if av_one:
        # sweep-1220 D7: a one-sided line of a player av-1 rules out of this game states that fact ("Ruled out"), as his
        # two-sided and listed rows do; the "Over only" / "Under only" label (the line type) stays. Never a chance or grade.
        reason, short = signal.get("t") or HOLD_SHORT[signal["b"]], HOLD_SHORT[signal["b"]]
    elif one:
        reason = f"{one}: Grader grades lines that offer both sides."
    elif held is not None:
        reason = held
        short = "Letters switched off" if not signal.get("b") or m.get("nv") else HOLD_SHORT.get(signal.get("b"), "No grade")
        # Handle snapshots produced before this wording shipped too. Keep the
        # original signal, hold code and read revision intact.
        ca = q.get("ca")
        if lg == "nfl" and not m.get("nv") and sc and ca and sc.get("mu") == ca.get("mu"):
            note = initial_reason(lg, signal.get("b"), ca, q.get("l"))
            if note:
                short, reason = note
    elif not sc and str(signal.get("b") or "").startswith("av_") and signal.get("b") in HOLD_SHORT:
        # fix-labels-1220 (D7): Sports stamps the av-1 hold on a quote with no forecast too (snapshots.guard_row); the row states
        # that definite fact ("Ruled out") instead of "No forecast". No side, chance, letter or stake either way.
        reason, short = signal.get("t") or HOLD_SHORT[signal["b"]], HOLD_SHORT[signal["b"]]
    elif not sc:
        reason, short = no_forecast(q.get("nf"), (doc.get("stats") or {}).get(m.get("st"), m.get("st")))
    elif not lean and original_side_reason(lg, q.get("ca"), q.get("l"), lean_of(sc, q.get("l"), lg)):
        # fix-labels-1220 (D5): pa-1b shows the adjusted projection, but the published side was decided on the original one;
        # when that one is not on the adjusted side, say so instead of "No clear side". Label only: no side or grade.
        short, reason = original_side_reason(lg, q.get("ca"), q.get("l"), lean_of(sc, q.get("l"), lg))
    elif not lean and mkc and lean_of(sc, q.get("l"), lg):
        reason, short = "The market already prices the model's preferred side at least as highly.", "No edge over books"
    elif not lean:
        reason, short = "The forecast does not give a clear direction at this line.", "No clear side"
    else:
        reason, short = "A published grade is not available for this forecast yet.", "No grade yet"
    hold = None if grade else {"label": one or HOLD_LABEL, "reason": reason, "short": (short if av_one else one) or short or "No grade"}
    # Make the correction after the published side and hold are fixed.
    # scout_at returns a new dict. Never change the cached forecast itself.
    withdrawn = lg == "nba" and sc and "_starter_control" in q
    if withdrawn:
        sc["mu"] = q["_starter_control"]
    line = q.get("l")
    v = view.get(m.get("k")) or {}
    a = (v.get("lines") or {}).get(line_key(line)) if line is not None else None
    rid = row_id_of(p, q.get("r"))
    pkey = _norm(m.get("pid"))
    period_label = PERIOD.get(scope, scope.replace("_", " ").title())
    side_p = None if not sc or not lean else (sc["po"] if lean == "over" else sc["pu"])
    # n4s-1 / pb-1 (sports/board_view): a shown side with no stake (precedence no_edge > push_basis; a cf-1 calibration
    # fallback Lean carries no stake block at all, see below)
    no_stake = None if not (lean and grade) else "no_edge" if signal.get("pe") is False else "push_basis" if signal.get("pb") else None
    # A cached pre-marker forecast can still carry the calibration failure on ca.
    # Keep the displayed side and grade, but never apply a legacy stake floor.
    if lg == "nfl" and lean and grade in ("A", "B", "C") and (q.get("ca") or {}).get("calfb"):
        signal = dict(signal, ga="ga-1")
    if lean and grade and signal.get("ga") and not no_stake:
        no_stake = "grade_only"     # Never erase a stronger quote veto on a mixed-version read.
    # pb-2 display basis: keyed on the SERVER's x.pbasis / x.pp (a board built before pb-2 has neither - then every chance
    # prints as before), and only when x.pp is the record's own push chance (x.pp is rounded to 4 dp)
    pp_, xpp = (sc.get("pp") if sc else None), signal.get("pp")
    excl = bool(sc and lg in PUSH_COND_LEAGUES and signal.get("pbasis") == PBASIS_EXCL and _nn(xpp) and 0 < xpp < 1
                and _nn(pp_) and abs(pp_ - xpp) < 5e-5)
    shown = None
    if excl:
        d = 1.0 - pp_
        shown = {"basis": PBASIS_EXCL, "label": CHANCE_EXCL_LABEL, "p_over": round(sc["po"] / d, 4),
                 "p_under": round(sc["pu"] / d, 4), "p_push": pp_}
        shown["p_side"] = None if side_p is None else shown["p_over" if lean == "over" else "p_under"]
    rec = {"sport": lg, "key": ".".join(str(k) for k in (lg, m.get("e"), pkey, m.get("st"), scope, line)),
           "event": {"id": m.get("e"), "id_kind": "canonical", "label": f"{away} at {home}" if away and home else f"{team or lg.upper()} game", "teams": [away, home], "competition": lg.upper(),
                     "best_of": None, "start_utc": ev.get("start_utc"), "lock_utc": ev.get("start_utc"), "status": "started" if ev.get("started") or ev.get("locked") else "scheduled"},
           "player": {"id": m.get("pid"), "key": pkey, "name": m.get("n") or "", "team": team, "opponent": opp, "role": m.get("ro") or m.get("pos") or "", "team_abbr": tabbr},
           "market": {"stat": m.get("st"), "stat_label": (doc.get("stats") or {}).get(m.get("st"), m.get("st")), "period": scope, "period_label": period_label, "line_type": line_type_of(q)},
           "offer": {"platform": p, "platform_label": book_label(p), "offer_id": rid, "revision": offer_rev(q), "revision_kind": "exact", "line": line, "seen_at": q.get("t"),
                     "over": _side_prices(q, 0), "under": _side_prices(q, 1), "moved_from": None, "moved_at": None},
           "scout": {"side": lean, "read_rev": read_rev(lean, sc, held, grade), "p_side": side_p, "p_over": sc["po"] if sc else None, "p_under": sc["pu"] if sc else None, "p_push": sc["pp"] if sc else None,
                     "projection": sc.get("mu") if sc else None, "range80": sc.get("iv") if sc else None, "grade": grade, "units": 0 if grade else None, "stake_reason": "Stakes remain 0." if grade else None,
                     "hold": hold, "model_version": sc.get("model") if sc else None, "forecast_at": sc.get("at") if sc else None,
                     "validation": {"kind": "research", "label": "Grader grade" if grade else (one or HOLD_LABEL),
                                    "detail": "Grader grade. Stakes remain 0." if grade else reason}},
           "history": {"l5": _tally(a[4:8] if a else None), "l10": _tally(a[:4] if a else None), "l20": _tally((v.get("lines20") or {}).get(line_key(line))) if line is not None else None, "avg": None, "recent": None,
                       **(research_trends.workspace_fields(v.get("recent20"), line, _tally(a[:4])) if a else {}),
                       **(_board_columns(v, line, opp) if workspace_h2h.board_enabled() else {})},
           "market_chance": {"p_over": mkc["po"], "p_under": mkc["pu"], "sources": mkc.get("n")} if mkc else None,
           "state": {"kind": "ok", "reason": None}}
    if grade and mkc and (q.get("ca") or {}).get("mode") == "M" and not q["ca"].get("calfb"):
        # the served chance is our model's and these book prices' together (sports/model/cal.py, NBA); the card says so. NFL chances hold no price
        rec["scout"]["validation"]["books"] = mkc.get("n")
    if withdrawn:
        target = rec["scout"]
        target["read_rev"] = _starter_rev(target["read_rev"], target["projection"])
        target["lineup_changed"] = True
    elif lg == "nba" and sc and sc.get("model") == "sm-1":
        fg = (doc.get("fc") or {}).get(sc.get("fid") or (q.get("lr") or {}).get("f")) or {}
        rotation = fg.get("rotation")
        if (isinstance(rotation, dict) and rotation.get("mean") == sc.get("mu")
                and _nn(rotation.get("minutes")) and _nn(rotation.get("games"))
                and rotation.get("model") and rotation.get("at")):
            target = rec["scout"]
            target["projection_model"] = rotation["model"]
            target["projection_at"] = rotation["at"]
            target["rotation"] = {k: rotation[k] for k in ("minutes", "games", "role", "out") if k in rotation}
            # A refresh of unchanged inputs must not invalidate a slip. A changed
            # expectation, role or model must refresh both the card and tracking.
            target["read_rev"] = "r-" + _hash(target["read_rev"], target["projection_model"],
                                              target["projection"], target["rotation"])
    if no_stake:
        rec["scout"]["no_stake"] = no_stake
    if lean and grade and signal.get("ga"):
        rec["scout"]["ga"] = signal["ga"]      # ga-1 marker: POTD, alerts, Auto-build and units_all.approved read it
    if sc:
        rec["scout"]["chance_basis"] = PBASIS_EXCL if excl else PBASIS_INCL
    if shown:
        rec["scout"]["shown"] = shown
    if sc and sc.get("rc") and sc.get("at") and str(sc["rc"]) > str(sc["at"]):
        # fc-confirm-1204: the last forward run that re-made this forecast from the same inputs (forecast_at stays the
        # time it was first made, as saved). Absent = never re-confirmed.
        rec["scout"]["confirmed_at"] = sc["rc"]
    # cf-1 (2026-12-03, Codex decision item 2): a Lean the board showed because the stat's calibration has no fitted
    # parameters (x.cr) carries no stake at all - "Stakes remain 0." - not the ua-1 Lean stake: its chance is the raw
    # model estimate, so no stake is drawn from it. Every other quote is unchanged.
    if lean and (grade or short == "No grade yet") and not one and not signal.get("cr"):
        s_ = rec["scout"]
        if rec["offer"][lean]["offered"]:
            # ua-1: the letter's stake (A 1U, B 0.5U, C 0.5U, Lean 0.5U); a side with no published letter yet reads as a Lean
            legacy = units_all.enabled()
            if legacy:
                s_.update(units=units_all.shown(0, grade or "Lean", units_all.SPORTS), units_model=0)
            if no_stake:
                # n4s-1 (sports/board_view, Codex decision 2026-12-03): the model's side is kept but the market prices it at
                # least as high - a Lean with no stake (0U), never a slip leg (its letter is Lean, not A-C). pb-1: a side /
                # letter that exists only on the no-push basis - 0U, never a leg, until the display basis is decided
                s_.update(units=0, units_model=0, stake_reason=NO_STAKE_TEXT[no_stake])
                s_["validation"] = dict(s_["validation"], detail="Grader grade. " + NO_STAKE_TEXT[no_stake])
            elif grade and legacy:
                s_["stake_reason"] = UA_REASON
                s_["validation"] = dict(s_["validation"], detail="Grader grade. " + UA_REASON)
        elif grade and (units_all.enabled() or offer_sides.enabled()):
            # Grader's side is not offered on this platform right now: no pick to stake (as CS2 / LoL) - no stake drawn, and
            # never 'Stakes remain 0' words beside it
            s_.update(units=None, stake_reason=None)
            s_["validation"] = dict(s_["validation"], detail="Grader grade.")
    elif lean and grade and not one and signal.get("cr") and rec["offer"][lean]["offered"]:
        # qa-boards-1210 (boards-6): a cf-1 row (the stat's calibration has no fitted parameters - the chance is the raw model
        # estimate) said only "Stakes remain 0." beside an 84% Lean and led the Edge sort. Stake (0U), letter and chance are
        # unchanged: the row says why, and scout.uncalibrated sorts it after every staked row (hub noStakeTier), as n4s-1 does.
        s_ = rec["scout"]
        s_.update(stake_reason=CF1_STAKE_TEXT, uncalibrated=True)
        s_["validation"] = dict(s_["validation"], detail="Grader grade. " + CF1_STAKE_TEXT)
    po_held = signal.get("b") == PRICE_AGE_CODE and price_age_hub_on()
    # cw-1204 (Sports' marker x.wh) or po-1204 (combined-1204 merge of main's repairs-main-1204: a quote held for a too-old
    # price - by Sports, or by the hub's own price-age recheck, which stamps no x.wh - prints no chance either). One print
    # path: withhold_record below (record + os-3 label / detail / stake) and the index line; the forecast store, the sports
    # snapshot and as-shown entries keep every number.
    wh = (held is not None and bool(signal.get("wh")) and chance_withhold_on()) or po_held
    offer_sides.apply(rec)      # os-3 (owner 2026-12-01): an unavailable side is never actionable; grader values untouched
    if wh:
        # combined-1204 fix 1a: withheld AFTER os-3 (= workspace_expansion's ecw-1), so a held line keeps the os-3 kind /
        # actionable / "Only X offered" fact it has with the flag off; withhold_record scrubs every chance os-3 printed
        withhold_record(rec)
    if rec["scout"].get("ga"):
        ga_guard_record(rec)
    # Keep the ESPN identity (including start) separate from this offer's earlier lock.
    source = _pickem_start(q)
    end = None
    if source and (scheduled := _ts(ev.get("start_utc"))) and source < scheduled:
        rec["event"]["lock_utc"] = q["source_start_utc"]
        end = source
    ttl = q.get("source_ttl")
    if type(ttl) is int and ttl > 0 and (seen_at := _ts(q.get("t"))):
        end = seen_at + timedelta(seconds=ttl)
        if (lock := _ts(rec["event"]["lock_utc"])):
            end = min(lock, end)
    if end:
        rec["offer"]["expires_at"] = end.isoformat().replace("+00:00", "Z")
    point = v.get("point") or q.get("astra_point")
    if not sc and not wh and held is None and not signal.get("b") and not q.get("f") and point:
        import workspace_points
        workspace_points.attach(rec, point)
        if q.get("astra_point") and rec.get("point_estimate") and m.get("cap") == "research_only":
            rec.update(research_only=True, slip_ok=False, manual_track=True, astra_research=True)
            rec["scout"].update(units=0, units_model=0, no_stake="model_zero",
                                stake_reason="Research estimate only. Stake 0U.")
    if signal.get("bp") and grade in ("A", "B", "C"):
        # bp-1 (NBA_BEST_PROP, display only): Sports marked this quote the player's featured best prop. The key is absent
        # otherwise, so with the flag off the record is main's exactly.
        rec["scout"]["featured"] = True
    x = {"r": q.get("r"), "p": p, "l": line, "o": q.get("o"), "m": q.get("m"), "g": q.get("g"), "ud": q.get("ud"), "fid": sc.get("fid") if sc else None, "po": sc["po"] if sc else None,
         "pu": sc["pu"] if sc else None, "pp": sc["pp"] if sc else None, "mu": sc.get("mu") if sc else None, "model": sc.get("model") if sc else None, "at": sc.get("at") if sc else None,
         "lean": lean, "start": ev.get("start_utc"), "started": bool(ev.get("started") or ev.get("locked")), "e": m.get("e"), "pid": m.get("pid"), "name": m.get("n") or "", "team": team, "st": m.get("st"),
         "scope": scope, "rev": rec["offer"]["revision"], "read_rev": rec["scout"]["read_rev"], "rid": rid, "pkey": pkey, "variant":q.get('v'),
         "line_type": rec["market"]["line_type"], "oid": oid}
    if rec["event"]["lock_utc"] != x["start"]:
        x["lock_utc"] = rec["event"]["lock_utc"]
    if p == "underdog" and q.get("d") is not None:
        x["d"] = q["d"]  # Bind a newer multiplier to the original native decimal fields.
    if scope == "full_game" and x["line_type"] == "standard" and derived_forecast.needs(lg, m.get("st")):
        raw = 0 if withdrawn else period_forecast.full_game((doc.get("fc") or {}).get(q.get("f") or (q.get("lr") or {}).get("f")), signal.get("b"))
        if raw is not None:
            x["pj"] = raw                          # server-side only: the full-game mean derived_forecast.py reads
    if wh and signal.get("wh"):
        x["gen_wh"] = signal["wh"]            # wh=1 below loses the distinction between cw-1204 and cw-1204b
    if signal.get("b"):
        x["gen_hold"] = signal["b"]            # private source reason for Auto-build, never in member board bytes
    if rec["scout"].get("ga"):
        x["ga"] = rec["scout"]["ga"]
    if signal.get("pe") is False:
        x["pe"] = False
    if signal.get("pb"):
        x["pb"] = True
    if str(signal.get("b") or "").startswith("av_"):
        # fix-labels-1220 (D7): server-side only (never in the board body) - workspace_listings names the same fact on period rows
        x["av"], x["av_t"] = signal["b"], signal.get("t")
    if (lg in ("nba", "nfl") and held is None and not wh and not no_stake
            and grade in ("A", "B", "C") and not rec["scout"].get("uncalibrated") and x["fid"]):
        import auto_build_evidence
        proof = auto_build_evidence.profile(q, (doc.get("fc") or {}).get(x["fid"]) or {}, x, sport=lg)
        if proof:
            x["ab_profile"] = proof
    if wh:
        x.update(po=None, pu=None, pp=None, wh=1)          # cw-1204 / po-1204: the index carries no chance either (check_leg / payload)
    # "Behind the grade" (card_grade_inputs.py; server side only, never in the board body): the forecast a line read came from, the
    # hold's own version tag (av-1 / cap-3 ...), the calibration and grade policy the quote names
    for k, v in (("lf", (q.get("lr") or {}).get("f") if sc and not sc.get("fid") else None), ("hv", signal.get("v") if signal.get("b") else None),
                 # cf-1: no calibration is named for a quote whose stat's calibration has no fitted parameters (ca.calfb)
                 ("pa", 1 if sc and _nn((q.get("ca") or {}).get("mu")) else None),          # pa-1b: corrected NFL projection
                 ("cal", (q.get("ca") or {}).get("v") if sc and not (q.get("ca") or {}).get("calfb") else None),
                 ("gp", signal.get("gp")),
                 # cf-1: the card's letter block gives no chance band for this Lean (its chance is not why it is a Lean)
                 ("cr", signal.get("cr") if grade == "Lean" else None)):
        if v:
            x[k] = v
    return rec, x


def _price(v):
    """A book's side as it reads: a decimal price, or an exchange's bid and ask."""
    return f"{v[0]} / {v[1]}" if isinstance(v, (list, tuple)) and len(v) == 2 else v


def _market_source(n, same):
    """What a market chance was made from. A book that quotes another number was moved to this line, so it is not a price at it."""
    here = sum(1 for b in same or () if b.get("in_consensus"))
    return f"{n} market {'price' if n == 1 else 'prices'}" + (" at this line" if here >= n else f", {n - here} moved to this line" if here else ", moved to this line")


def _book_rows(mk, line):
    """Every book of this market, split by whether it prices this exact line: a different line is never lined up beside it."""
    same, other = [], []
    for b in (mk or {}).get("bk") or []:
        row = {"platform": b.get("p"), "platform_label": book_label(b.get("p")), "line": b.get("l"), "kind": b.get("kind"), "chance": b.get("c"), "over": _price(b.get("over")), "under": _price(b.get("under")),
               "variant": b.get("v"), "seen_at": b.get("t"), "in_consensus": bool(b.get("in"))}
        if row["platform"] in ("polymarket", "kalshi"):
            # Old sports snapshots may call an empty ask (1.00) a midpoint.
            from workspace_ev import _exchange
            if row["kind"] not in ("mid", "one_sided"):
                continue
            bid, ask = _exchange(b.get("over"))
            if None in (bid, ask) or row["kind"] != "mid":
                # Zero surviving sides, or two with an ambiguous one-sided tag.
                if (bid is None) == (ask is None):
                    continue
                row.update(kind="one_sided", over=f"{bid or ''} / {ask or ''}", under=None,
                           chance=None, in_consensus=False)
        (same if b.get("l") == line else other).append(row)
    return same, other


# ---------------------------------------------------------------------------------------------------------------- snapshots

def feed_age_1210_on():
    """sched-launch-1210 (SPORTS_SCHED_LAUNCH_1210 on THIS service, default on; "0" = _feeds exactly as before): a pick'em
    feed is stale when its SOURCE read is older than STALE_S, and the board's own age counts from its build's finish."""
    return os.environ.get("SPORTS_SCHED_LAUNCH_1210", "1").strip().lower() not in ("0", "false", "off", "no")


def source_age_1210_on():
    """The source-read half alone, DEFAULT OFF (rel-1210e: replays hid a platform's lines 33-56% of an NBA slate - the
    blanking members saw; =1 turns it on). Off keeps the built_at measure and drops the source rule (it hides
    every line of a pick'em platform whose last read is over STALE_S old, which the sports scheduler cannot always prevent
    while model-forward runs 900 s)."""
    return feed_age_1210_on() and os.environ.get("SCOUT_FEED_SOURCE_AGE_1210", "0").strip().lower() in ("1", "true", "on", "yes")


def _snap_t(as_of, built_at=None):
    """The board time its age counts from: with sched-launch-1210 the build's finish (built_at - a 7-minute build no
    longer eats the window), else / without one its start (as_of)."""
    return (_ts(built_at) if feed_age_1210_on() else None) or _ts(as_of)


def _feeds(as_of, platforms, built_at=None, src=None):
    """{platform: {state, at, error}}. 'stale' when the board is older than STALE_S; with sched-launch-1210 also when the
    platform's newest line on the board was last read (offer seen_at, `src`) more than STALE_S ago - live 2026-12-10/11
    the NBA / NFL collectors went 45-70 min without a read while a rebuilt board said 'ok', so 70-min-old lines kept
    letters, stakes and Auto-build. 'at' is then that read time (the hub's 'checked ... ago')."""
    state, at = "ok", as_of
    now = datetime.now(timezone.utc)
    t = _snap_t(as_of, built_at)
    if t is None or (now - t).total_seconds() > STALE_S:
        state = "stale"
    if not source_age_1210_on() or not src:
        return {p: {"state": state, "at": at, "error": None} for p in platforms}
    out = {}
    for p in platforms:
        rt = _ts(src.get(p))
        if state == "ok" and rt is not None and (now - rt).total_seconds() > STALE_S:
            out[p] = {"state": "stale", "at": src.get(p), "error": None}
        else:
            out[p] = {"state": state, "at": at, "error": None}
    return out


def _source_reads(cands):
    """sched-launch-1210: {pick'em platform: its newest offer seen_at on this board} (every candidate, kept or not)."""
    best = {}
    for _d, _m, q in cands:
        p = q.get("p")
        if p in PICKEM:
            t = _ts(q.get("t"))
            if t is not None and (p not in best or t > best[p]):
                best[p] = t
    return {p: t.strftime("%Y-%m-%dT%H:%M:%SZ") for p, t in best.items()}


def _ts(s):
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


# po-1204 hub re-check (repair R3 review 2026-12-04). Sports holds a sportsbook / exchange quote whose price is older than the
# too-old limit when IT builds its board (sports/board_view.price_age_hold), but this hub serves that board for as long as it
# is current (seen live: an NFL board built 06:51Z still served at 07:02Z; _feeds / _keep_last accept up to STALE_S), so a
# 29-min price could carry a letter and stake for about another half hour. Each hub build therefore re-applies the same hold
# at its own clock (q.t = the quote's last_seen_at) to every unheld non-pick'em quote, and the snapshot remembers when the
# next such quote crosses the limit: a build at or past that time reads the board in full again (the `aging` path), so
# no member sees a lettered / staked book price older than the limit + PRICE_RECHECK_S (+ BOARD_TTL). Same code, text,
# version and limit as Sports (a test keeps them equal); pick'em quotes are never held here. SCOUT_PRICE_AGE_HOLD_1204=0:
# no hub hold, no chance clearing, no forced rebuild - main's hub exactly.
PRICE_AGE_CODE, PRICE_AGE_VERSION = "price_old", "po-1204"      # = sports/board_view.PRICE_AGE_CODE / PRICE_AGE_VERSION
PRICE_CLAMP_S = 300                     # = sports/board_view.PRICE_CLAMP_S: a time further ahead than this is unreadable
PRICE_RECHECK_S = 60                    # forced full re-reads for price age are at least this far apart (one per league)
PRICE_HS_LEAGUES = ("nba",)             # = sports/board_view.N4_SPLIT_LEAGUES: hs-1 keeps the held NBA side inspectable


def price_age_hub_on():
    return os.environ.get("SCOUT_PRICE_AGE_HOLD_1204", "1").strip().lower() not in ("0", "false", "off", "no")


# = gradecore.market_tools.EV_STALE_S = sports/board_view.PRICE_MAX_AGE_S (tests/test_price_age_hold_hub_1204.py and
# sports/tests/test_price_age_hold_1204.py keep them equal). A local copy because the hub is not a gradecore boundary
# (gradecore/tests/test_core.py lists the files that may import it).
PRICE_MAX_AGE_S = 30 * 60


def price_max_age_s():
    return float(PRICE_MAX_AGE_S)


PRICE_AGE_TEXT = f"Held: this price was last checked more than {int(price_max_age_s() // 60)} minutes ago"


def price_age_hub(lg, q, now):
    """-> (q, or a copy of q whose x is the po-1204 hold when its price is older than price_max_age_s() at `now` (a datetime),
    the epoch second this still-fresh quote crosses the limit or None). Only a non-pick'em quote with a Grader view and no
    hold yet; the hold is Sports' own shape ({"b", "t", "v"}, hs on NBA). q itself is never changed."""
    x = q.get("x")
    source = _pickem_start(q)
    if source and now >= source:
        return dict(q, x={"b": PRICE_AGE_CODE, "v": "offer-lock-1", "wh": 1,
                          "t": "This line is locked."}), None
    ttl = q.get("source_ttl")
    if type(ttl) is int and ttl > 0 and not (isinstance(x, dict) and x.get("b")):
        seen = _ts(q.get("t"))
        if not seen or not 0 <= (now - seen).total_seconds() < ttl:
            return dict(q, x={"b": PRICE_AGE_CODE, "v": "astra-price-1", "wh": 1,
                              "t": "This price needs a current source check."}), None
        if str(q.get("p") or "").split(":", 1)[0] in PICKEM:
            due = seen.timestamp() + ttl
            return q, min(due, source.timestamp()) if source else due
    if source:
        return q, source.timestamp()
    if not isinstance(x, dict) or x.get("b") or str(q.get("p") or "").split(":", 1)[0] in PICKEM or not q.get("p"):
        return q, None
    t, lim = _ts(q.get("t")), price_max_age_s()
    a = None if t is None else (now - t).total_seconds()
    if a is not None and -PRICE_CLAMP_S <= a <= lim:
        return q, t.timestamp() + lim
    hold = {"b": PRICE_AGE_CODE, "t": PRICE_AGE_TEXT, "v": PRICE_AGE_VERSION}
    if lg in PRICE_HS_LEAGUES and x.get("ln") in ("over", "under"):
        hold["hs"] = x["ln"]
    return dict(q, x=hold), None


def _price_age_pass(lg, cands, now):
    """po-1204 over a build's candidates, in place (a held quote is a copy). -> when the next forced re-read is due, or None."""
    due = None
    for i, (d, m, q) in enumerate(cands):
        q2, dq = price_age_hub(lg, q, now)
        if q2 is not q:
            cands[i] = (d, m, q2)
        elif dq is not None and (due is None or dq < due):
            due = dq
    return None if due is None else max(due, now.timestamp() + PRICE_RECHECK_S)


# feeds-1223 (owner: "a price too old to use is excluded"; live December 23 16:47Z: sportsbook rows of NFL games 3 to 5 days away read
# 11 and 12 hours before, and 430 Polymarket rows 3 hours old, on the board as if they were on offer). A sportsbook or exchange row
# leaves the board BOOK_GONE_S after its price was last seen (the limit DraftKings' tab always had) and is back with the next read of
# it. An app's list is read every few minutes and what it no longer holds is withdrawn there. That withdrawal stopped for the NBA on
# December 23 (703 PrizePicks and Underdog rows up to 11 hours old, a moved line among them as the first card of the board), so an app's
# row also leaves once the app's other rows (the middle one) were seen APP_GONE_S after it. When a whole read is late, no row leaves.
BOOK_GONE_S = 5400
APP_GONE_S = 1500


def old_books_off():
    """SCOUT_OLD_BOOK_ROWS_OFF=0: a sportsbook's or an app's row stays however long ago it was seen, as before 23 December."""
    return os.environ.get("SCOUT_OLD_BOOK_ROWS_OFF", "1").strip().lower() not in ("0", "false", "off", "no")


def _without_old_books(cands, now):
    """The build's candidates without the sportsbook / exchange quotes last seen more than BOOK_GONE_S ago and without an app's rows
    its later reads did not hold any more (a time nobody can read is no proof of age: that quote stays held as before)."""
    if not old_books_off():
        return cands
    seen = [(str(q.get("p") or "").split(":", 1)[0], _ts(q.get("t"))) for _, _, q in cands]
    limit = {}
    for p in PICKEM:
        times = sorted(t for a, t in seen if a == p and t is not None and t <= now + timedelta(seconds=120))
        if times:
            limit[p] = times[len(times) // 2] - timedelta(seconds=APP_GONE_S)
    books = now - timedelta(seconds=BOOK_GONE_S)
    return [c for c, (p, t) in zip(cands, seen) if not p or t is None or t >= limit.get(p, t if p in PICKEM else books)]


# An independently corrected lineup can arrive before the next complete board.
# Only Sports can verify the substitution. These clocks all come from its UTC
# wire contract, so a cached observation can be fenced without a new forecast.
_NBA_STARTER_MODEL = "nmr-1:92b96882d1b7c7a5+nba_starters_v1"
_NBA_ROTATION_STATS = ("points", "rebounds", "assists", "threes")


def _starter_clock(t):
    return isinstance(t, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", t) and _ts(t) is not None


def _starter_changes(head, now):
    change = head.get("nba_starter_changes")
    if (head.get("league") != "nba" or head.get("part") != "primary" or not isinstance(change, dict)
            or type(change.get("v")) is not int or change["v"] != 1 or not isinstance(change.get("rows"), list)):
        return {}
    out = {}
    for r in change["rows"]:
        if not isinstance(r, dict):
            continue
        e, p, h, a, t = (r.get(k) for k in ("event", "player", "home", "away", "team"))
        start, prior, seen = (r.get(k) for k in ("start", "prior", "seen"))
        if (all(isinstance(v, str) and re.fullmatch(prefix + r"[1-9][0-9]*", v) for v, prefix in (
                (e, "nba:espn:"), (p, "nba:player:espn:"), (h, "nba:team:espn:"), (a, "nba:team:espn:")))
                and h != a and t in (h, a) and all(map(_starter_clock, (start, prior, seen)))
                and prior < seen <= now < start):
            out.setdefault((e, p, t, start, h, a), []).append((prior, seen))
    return out


def _starter_control(m, q, f, fid, rotation):
    # ab identifies the original, exact two-way forecast. A line read may
    # borrow its point only from the original quote in this very market.
    ab, control = f.get("ab"), rotation.get("control")
    if (not _nn(control) or not 0 < control <= 200 or not _nn(f.get("mu"))
            or not 0 < f["mu"] <= 200 or f["mu"] != rotation.get("mean") or f.get("rv")
            or not isinstance(ab, list) or len(ab) != 3 or ab[0] != "sm-1:5ec8adf73a6dad18" or not ab[2]):
        return None
    # Sports also shares a native forecast ID across identical lines.
    source_line = q.get("l") if q.get("f") == fid else (q.get("lr") or {}).get("ln")
    if (not _nn(f.get("ln")) or source_line != f["ln"]
            or (q.get("ca") or {}).get("f", fid) != fid):
        return None
    sources = [q] if q.get("r") == ab[2] else (m.get("q") or [])
    if any(src.get("f") == fid and src.get("r") == ab[2] and src.get("l") == f.get("ln")
           and src.get("p") in PICKEM and src.get("o") == [1, 1] and src.get("v") in ("standard", "balanced")
           and (src.get("ca") or {}).get("f", fid) == fid for src in sources):
        return control


def _starter_rev(base, control):
    return "r-" + _hash(base, "nba-starters-1", control)


def _starter_notices(s, head, now):
    # Short-lived evidence can disappear between provider refreshes. Keep
    # immutable, validated identities and clocks only, newest first.
    rows = {r for r in s.get("starter_notices", ()) if r[0][3] > now}
    for key, pairs in _starter_changes(head, now).items():
        rows.update((key, prior, seen) for prior, seen in pairs)
    return tuple(sorted(rows, key=lambda r: (r[2], r[1], r[0]), reverse=True)[:128])


def _superseded(notices, key, starter, at):
    return any(k == key and starter <= prior and at < seen for k, prior, seen in notices)


def _nba_starter_pass(head, cands, now, notices=None, pending=None):
    """Correct only copies of affected quotes, including retained secondary markets and line reads."""
    if head.get("league") != "nba" or head.get("part") != "primary":
        return
    if notices is None:
        notices = _starter_notices({}, head, now)
    for i, (d, m, q) in enumerate(cands):
        fc = d.get("fc") or {}
        if not ((fc.get(q.get("f")) or {}).get("rotation")
                or (fc.get((q.get("lr") or {}).get("f")) or {}).get("rotation")):
            continue
        eid = m.get("e")
        e = (d.get("events") or {}).get(eid) or {}
        key = (eid, m.get("pid"), m.get("tid"), e.get("start_utc"),
               (e.get("home") or {}).get("team_id"), (e.get("away") or {}).get("team_id"))
        if (e.get("started") or e.get("locked") or e.get("status") != "scheduled"
                or not _starter_clock(key[3]) or key[3] <= now
                or m.get("st") not in _NBA_ROTATION_STATS):
            continue
        _, sc, mkc, lean, held, grade = _read_of(d, m, q)
        if not sc or sc.get("model") != "sm-1":
            continue
        fid = sc.get("fid") or (q.get("lr") or {}).get("f")
        f = (d.get("fc") or {}).get(fid) or {}
        r = f.get("rotation")
        if not isinstance(r, dict) or r.get("role") != "starter" or r.get("model") != _NBA_STARTER_MODEL:
            continue
        starter, at = r.get("starter_at"), r.get("at")
        # Same lineup may have been confirmed several times. A later return
        # to the five has its own observation and must keep the newer point.
        if not (_starter_clock(starter) and _starter_clock(at) and starter <= at <= now):
            continue
        control = _starter_control(m, q, f, fid, r)
        q = dict(q, _starter_control=control)
        # Never publish a new side. Keep every pre-existing hold and any
        # zero-stake limit. A conflicting recommendation cannot survive.
        if (held is None and not (q.get("x") or {}).get("b")
                and (control is None or (lean and lean_of(dict(sc, mu=control), q["l"], "nba") != lean))):
            q["x"] = {"b": "starter_change", "v": "nba-starters-1", "wh": "cw-1204b",
                      "t": "The starting lineup changed. Waiting for a new forecast."}
        if _superseded(notices, key, starter, at):
            cands[i] = d, m, q
        elif pending is not None:
            # A partial response may bring news but lose a whole platform.
            # Retain a small delta for each eligible row, not the whole board.
            # Only a potential new hold needs the original quote context.
            hold, revision = None, None
            if (q.get("x") or {}).get("b") == "starter_change":
                market = {k: m[k] for k in ("e", "k", "pid", "n", "tid", "tm", "st", "nv") if k in m}
                if mkc:
                    market["mk"] = {"l": q["l"], "c": mkc}
                hold = ({"events": {eid: e}, "fc": {fid: f}}, market, q)
            else:
                text = HOLD_DETAIL.format(LG="NBA") if held == "" else held
                revision = _starter_rev(read_rev(lean, sc, text, grade), control)
            pending.append((key, starter, at, m["k"], m["st"], q["p"], q["r"], q["l"], control, revision, hold))


def _retained_starters(s, notices):
    """On a failed platform read only a verified withdrawal may change the last good data."""
    out = dict(s, starter_notices=notices)
    added = set(notices).difference(s.get("starter_notices", ()))
    if not added or not s.get("starter_replay"):
        return out
    changed, cut = {}, {}
    for key, starter, at, market, stat, book, rid, line, control, revision, hold in json.loads(gzip.decompress(s["starter_replay"])):
        if not _superseded(added, tuple(key), starter, at):
            continue
        ident = book, row_id_of(book, rid)
        old = s["index"].get(ident)
        if old is None:
            if book in (s.get("cut") or {}):
                cut[(book, market, rid, line)] = {"_starter_control": control, **({"x": hold[2]["x"]} if hold else {})}
            continue
        if (old["e"], old["pid"], old["st"], old["l"], old["r"]) != (key[0], key[1], stat, line, rid):
            continue
        rec = json.loads(old["rec"])
        if hold:
            new, x = record_of("nba", *hold, {})
            rec["scout"] = new["scout"]
            rec.pop("parity", None)
            board_parity.attach(rec)
            payout_modifiers.attach(rec)       # A retained quote must lose the withdrawn side's edge too.
            x["books"] = old["books"]
        else:
            # Keep the previous hold, chances, quote, move and history exactly
            # as displayed, even if a website flag has since changed.
            sc = rec["scout"]
            for k in ("rotation", "projection_at", "projection_model"):
                sc.pop(k, None)
            sc.update(projection=control, read_rev=revision, lineup_changed=True)
            x = dict(old, mu=control, read_rev=revision)
        x["rec"] = json.dumps(rec, separators=(",", ":")).encode()
        changed[ident] = x
    if changed:
        # Index order is board order. Splice just the changed records from
        # the same compact encoding, without parsing thousands of other rows.
        raw, chunks, offset = s["body"], [], 0
        for ident, old in s["index"].items():
            if ident in changed:
                pos = raw.index(old["rec"], offset)
                chunks.extend((memoryview(raw)[offset:pos], changed[ident]["rec"]))
                offset = pos + len(old["rec"])
        chunks.append(memoryview(raw)[offset:])
        out.update(index=quote_identity.published({**s["index"], **changed}), body=b"".join(chunks))
    if cut:
        out["starter_cut"] = {**s.get("starter_cut", {}), **cut}
    if changed or cut:
        out["gen"] += 1
    return out


def _part(srv, lg, part, etag):
    try:
        return call(srv, "/api/sports/board", {"league": lg, "part": part}, etag=etag)
    except Down:
        if part == "primary":
            raise
        return None, None                       # secondary markets or hit rates missing: None = this part's read failed


KEEP_MIN = 20       # site audit N2: a pick'em platform that held at least this many lines and comes back with none is a failed read
PART_KEEP_S = 10 * 60   # a secondary part (more markets / hit rates) down longer than this past its last good read: built without it


def _keep_last(s, counts):
    """Owner site audit 2026-11-06 N2 (NBA board went to "0 players · 0 lines" until Refresh): a refresh that came back without a
    pick'em platform's lines (PrizePicks or Underdog from many lines to none, the whole board empty included) keeps the last good
    snapshot instead of replacing it, while that snapshot is under STALE_S old (its own board time); after that the new answer is
    taken as it is, so a slate that really emptied never freezes the board. Transient-failure rule: a failed read never becomes
    the board. (A secondary part that failed never holds the primary lines back: see _part_or_last.)"""
    if s["body"] is None:
        return False
    t = _snap_t(s["as_of"], s.get("built_at"))
    if t is None or (datetime.now(timezone.utc) - t).total_seconds() > STALE_S:
        return False
    for p, n in (s.get("counts") or {}).items():
        if p in PICKEM and n >= KEEP_MIN and not counts.get(p):
            if s.get("source_due") is not None and time.time() >= s["source_due"]:
                # An entirely locked book is not a transient loss of coverage.
                if not any(not (cutoff := _ts(x.get("lock_utc") or x.get("start"))) or cutoff.timestamp() > time.time()
                           for (book, _), x in s["index"].items() if book == p):
                    continue
            return True
    return False


def _part_or_last(s, name, doc, now):
    """-> (this build's copy of a secondary part, the time it was read). Site audit N2 review: when the more-markets or hit-rate
    part fails, the primary lines read in the same build are still served at once (a moved or pulled line is never held back);
    only the failed part is the last good copy, read under PART_KEEP_S ago (hit rates are keyed by line, so a kept copy never
    puts one line's counts on another). Past that the board is built without it, as before. A failed read is never kept.
    The last good copy is held compressed (_pack: a few hundred KB per part, not the parsed doc), unpacked only on a failure."""
    if doc is not None:
        return doc, now
    last = (s.get("parts") or {}).get(name)
    if last and now - last[1] < PART_KEEP_S:
        return json.loads(gzip.decompress(last[0])), last[1]
    return None, None


def _pack(s, name, doc, at):
    """(compressed doc, read time) of a part for the next build; a part kept from earlier keeps its own blob (no re-pack)."""
    last = (s.get("parts") or {}).get(name)
    if last and last[1] == at:
        return last
    return gzip.compress(json.dumps(doc, default=str, separators=(",", ":")).encode(), 1), at


# Site audit N7 (Filters > Line moved showed 0 of 5,641 NBA lines): the sports board carries no opening line, so this server
# notes the first standard line it saw per platform / event / player / stat / period and the time it last changed. A line that
# differs from that first sighting carries moved_from (that line) and moved_at, as the CS2 board does from its own open_line.
# Only moves Grader itself observed (a restart starts again from the lines then on the board); display only, never a grade
# input. Bounded: markets whose start is more than MOVES_KEEP_S past leave, and at most MOVES_MAX per league are held.
MOVES_KEEP_S = 6 * 3600
MOVES_MAX = 4 * MAX_RECORDS
_MOVES = {}


def _move_key(rec, x):
    return (x["p"], x["e"], x["pkey"], x["st"], x["scope"]) if rec["market"]["line_type"] == "standard" else None


def _note_move(lg, rec, x, now_iso, seen):
    k = _move_key(rec, x)
    if k is None or seen.get(k, 0) != 1:             # two standard lines on one platform market: no single opening line
        return
    line = x["l"]
    moves = _MOVES.setdefault(lg, {})
    m = moves.get(k)
    if m is None:
        m = moves[k] = {"open": line, "line": line, "at": None, "start": x.get("start")}
    elif m["line"] != line:
        m.update(line=line, at=now_iso, start=x.get("start"))
    if m["open"] != line:
        rec["offer"]["moved_from"], rec["offer"]["moved_at"] = m["open"], m["at"]


def _prune_moves(lg, now):
    moves = _MOVES.get(lg) or {}
    cut = now - timedelta(seconds=MOVES_KEEP_S)
    for k in [k for k, m in moves.items() if (_ts(m.get("start")) or now) < cut]:
        moves.pop(k, None)
    if len(moves) > MOVES_MAX:
        for k in sorted(moves, key=lambda k: str(moves[k].get("start") or ""))[:len(moves) - MOVES_MAX]:
            moves.pop(k, None)


def _candidates(head, more, alias=None):
    """Every board row of the two parts in feed order: (doc for its events, market, quote) for each full-game quote with a line
    and a start. -> (candidates, the per-platform-market count of standard lines). The count covers every candidate, kept or
    not, so a market that lists two standard lines never reads as one moved line when the cap keeps only one of them."""
    cands, seen, best = [], {}, {}
    for doc in (head, more or {}):
        d = doc if doc.get("events") else head
        events = d.get("events") or {}
        for m in doc.get("markets") or []:
            if not full_game_key(m.get("k")):
                continue                                # S1/S2: quarter / half lines are not full-game board rows
            ev = events.get(m.get("e")) or {}
            if not ev.get("start_utc"):
                continue
            for q in m.get("q") or []:
                if q.get("l") is None:
                    continue
                # sweep-1212 (NFL PP Kyle Pitts rec 2.5 twice): one row per platform + record key + line type - two feed offers
                # of one line (a re-listed projection) keep the most recently seen, ties by feed offer id
                k = (q.get("p"), m.get("e"), _norm(m.get("pid")), m.get("st"), _line6(q.get("l")), line_type_of(q))
                j = best.get(k)
                if j is None:
                    best[k] = len(cands)
                    cands.append((d, m, q))
                elif _dup_rank(q) > _dup_rank(cands[j][2]):
                    drop, cands[j] = cands[j][2], (d, m, q)
                    _alias(alias, drop, q)
                else:
                    _alias(alias, q, cands[j][2])
    for d, m, q in cands:
        if line_type_of(q) == "standard":
            k = (q.get("p"), m.get("e"), _norm(m.get("pid")), m.get("st"), "full_game")
            seen[k] = seen.get(k, 0) + 1
    return cands, seen


def _alias(alias, drop, keep):
    """{(platform, dropped row id): kept row id} - a slip leg still naming the dropped row resolves to the kept one (check_leg)."""
    if alias is not None:
        p = drop.get("p")
        a, b = row_id_of(p, drop.get("r")), row_id_of(keep.get("p"), keep.get("r"))
        if a != b:
            alias[(p, a)] = b
            for k, v in list(alias.items()):        # an earlier dropped row that pointed at this one now points at the kept row
                if v == a and k[0] == p:
                    alias[k] = b


def _dup_rank(q):
    """Which of two feed offers of one board line stays: the later seen_at, then the larger feed offer id (numeric ids by
    value: a longer id first), so the kept row never depends on feed order."""
    t = _ts(q.get("t"))
    oid = offer_id(q.get("r"), q.get("p"))
    return (t.timestamp() if t else 0.0, len(oid), oid)


def _num_or(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _sided_rank(doc, m, q):
    """boardfix-1130 review: over the cap, a sportsbook / exchange row the Grader reads leaves after the ones it does not.
    0 a letter A / B / C, 1 Lean, 2 a side without a letter or an n4s-1 side with no positive edge (0U), 3 no side - from
    _read_of, the same read record_of shows."""
    _, _, _, lean, _, grade = _read_of(doc, m, q)
    x_ = q.get("x") or {}
    if lean and x_.get("ga") and isinstance(x_.get("ga0"), dict):
        return 3 if x_["ga0"].get("b") else 1   # ga-1: an opened letter keeps the base quote's place (held / Lean)
    if lean and (x_.get("pe") is False or x_.get("pb")):
        return 2                            # n4s-1 / pb-1: a side kept with no stake (0U) ranks with unlettered sides
    if grade in ("A", "B", "C"):
        return 0
    if grade == "Lean":
        return 1
    return 2 if lean else 3


def _select(cands):
    """(keep, omitted) of _select_full - see there."""
    keep, omitted, _ = _select_full(cands)
    return keep, omitted


def _is_alt(q):
    """A book's alternate line (a ladder rung or a named alternate), not its main line."""
    v = q.get("v")
    return v not in ORDINARY_V or v == "ladder_rung"


def _select_full(cands):
    """boardfix-1130 (verification 2026-11-30 19:24Z: 6,524 current NBA quotes, the first 6,000 in feed order kept, 66 PrizePicks
    and 63 Underdog lines never reached members). -> (indexes of the candidates to build, what was left out, the left-out
    candidate indexes most useful first) - (None, None, []) when every candidate fits under MAX_RECORDS, so a board under the
    cap is built exactly as before.

    Over the cap the choice never depends on feed order:
      - every PrizePicks / Underdog line is kept (bounded only by PICKEM_MAX = MAX_RECORDS, ~6x any slate: then the latest
        starts leave, counted);
      - the sportsbook / exchange rows fill what is left of MAX_RECORDS, most useful first: a game not yet started; then
        (audit-nbacap-1210) a prop's primary line - a prop no pick'em app lists keeps one book's main line (a listed prop's
        primary line is its pick'em line, always kept), so no prop leaves the board while extra-book quotes and alternates
        stay; a row the Grader reads (letter A / B / C, then Lean, then a side without a letter - review 2026-11-30: lettered
        Bovada rows were left out while unsided rows stayed); the book's line at a PrizePicks / Underdog line of the same
        player and stat; then each book's main line, then its nearest line to that line (or, for a prop no pick'em app lists,
        to the books' main lines), one per book and prop before any second one; then further rungs (alternates first out) by
        distance; ties by start, event, player, stat, platform, line, quote id.
    What is left out is counted per platform (the snapshot and the board body carry it), never silent; the left-out book rows
    stay readable on that book's own tab (_cut_pack, workspace_books.cut_page)."""
    if len(cands) <= MAX_RECORDS:
        return None, None, []
    pick_lines, main_lines = {}, {}
    for d, m, q in cands:
        k = (m.get("e"), m.get("pid"), m.get("st"))
        if q.get("p") in PICKEM:
            pick_lines.setdefault(k, set()).add(_num_or(q["l"]))
        elif not _is_alt(q):
            main_lines.setdefault(k, set()).add(_num_or(q["l"]))

    def when(d, m):
        ev = (d.get("events") or {}).get(m.get("e")) or {}
        return (1 if ev.get("started") or ev.get("locked") else 0), str(ev.get("start_utc") or "")

    def ident(m, q):
        return (str(m.get("e")), str(m.get("pid")), str(m.get("st")), str(q.get("p")), _num_or(q["l"]), str(q.get("r")))

    picks, extras = [], []
    for i, (d, m, q) in enumerate(cands):
        go, start = when(d, m)
        if q.get("p") in PICKEM:
            picks.append(((go, start) + ident(m, q), i))
            continue
        k = (m.get("e"), m.get("pid"), m.get("st"))
        ref = pick_lines.get(k) or main_lines.get(k)
        line = _num_or(q["l"])
        dist = min(abs(line - r) for r in ref) if ref else 0.0
        # [0 go, 1 primary, 2 sided, 3 at pick line, 4 n-th of book+prop, 5 alternate, 6 dist, 7 start, 8 ident, 9 (platform, prop), 10 index]
        extras.append([go, 1, _sided_rank(d, m, q), 0 if (dist == 0 and k in pick_lines) else 1, 0, 1 if _is_alt(q) else 0, dist,
                       start, ident(m, q), (q.get("p"), k), i])
    by_prop, bare = {}, {}
    for row in extras:
        by_prop.setdefault(row[9], []).append(row)
        if row[9][1] not in pick_lines:
            bare.setdefault(row[9][1], []).append(row)
    for rows in by_prop.values():                   # n-th line of this book for this prop: its main line, then the nearest
        rows.sort(key=lambda r: (r[5], r[6], r[8]))
        for n, row in enumerate(rows):
            row[4] = n
    for rows in bare.values():                      # a prop no pick'em app lists: one book's main line is its primary line
        mains = [r for r in rows if not r[5]] or rows
        min(mains, key=lambda r: (r[2], r[6], r[8]))[1] = 0
    picks.sort()
    extras.sort(key=lambda r: (r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8]))
    picks_kept = picks[:PICKEM_MAX]
    n_extra = max(0, MAX_RECORDS - len(picks_kept))
    keep = {i for _, i in picks_kept} | {r[10] for r in extras[:n_extra]}
    left = [i for _, i in picks[PICKEM_MAX:]] + [r[10] for r in extras[n_extra:]]
    by_platform = {}
    for i in left:
        p = cands[i][2].get("p")
        by_platform[p] = by_platform.get(p, 0) + 1
    if not by_platform:
        return None, None, []
    return keep, {"records": sum(by_platform.values()), "limit": MAX_RECORDS, "by_platform": dict(sorted(by_platform.items()))}, left


# audit-nbacap-1210: the book rows the cap leaves out stay readable on that book's own tab, compressed - one blob per platform
# holding its left-out quotes (most useful first), their markets without the quote lists, and only the events, forecasts, stat
# names and hit-rate rows those quotes read. workspace_books.cut_page builds CUT_PAGE of them per read; the main board never
# carries them. Measured on a 14,000-quote synthetic slate: see tests/test_audit_nbacap_1210.py (bytes held per left-out row).
def cut_platform_ok():
    """platform -> True when an enabled book tab reads it (book_providers: a sports-service provider whose flag is on). Rows of a
    platform no tab shows (Polymarket, Kalshi) are counted on the board and not kept."""
    import book_providers as bp
    plats, prefixes = set(), []
    for pid in bp.enabled_ids():
        p = bp.providers()[pid]
        if p.get("source") != "sports_service":
            continue
        plats.update(p.get("platforms") or ())
        if p.get("platform_prefix"):
            prefixes.append(p["platform_prefix"])
    return lambda plat: isinstance(plat, str) and (plat in plats or any(plat.startswith(x) for x in prefixes))


def _cut_pack(cands, left, view):
    """{platform: (gzip blob, rows)} of the left-out book candidates a book tab shows, or None when there are none."""
    if not left:
        return None
    try:
        ok = cut_platform_ok()
    except Exception:                               # noqa: BLE001 - no tab config readable: nothing kept, the count still stands
        return None
    groups = {}
    for i in left:
        d, m, q = cands[i]
        if q.get("p") in PICKEM or not ok(q.get("p")):
            continue                                # pick'em past PICKEM_MAX (never seen) or a platform with no tab: counted only
        g = groups.setdefault(q.get("p"), {"events": {}, "fc": {}, "stats": {}, "view": {}, "markets": [], "rows": [], "_m": {}})
        mi = g["_m"].get(id(m))
        if mi is None:
            mi = g["_m"][id(m)] = len(g["markets"])
            g["markets"].append({k: v for k, v in m.items() if k != "q"})
            if m.get("k") in view:
                g["view"][m["k"]] = view[m["k"]]
        ev = (d.get("events") or {}).get(m.get("e"))
        if ev is not None:
            g["events"][m.get("e")] = ev
        st = (d.get("stats") or {}).get(m.get("st"))
        if st is not None:
            g["stats"][m.get("st")] = st
        fc = d.get("fc") or {}
        for f in (q.get("f"), (q.get("lr") or {}).get("f")):
            if f and f in fc:
                g["fc"][f] = fc[f]
        g["rows"].append([mi, q])
    out = {}
    for p, g in groups.items():
        g.pop("_m")
        out[p] = (gzip.compress(json.dumps(g, default=str, separators=(",", ":")).encode(), 1), len(g["rows"]))
    return out or None


def cut_rows(snap, platform):
    """([(doc, market, quote)], hit-rate view rows) of one platform's left-out rows in this snapshot, most useful first."""
    c = ((snap or {}).get("cut") or {}).get(platform)
    if not c:
        return [], {}
    g = json.loads(gzip.decompress(c[0]))
    d = {"events": g.get("events") or {}, "fc": g.get("fc") or {}, "stats": g.get("stats") or {}}
    ms = g.get("markets") or []
    rows = [(d, ms[mi], q) for mi, q in g.get("rows") or []]
    if snap.get("starter_cut"):
        patch = snap["starter_cut"]
        rows = [(d, m, dict(q, **patch.get((platform, m.get("k"), q.get("r"), q.get("l")), {}))) for d, m, q in rows]
    return rows, g.get("view") or {}


def cut_count(snap, platform):
    """How many of this platform's rows the cap left out of the snapshot (0 when none)."""
    c = ((snap or {}).get("cut") or {}).get(platform)
    return c[1] if c else 0


# The sports service keeps up to two nearby Kalshi contracts per player market in kn,
# outside q. They have their own strikes and never become candidates, quotes on another
# line, cards, movements, grades or picks. The hub cannot import the sports worker.
EXCHANGE_ROW_LIMIT = 1024
EXCHANGE_LOOK_S, EXCHANGE_RENEW_S = 60, 300        # a published board: how often newer Kalshi readings are looked for, and may renew it for moved prices
_KALSHI_SERIES = {
    "nba": {"PTS": "points", "REB": "rebounds", "AST": "assists", "3PT": "threes", "PRA": "pra",
            "PR": "pr", "PA": "pa", "RA": "ra", "STL": "steals", "BLK": "blocks"},
    "nfl": {"PASSYDS": "pass_yds", "PASSATT": "pass_att", "PASSCOMP": "pass_cmp", "PASSTDS": "pass_td",
            "PASSINT": "pass_int", "RSHYDS": "rush_yds", "RSHATT": "rush_att", "REC": "rec",
            "RECYDS": "rec_yds", "RRYDS": "rush_rec_yds"},
}
_KALSHI_ID = re.compile(r"offer:kalshi:kalshi:KX(NBA|NFL)([A-Z0-9]+)-[0-9]{2}[A-Z]{3}[0-9]{2}[A-Z0-9]+-"
                        r"[A-Z0-9]+-([1-9][0-9]{0,4}):r[1-9][0-9]*:[a-f0-9]{10}")


def _exchange_on():
    import market_column
    import ui_v3
    return os.getenv("SCOUT_RESEARCH_1220") != "0" and market_column.enabled() and ui_v3.ui_v3_default()


def _exchange_time(value):
    # Compact t is our last confirmed sighting. Never substitute the build time,
    # a different rung's time, or Kalshi's contract metadata update time.
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)", value):
        return _ts(value)
    return None


def _exchange_followed():
    """Can a newer price than the sports service's own reach these rows? Only with the owner's switch, or with Kalshi's live stream, which
    needs its key. Else a board keeps nothing for one, is priced once and only loses its rows by age, as before both."""
    try:
        import book_providers
        return _KALSHI_FEED["key"] or book_providers.kalshi_newest() or book_providers.kalshi_streaming()
    except Exception:                               # noqa: BLE001 - the newer price is optional, the board is not
        return False


def _exchange_live(lg, now, stream=True):
    """This service's own newest readings of the Kalshi contracts (book_providers.kalshi_reading, the reader of the Kalshi tab). The sports service
    reads the same contracts far less often (Dec 30, 2026: its NFL prices were 9 hours old while this reader's were 5 minutes old), so
    its contract rows left the board after 15 minutes. No request is made here. Without SCOUT_KALSHI_NEWEST_1230=1: the sports service's own,
    and Kalshi's live stream over them where it runs."""
    try:
        import book_providers
        return book_providers.kalshi_reading(lg, now.timestamp(), stream)
    except Exception:                               # noqa: BLE001 - the newer price is optional, the board is not
        return _NO_READING


_NO_READING = {}, lambda ticker, seen: (False, None), None


def _exchange_newest(rec, q, live, now):
    """The same contract (exact ticker and line) with the newer of the two readings, None if this service's own list has no sound price for
    it (book_providers._kalshi_verdict) or names another player, team or game (the Kalshi tab's own match). Price, offered sides
    and that reading's own time change together; identity, holds and availability stay the sports service's."""
    ticker, seen = _exchange_ticker(q), _exchange_time(q["t"])
    o = live[0].get(ticker)
    if live[1](ticker, max(seen.timestamp() if seen else 0, (o or {}).get("observed_at") or 0))[0]:
        return None
    if not o:
        return q
    import book_providers
    import workspace_books
    if o.get("line") != q["l"] or workspace_books.match(workspace_books.subjects([rec]), o, book_providers.providers()["kalshi_props"].get("match"))[0] is None:
        return None
    at = o.get("observed_at")
    if not _nn(at) or not 0 < at <= now.timestamp() or (seen and seen.timestamp() >= at):
        return q
    ask, no = (v["price"] if (v := o.get(side) or {}).get("offered") is True else None for side in ("over", "under"))
    if any(v is not None and not _nn(v) for v in (ask, no)):
        return q
    k = [None if no is None else round(1 - no, 4), None if ask is None else round(ask, 4)]
    offered = [int(ask is not None), int(no is not None)]
    if not _exchange_price_ok(k, offered):          # the sports service's own rules for a contract's price, unchanged
        return q
    return dict(q, k=k, o=offered, t=datetime.fromtimestamp(int(at), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))


def _exchange_ticker(q):
    return q["r"][len("offer:kalshi:kalshi:"):].rsplit(":", 2)[0]


def _exchange_price_ok(k, o):
    """YES [bid, ask] and [over, under] offered: every number a price, never crossed, and each offered side with its own ask."""
    (bid, ask), (over, under) = k, o
    return not (any(v is not None and (not _nn(v) or not 0 <= v <= 1 or round(v, 4) != v) for v in (bid, ask))
                or (bid is not None and ask is not None and bid >= ask)
                or any(type(v) is not int or v not in (0, 1) for v in (over, under)) or not (over or under)
                or any(on and not 0 < (_exchange_ask(k, i) or 0) < 1 for i, on in enumerate((over, under))))


def _exchange_row(lg, doc, m, q, now):
    """-> (row, the contract's quote, when the game or the contract ends it whatever the price's age), or None."""
    event, player, stat = m["e"], m["pid"], m["st"]
    if (not re.fullmatch(lg + r":espn:[1-9][0-9]*", event)
            or not re.fullmatch(lg + r":player:espn:[1-9][0-9]*", player)
            or not stat or m["k"] != f"{event}|{player}|{stat}|full_game" or not m["n"].strip()):
        return None
    ev = doc["events"][event]
    if ev["status"] != "scheduled" or ev["started"] is not False or ev["locked"] is not False:
        return None
    teams = (ev["home"]["team_id"], ev["away"]["team_id"])
    if not m.get("tid") or m["tid"] not in teams or teams[0] == teams[1]:
        return None
    club = ev["home"] if teams[0] == m["tid"] else ev["away"]
    if m.get("tm") and club.get("abbr") and team_code(lg, m["tm"]) != team_code(lg, club["abbr"]):
        return None
    if (q.get("p") != "kalshi" or q.get("v") != "ladder_rung" or q.get("d") or q.get("m")
            or str((q.get("x") or {}).get("b", "")).startswith("av_")):
        return None
    match = _KALSHI_ID.fullmatch(q["r"])
    if (not match or match[1] != lg.upper() or _KALSHI_SERIES[lg].get(match[2]) != stat
            or not _nn(q["l"]) or q["l"] != int(match[3]) - 0.5):
        return None
    # Sports filters for open offers before compacting. k is the YES [bid, ask],
    # never a decimal price. A NO ask is 1 - the YES bid on this exact contract.
    if not isinstance(q["k"], list) or not isinstance(q["o"], list):
        return None
    if not _exchange_price_ok(q["k"], q["o"]):
        return None
    seen, start = _exchange_time(q["t"]), _exchange_time(ev["start_utc"])
    if not seen or seen > now or not start:
        return None
    end = start
    for item in (ev, m, q):
        if (item.get("active") is False or any(item.get(k) for k in ("halted", "expired", "closed", "suspended"))
                or (item is not ev and item.get("status", "open") not in ("active", "open", "trading"))
                or item.get("availability", "open") != "open"):
            return None
        for key in ("lock_utc", "expires_at", "close_time"):
            if key in item:
                stamp = _exchange_time(item[key])
                if stamp is None:
                    return None
                end = min(end, stamp)
    if end <= now:
        return None
    # Reuse the canonical identity and price encoding only. No fc, line read,
    # signal, market consensus, payout modifiers or recommendation can cross.
    price = {k: q[k] for k in ("r", "p", "v", "l", "o", "k", "t")}
    rec, _ = record_of(lg, doc, dict(m, mk=None), price, {})
    rec["exchange_only"] = True
    reason = "This exchange contract is shown for price comparison only."
    rec["scout"]["hold"] = {"label": "View only", "reason": reason, "short": "View only"}
    rec["scout"]["validation"] = {"kind": "research", "label": "View only", "detail": reason}
    return rec, price, end


def _exchange_priced(contracts, live, now, limit=None):
    """The rows members get: every contract at its newest reading, each only while that reading is under 15 minutes old."""
    import market_column
    out = []
    for rec, q, stop in contracts:
        try:
            q = _exchange_newest(rec, q, live, now)
        except Exception:                             # noqa: BLE001 - one odd contract has no price; the others keep theirs
            q = None
        if q is None:
            continue
        seen = _exchange_time(q["t"])
        closes = live[1](_exchange_ticker(q), seen.timestamp())[1]
        end = min(stop, seen + timedelta(seconds=market_column.FRESH_S))
        if closes:                                       # a hard end, read again or not
            end = min(end, datetime.fromtimestamp(closes, timezone.utc))
        if end <= now:
            continue
        o = dict(rec["offer"], seen_at=q["t"], over=_side_prices(q, 0), under=_side_prices(q, 1), expires_at=end.isoformat().replace("+00:00", "Z"),
                 revision="d-" + _hash(q["r"], q["l"], q["o"], q["k"]))
        out.append(dict(rec, offer=o))
        if len(out) == (limit or EXCHANGE_ROW_LIMIT):
            break
    return out


def _exchange_keep(contracts):
    """The board's contracts for the next expiry, small: a full slate is about 0.2 MB."""
    return zlib.compress(json.dumps([(r, q, e.timestamp()) for r, q, e in contracts], separators=(",", ":")).encode(), 1) if contracts else None


def _exchange_kept(blob):
    return [(r, q, datetime.fromtimestamp(e, timezone.utc)) for r, q, e in json.loads(zlib.decompress(blob))] if blob else []


_CONTRACTS = {}                                    # league -> (the board's kept contracts, {(prop key, line): ticker})


def exchange_tickers(lg, snap, stream=False):
    """{(prop key, line): Kalshi ticker} of the contracts of this board, worked out once per board build. {} with the newest readings off,
    except for the live stream (stream=True), which only touches lines without a letter."""
    import book_providers
    kept = (snap or {}).get("exchange_kept")
    if not kept or not book_providers.kalshi_newest() and not (stream and book_providers.kalshi_streaming()):
        return {}
    hit = _CONTRACTS.get(lg)
    if not hit or hit[0] is not kept:
        from workspace_market_edge import prop_key
        hit = _CONTRACTS[lg] = kept, {(prop_key(r), q["l"]): _exchange_ticker(q) for r, q, _ in _exchange_kept(kept)}
    return hit[1]


def exchange_now(lg, snap, now, stream=True):
    """[(ticker, row)] of this board's contracts at their newest reading, for its cards. stream=False: without Kalshi's live stream."""
    names = exchange_tickers(lg, snap, stream)
    if not names:
        return []
    at = datetime.fromtimestamp(now, timezone.utc)
    rows = _exchange_priced(_exchange_kept(snap["exchange_kept"]), _exchange_live(lg, at, stream), at, 2 * EXCHANGE_ROW_LIMIT)
    from workspace_market_edge import prop_key
    return [(names.get((prop_key(r), r["offer"]["line"])), r) for r in rows]


def _exchange_listed(lg, snap, rec, books):
    """A card's other prices without the Kalshi contracts this service has since read as gone or that closed. Nothing is priced anew."""
    if not any(b["platform"] == "kalshi" for b in books):
        return books
    import book_providers
    from workspace_market_edge import prop_key
    names, pk, now = exchange_tickers(lg, snap, True), prop_key(rec), time.time()
    return [b for b in books if b["platform"] != "kalshi" or not book_providers.kalshi_gone(
        names.get((pk, b["line"])), t.timestamp() if (t := _ts(b["seen_at"])) else 0, now)]


def _exchange_rows(lg, head, more, now):
    return _exchange_priced(_exchange_contracts(lg, head, more, now), _exchange_live(lg, now), now)


def _exchange_contracts(lg, head, more, now):
    """Only the service's own matched, open contracts on this build. A direct
    Kalshi record in q wins. Ambiguous tickers or market/line pairs are dropped."""
    import market_column
    rows, seen, duplicates, followed = [], set(), set(), _exchange_followed()
    for doc in (head, more or {}):
        if (doc.get("league") != lg or doc.get("as_of") != head.get("as_of")
                or doc.get("built_at") != head.get("built_at")):
            continue
        for m in doc.get("markets") or ():
            for q in m.get("q") or ():
                try:
                    if q.get("p") == "kalshi":
                        duplicates.add(row_id_of("kalshi", q.get("r")))
                        duplicates.add((m.get("k"), q.get("l")))
                except (AttributeError, TypeError, ValueError):
                    continue
            kn = m.get("kn")
            if not (isinstance(kn, list) and 0 < len(kn) <= 2 and type(m.get("kr")) is int and len(kn) <= m["kr"]):
                continue
            for q in kn:
                try:
                    if q.get("p") != "kalshi":
                        continue
                    # Reject collisions before checking freshness or availability.
                    # A conflicting closed revision cannot revive an open one.
                    rid, line = row_id_of("kalshi", q["r"]), (m["k"], q["l"])
                    for key in (rid, line):
                        if key in seen:
                            duplicates.add(key)
                        seen.add(key)
                    rec = _exchange_row(lg, doc, m, q, now)
                except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                    continue  # A bad optional contract never breaks the pick'em board.
                if rec and (followed or (now - _exchange_time(q["t"])).total_seconds() < market_column.FRESH_S):     # an old price waits for a newer one, if one can come
                    rows.append((rid, line, rec))
    return [rec for rid, line, rec in rows if rid not in duplicates and line not in duplicates][:2 * EXCHANGE_ROW_LIMIT]


def _exchange_shown(rows):
    """{side for sale: the price version of its row}."""
    return {f'{r["offer"]["offer_id"]} {side}': r["offer"]["revision"] for r in rows for side in ("over", "under") if r["offer"][side]["offered"]}


def _exchange_due(rows):
    return min((_ts(r["offer"]["expires_at"]).timestamp() for r in rows), default=None)


def _exchange_closed(lg, since, now):
    """Has a contract's own close time passed since the last look? The board does not carry it, so it is asked at every read (no scan)."""
    try:
        import book_providers
        return book_providers.kalshi_closed(lg, since, now)
    except Exception:                               # noqa: BLE001 - then at the next look, within a minute
        return False


def _expire_exchanges(lg):
    """Even a retained board or a 304 can cross a contract's expiry. Then the contracts of this board are priced again from this
    service's own newest reading. No provider call or full board decode. Between two expiries: at once when a contract's close time passes;
    with a newer reading at once (looked at once a minute) when a shown contract or one side of it is gone or no row is left, and every five minutes when only prices moved. A board that has no
    Kalshi contracts is never renewed here."""
    s, now = _SNAP[lg], time.time()
    due, kept = s.get("exchange_due"), s.get("exchange_kept")
    if due is None and not kept:
        return s
    enabled = _exchange_on()
    ended = due is not None and (not enabled or now >= due)
    closed = not ended and enabled and kept and _exchange_closed(lg, s.get("exchange_looked", 0), now)
    if not ended and not closed and (not enabled or not kept or 0 <= now - s.get("exchange_looked", 0) < EXCHANGE_LOOK_S):
        return s
    s["exchange_looked"] = now
    prefix, key, tail = s["body"].rpartition(b',"exchange_rows":')
    if not key:                                     # no row on it now: the list goes before the closing brace
        prefix, key = s["body"][:-1], b',"exchange_rows":'
    rows, mark = [], None
    if enabled and kept:
        at = datetime.fromtimestamp(now, timezone.utc)
        live = _exchange_live(lg, at)
        mark = live[2]
        if not ended and not closed and mark == s.get("exchange_mark"):
            return s
        rows = _exchange_priced(_exchange_kept(kept), live, at)
        if not ended:
            old, new = s.get("exchange_shown") or {}, _exchange_shown(rows)
            if new == old:
                s["exchange_mark"] = mark
                return s
            if old and not set(old) - set(new) and 0 <= now - s.get("exchange_at", 0) < EXCHANGE_RENEW_S:
                return s
    elif enabled:
        rows = [r for r in json.loads(tail[:-1]) if _ts(r["offer"]["expires_at"]).timestamp() > now]
    body = prefix + (key + json.dumps(rows, separators=(",", ":")).encode() if rows else b"") + b"}"
    if _SNAP[lg] is s:
        _SNAP[lg] = dict(s, body=body, exchange_due=_exchange_due(rows), exchange_on=enabled, gen=s["gen"] + 1,
                         exchange_shown=_exchange_shown(rows), exchange_mark=mark, exchange_at=now)
    return _SNAP[lg]


def _poll_chain(s, now, stop=None):
    """Proof of consecutive unchanged reads. Never hold the board or its index."""
    at, gen, old = s.get("at"), s.get("gen"), s.get("_poll_chain")
    if gen is None or type(at) not in (float, int) or not 0 < at <= now:
        return None
    first = old[0] if old and old[1:] == (at, gen, s.get("stop")) else (at, s.get("stop"))
    return first, now, gen, stop


def _build(srv, lg):
    s = _expire_exchanges(lg)
    exchanges = _exchange_on()
    fresh = _feeds(s["as_of"], list(s["feeds"]), s.get("built_at"), s.get("src"))     # sched-launch-1210: per platform (a source can age alone)
    aging = any(f["state"] == "ok" and (fresh.get(p) or {}).get("state") != "ok" for p, f in s["feeds"].items())
    aging = aging or (s["body"] is not None and s.get("ua") != units_all.key())     # ua-1 toggled: every part read again
    aging = aging or (exchanges and s.get("exchange_on") is False)
    # po-1204: a quote on the served board has crossed the price-age limit since that build - read in full and hold it now
    aging = aging or (s.get("source_due") is not None and time.time() >= s["source_due"])
    aging = aging or (s["body"] is not None and s.get("price_due") is not None and price_age_hub_on() and time.time() >= s["price_due"])
    head, tag = call(srv, "/api/sports/board", {"league": lg, "part": "primary"}, etag=None if aging else s["etags"].get("primary"))    # an unchanged file that aged out is rebuilt to say so
    if head is _NOT_MODIFIED and s["body"] is not None:
        v_doc, v_tag = _part(srv, lg, "view", s["etags"].get("view"))
        if v_doc is _NOT_MODIFIED or not v_doc:
            now = time.time()
            # A missing view is not confirmation. Keep the normal board clock,
            # but only two unchanged responses can preserve a grading proof.
            chain = _poll_chain(s, now) if v_doc is _NOT_MODIFIED and not aging else None
            s.update(at=now, _poll_chain=chain)
            return 200, s["body"]
        head, tag = _part(srv, lg, "primary", None)
    else:
        v_doc, v_tag = _part(srv, lg, "view", None)
    if head is _NOT_MODIFIED:
        head, tag = _part(srv, lg, "primary", None)
    more, m_tag = _part(srv, lg, "more", None)
    t_read = time.time()
    v_doc, v_at = _part_or_last(s, "view", v_doc, t_read)
    more, m_at = _part_or_last(s, "more", more, t_read)
    if v_at != t_read:
        v_tag = None                                # a kept part is read in full again next build
    if m_at != t_read:
        m_tag = None
    view = (v_doc or {}).get("rows") or {}
    records, index, props, platforms, counts, built = [], {}, {}, {}, {}, []
    now = datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    alias = {}                                      # sweep-1212: (platform, dropped duplicate row id) -> kept row id
    cands, seen = _candidates(head, more, alias)
    # A previously published board can still be current when a single quote locks.
    # Filter after choosing the latest revision so a duplicate cannot replace it.
    source_due = None
    current = []
    for row in cands:
        if cut := _pickem_start(row[2]):
            if now >= cut:
                continue
            source_due = cut.timestamp() if source_due is None else min(source_due, cut.timestamp())
        current.append(row)
    cands = current
    del current
    cands = _without_old_books(cands, now)
    price_due = _price_age_pass(lg, cands, now) if price_age_hub_on() else None     # po-1204, before the cap ranks rows
    if lg == "nba":
        notices = _starter_notices(s, head, now_iso)
        pending = []
        _nba_starter_pass(head, cands, now_iso, notices, pending)
    keep, omitted, left = _select_full(cands)
    cut = _cut_pack(cands, left, view)              # audit-nbacap-1210: the left-out book rows, per book, compressed
    del left
    shared_books = {}                               # one (same, other) per market and line: every platform's quote at that line reads it
    for i, (d, m, q) in enumerate(cands):
        if keep is not None and i not in keep:
            continue
        rec, x = record_of(lg, d, m, q, view)
        board_parity.attach(rec)                    # 4.16 parity numbers, only while a SCOUT_PARITY_* row flag is on
        payout_modifiers.attach(rec)                # pmod-1: this line's modifier and each side's own break-even (display only)
        records.append(rec)
        built.append((rec, x))
        counts[q["p"]] = counts.get(q["p"], 0) + 1
        bk = (id(m), q.get("l"))
        if bk not in shared_books:
            shared_books[bk] = _book_rows(m.get("mk"), q.get("l"))
        x["books"] = shared_books[bk]
        index[(q["p"], x["rid"])] = x
        props.setdefault((x["e"], x["pkey"], x["st"], x["scope"]), []).append((q["p"], x["rid"]))
        platforms.setdefault(q["p"], {"label": book_label(q["p"]), "short": book_short(q["p"]), "slip": q["p"] in PICKEM, "kind": _kind(q["p"]),
                                      **({"types": [["standard", "Standard"], ["flex", "Flex"]] if q["p"] == "underdog" else [["power", "Power"], ["flex", "Flex"]]} if q["p"] in PICKEM else {})})
    del shared_books
    if lg == "nba" and (notices or s.get("starter_notices")) and _keep_last(s, counts):
        # Do not record moves from the rejected board or refresh source clocks.
        kept = _retained_starters(s, notices)
        if _SNAP[lg] is s:
            _SNAP[lg] = kept
        return 200, _SNAP[lg]["body"]
    import publication_watch
    audit = publication_watch.advance(s, records, time.time())
    n_built, records = len(built), None
    same = {}.setdefault
    from major_portraits import row as portrait_row
    for i in range(n_built):                        # site audit N7: after the whole board is read, so a doubled line is known
        rec, x = built[i]
        built[i] = x                                # mem-1223: a record leaves as soon as its bytes are made
        _note_move(lg, rec, x, now_iso, seen)
        # One private identity per player/fixture. The listing merge can
        # discard individual quotes before publishing the picture roster.
        portrait = portrait_row(rec)
        x["portrait"] = same(portrait, portrait)
        x["rec"] = json.dumps(rec, default=str, separators=(",", ":")).encode()
        for k, v in x.items():
            if v.__class__ is str:
                x[k] = same(v, v)                   # one game and one player lie on dozens of lines: each text once
    rec = same = None
    _prune_moves(lg, now)
    if _keep_last(s, counts):
        s["at"] = time.time()                       # the etags stay the last good build's: the next build reads every part again
        # po-1204: the kept body's price_due stays as it was - while it is kept every build reads every part anyway (old etags)
        return 200, s["body"]
    as_of = head.get("as_of") or head.get("built_at")
    src = _source_reads(cands)
    feeds = _feeds(as_of, [p for p in PICKEM if p in platforms], head.get("built_at"), src)
    out = {"sport": lg, "version": head.get("version"), "board_at": as_of, "feeds": feeds, "platforms": platforms}
    last = {}                                       # what follows the records
    if omitted:
        last["omitted"] = omitted                    # never silent: what the cap left out (extra-book rows only), absent when nothing was
    contracts = _exchange_contracts(lg, head, more if m_at == t_read else None, now) if exchanges else []
    followed = bool(contracts) and _exchange_followed()
    exchange_live = _exchange_live(lg, now) if followed else _NO_READING
    exchange_rows = _exchange_priced(contracts, exchange_live, now)
    exchange_kept, exchange_mark = _exchange_keep(contracts) if followed else None, exchange_live[2]
    del exchange_live
    del contracts
    if exchange_rows:
        last["exchange_rows"] = exchange_rows       # always last, outside records, indexes, platform counts and selection
    # the body is put together from the records' own bytes: one encoding of each, not two
    head_b, last_b = (json.dumps(v, default=str, separators=(",", ":")).encode() for v in (out, last))
    body = b"".join((head_b[:-1], b',"records":[', b",".join([x["rec"] for x in built]), b"]", b"," if last else b"", last_b[1:]))
    del out, last, built
    if s["body"] == body:
        body = s["body"]
    if lg == "nba":
        replay = gzip.compress(json.dumps(pending, separators=(",", ":")).encode(), 1) if pending else None
        s = dict(s, starter_notices=notices, starter_replay=replay, starter_cut={})
    _SNAP[lg] = dict(s, at=time.time(), body=body, index=quote_identity.published(index), props=props, publication_watch=audit, feeds=feeds, as_of=as_of, gen=s["gen"] + 1, injuries=head.get("injuries") or {},
                     images=head.get("images") if isinstance(head.get("images"), dict) else {},
                     exchange_on=exchanges, exchange_due=_exchange_due(exchange_rows), exchange_kept=exchange_kept,
                     exchange_mark=exchange_mark, exchange_shown=_exchange_shown(exchange_rows), exchange_at=time.time(), exchange_looked=time.time(),
                     av_events=_av_events_of(head),
                     built_at=head.get("built_at"), src=src,
                     ua=units_all.key(), price_due=price_due, source_due=source_due,
                     etags={"primary": tag, "view": v_tag, "more": m_tag}, counts=counts, omitted=omitted, cut=cut, alias=alias,
                     parts={k: _pack(s, k, d, at) for k, d, at in (("view", v_doc, v_at), ("more", more, m_at)) if d is not None})
    if records_count := len(index):
        try:
            import boot_boards
            boot_boards.save_major(lg, head, v_doc, more, t_read)
        except Exception:
            pass
    if lg in ("nba", "nfl") and os.environ.get("SCOUT_PREWARM_LISTINGS", "1") != "0" and os.environ.get("SPORTS_SERVICE_URL"):
        snap_now = _SNAP[lg]
        def _prewarm():
            try:
                import workspace_listings
                workspace_listings.view(srv, lg, snap_now)
            except Exception:
                pass
        threading.Thread(target=_prewarm, daemon=True).start()
    return 200, body


def build_boot_body(lg, head, v_doc, more, saved_at, now=None):
    """G8c: rebuild a major-sport board body purely from saved upstream docs at current `now`
    using the current process's code/policy without mutating _SNAP, _MOVES, or live state."""
    if lg not in ("nba", "nfl") or not isinstance(head, dict):
        return None, None
    now_ts = time.time() if now is None else float(now)
    now_dt = datetime.fromtimestamp(now_ts, timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    as_of = head.get("as_of") or head.get("built_at")
    if as_of:
        as_of_dt = _ts(as_of)
        if as_of_dt is None or not 0 <= (now_dt - as_of_dt).total_seconds() <= STALE_S:
            return None, None
    view = (v_doc or {}).get("rows") if isinstance(v_doc, dict) else {}
    view = view or {}
    cands, _ = _candidates(head, more if isinstance(more, dict) else None, {})
    source_due = None
    current = []
    for row in cands:
        ev = (row[0].get("events") or {}).get(row[1].get("e")) or {}
        ev_start = _ts(ev.get("start_utc"))
        if ev_start is not None:
            if now_dt >= ev_start:
                continue
            source_due = ev_start.timestamp() if source_due is None else min(source_due, ev_start.timestamp())
        if cut := _pickem_start(row[2]):
            if now_dt >= cut:
                continue
            source_due = cut.timestamp() if source_due is None else min(source_due, cut.timestamp())
        current.append(row)
    cands = _without_old_books(current, now_dt)
    price_due = _price_age_pass(lg, cands, now_dt) if price_age_hub_on() else None
    if lg == "nba":
        _nba_starter_pass(head, cands, now_iso)              # reads the lineup notices of this board, as the live build does
    keep, omitted, _ = _select_full(cands)
    built_recs, platforms = [], {}
    for i, (d, m, q) in enumerate(cands):
        if keep is not None and i not in keep:
            continue
        rec, _ = record_of(lg, d, m, q, view)
        board_parity.attach(rec)
        payout_modifiers.attach(rec)
        built_recs.append(json.dumps(rec, default=str, separators=(",", ":")).encode())
        platforms.setdefault(q["p"], {"label": book_label(q["p"]), "short": book_short(q["p"]), "slip": q["p"] in PICKEM, "kind": _kind(q["p"]),
                                      **({"types": [["standard", "Standard"], ["flex", "Flex"]] if q["p"] == "underdog" else [["power", "Power"], ["flex", "Flex"]]} if q["p"] in PICKEM else {})})
    if not built_recs:
        return None, None
    src = _source_reads(cands)
    feeds = _feeds(as_of, [p for p in PICKEM if p in platforms], head.get("built_at"), src)
    out = {"sport": lg, "version": head.get("version"), "board_at": as_of, "feeds": feeds, "platforms": platforms}
    last = {"omitted": omitted} if omitted else {}
    head_b, last_b = (json.dumps(v, default=str, separators=(",", ":")).encode() for v in (out, last))
    body = b"".join((head_b[:-1], b',"records":[', b",".join(built_recs), b"]", b"," if last else b"", last_b[1:]))
    until = min((x for x in (price_due, source_due) if x is not None and x > now_ts), default=float("inf"))
    return body, {"saved_at": saved_at, "until": until, "as_of": as_of}


def snapshot(srv, lg):
    """The shared snapshot of one league, or None when no board has ever been read. A failed read keeps the last good copy."""
    try:
        srv.shared(("ws_sports", lg, units_all.key()), lambda: _build(srv, lg), ttl=BOARD_TTL)
        if _SNAP[lg]["body"] is not None and _SNAP[lg].get("ua") != units_all.key():     # ua-1: the one snapshot slot was last built under the other stake flag (a toggle inside the TTL): one shared rebuild
            srv.shared(("ws_sports", lg, units_all.key(), "again", _SNAP[lg]["gen"]), lambda: _build(srv, lg), ttl=BOARD_TTL)
    except Exception:
        pass
    supplemental_books.refresh(srv, lg)                  # all-props-1222: the books' extra markets, on their own thread (one read a minute)
    return _expire_exchanges(lg) if _SNAP[lg]["body"] is not None else None


# ---------------------------------------------------------------------------------------------------------------- checks

REFUSAL = {"gone": (1, "gone", "This line is no longer on the board."), "changed": (1, "moved", "This offer changed."), "not_open": (1, "side", None), "side_not_offered": (1, "side", None),
           "not_gradable": (1, "not_gradable", "Grader cannot settle this line."), "started": (0, "locked", "Game started."), "start_unknown": (0, "start_unknown", "No start time on the feed for this line."),
           "stale": (1, "stale", "This line has not been re-read recently."),
           "updating": (1, "retry", "Grader is updating this line - try again in a few seconds."), "forecast_mismatch": (2, "forecast_mismatch", "The saved forecast does not match this line."),
           "display_mismatch": (2, "display_mismatch", "The chance on your slip is out of date."), "not_pickem": (1, "gone", "This line is not on a pick'em board.")}


def live_check(srv, lg, x, side):
    """Check each precise offer at its shown probabilities. Only concurrent reads travel together."""
    import smoke_ns
    import workspace_pick_checks as checks

    namespace = smoke_ns.member()
    key = ("ws_sp_chk", namespace, lg, x["p"], x["r"], side, x["fid"], x["po"], x["pu"], x["pp"])

    def compute():
        item = {"platform": x["p"], "record_id": x["r"], "side": side, "forecast_id": x["fid"], "surface": "board",
                "shown": {"p_over": x["po"], "p_under": x["pu"], "p_push": x["pp"]} if x["fid"] else None}

        deadline = time.monotonic() + checks.total_budget(CHECK_TIMEOUT)

        def send(items):
            # A busy batch can borrow from the network timeout, never add to it.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Down("pick verification deadline")
            doc, _ = call(srv, "/api/sports/picks/check", {"picks": json.dumps(items, separators=(",", ":"))},
                          timeout=min(CHECK_TIMEOUT, remaining))
            return doc

        try:
            res = checks.verify((id(srv), namespace, lg, x["p"]), item, _CHECK, send, CHECK_TIMEOUT,
                                enabled=os.environ.get("SCOUT_SPORTS_CHECK_BATCH", "1") != "0")
        except Down:
            res = None
        return (200, res, CHECK_TTL) if res else (200, {"state": "retry"}, 1)

    return srv.shared(key, compute, ttl=CHECK_TTL)[1]


def check_leg(srv, leg, lg, now, *, automated=False):
    """One NBA or NFL leg: the snapshot first, then the sports check itself. -> {ok, problems, current} plus what the entry needs.
    automated (ga-guards-1221): True for a leg Grader picks itself (POTD, generated / Auto-build / Studio / EV slips) - a ga
    letter is refused there. A member's own tracking (post_track / post_recheck) passes False and keeps #499's rule: tracked at
    0U with no EV."""
    from workspace_api import SIDE_WORD, _n, _pr, DISPLAY_MAX_GAP
    snap = snapshot(srv, lg)
    book, side = leg["book"], leg["side"]
    if snap is None:
        return {"ok": False, "problems": [_pr(1, "retry", "Grader could not check this line just now.", retry=True)], "current": None}
    x = snap["index"].get((book, leg["row_id"]))
    if x is None and (snap.get("alias") or {}).get((book, leg["row_id"])):
        # sweep-1212: a leg picked from a duplicate feed offer of this line (now one row) resolves to the row kept; its
        # revision differs, so the member is offered the swap below ("This offer changed")
        x = snap["index"].get((book, snap["alias"][(book, leg["row_id"])]))
    label = LABEL.get(book, book)
    if x is None:
        return {"ok": False, "problems": [_pr(1, "gone", "This line is no longer on the board.")], "current": None}
    if book not in PICKEM:
        return {"ok": False, "problems": [_pr(1, "gone", f"{book_label(book)} is shown for comparison. Slips cover PrizePicks and Underdog.")], "current": None}
    import workspace_listings
    native = x
    x = workspace_listings.current_primary(lg, snap, book, native)
    if x is None or (automated and x is not native):
        return {"ok": False, "problems": [_pr(1, "retry", f"Recheck the latest offer on {label}.", retry=True)], "current": None}
    problems = []
    if (snap["feeds"].get(book) or {}).get("state") != "ok" or now.timestamp() - snap["at"] > 120:
        problems.append(_pr(1, "board_failed", f"Grader could not read the {lg.upper()} board just now.", retry=True))
    lock = _ts(x["start"])
    if lock is not None and (earlier := _ts(x.get("lock_utc"))):
        lock = min(lock, earlier)
    if lock is None:
        problems.append(_pr(0, "start_unknown", "No start time on the feed for this line."))
    elif lock <= now or x["started"]:
        problems.append(_pr(0, "locked", "This line is locked." if x.get("lock_utc") else "Game started."))
    if x["rev"] != leg.get("rev") or float(leg["line"]) != float(x["l"]):
        moved = float(leg["line"]) != float(x["l"])
        problems.append(_pr(1, "moved", f"Line moved from {_n(leg['line'])} to {_n(x['l'])}." if moved else f"This offer changed on {label}.", swap=True))
    if not (x["o"] or [0, 0])[0 if side == "over" else 1]:
        problems.append(_pr(1, "side", f"{SIDE_WORD[side]} is not offered on {label}."))
    if x.get("variant") == "one_sided":          # owner 2026-11-06: shown, never on a slip or tracked
        problems.append(_pr(1, "not_gradable", f"{one_sided_label({'v': 'one_sided', 'o': x['o']})}: Grader grades lines that offer both sides."))
    elif not x["g"]:
        problems.append(_pr(1, "not_gradable", "Grader cannot settle this line."))
    grade_only = bool(x.get("ga")) or (ga_auto_refuse_on() and _ga_x(x))
    if automated and ga_auto_refuse_on() and grade_only:
        problems.append(_pr(2, "not_gradable", GA_AUTO_TEXT))
    if not x["fid"]:
        problems.append(_pr(2, "no_forecast", "No saved forecast for this line, so it cannot be tracked."))
    elif x.get("wh"):                            # cw-1204: no chance is shown on this held line, so none can be frozen into a pick
        problems.append(_pr(2, "no_forecast", "Grader shows no chance on this line, so it cannot be tracked."))
    else:
        shown_p, now_p = leg.get("shown_p"), x["po"] if side == "over" else x["pu"]
        if leg.get("read_rev") != x["read_rev"] or shown_p is None or abs(shown_p - now_p) > DISPLAY_MAX_GAP:
            problems.append(_pr(2, "display_mismatch", f"Grader's read changed: now {SIDE_WORD[side]} {now_p * 100:.1f}%.", swap=True))
    if not problems:
        res = live_check(srv, lg, x, side)
        if res.get("state") == "retry":
            problems.append(_pr(1, "retry", "Grader could not check this line just now.", retry=True))
        elif not res.get("ok"):
            chk, code, text = REFUSAL.get(res.get("code"), (1, "gone", None))
            problems.append(_pr(chk, code, text or res.get("text") or "This line cannot be tracked.", **({"swap": True} if code in ("moved", "display_mismatch", "forecast_mismatch") else {}),
                                **({"retry": True} if code in ("stale", "retry") else {})))
    if not problems and book == "underdog":
        final = workspace_listings.current_primary(lg, snap, book, native)
        if final is None or final["rev"] != x["rev"]:
            return {"ok": False, "problems": [_pr(1, "retry", f"The payout changed on {label}. Recheck this pick.", retry=True)], "current": None}
    # A successful recheck may arrive after the provider stopped this line.
    # Its new price does not extend the original deadline.
    if not problems and time.time() >= lock.timestamp():
        return {"ok": False, "problems": [_pr(0, "locked", "This line is locked.")], "current": None}
    offered = (x["m"] or [None, None])[0 if side == "over" else 1]
    return {"ok": not problems, "problems": problems,
            "current": {"row_id": x["rid"], "line": x["l"], "rev": x["rev"], "read_rev": x["read_rev"], "scout_side": x["lean"], "p_side": None if x["po"] is None else (x["po"] if side == "over" else x["pu"]),
                        "forecast_id": x["fid"], "forecast_at": x["at"], "model_version": x["model"], "start_utc": x["start"], "lock_utc": x.get("lock_utc") or x["start"]},
            "_x": x, "_ident": {"nick": x["pkey"], "prop": x["st"], "scope": x["scope"], "match_slug": x["e"], "match_key": x["e"], "platform": book, "line": x["l"], "side": side},
            "_rule": {"sport": lg, "book": book, "team": f"{lg}:{x['team']}" if x["team"] else "", "nick": x["name"], "side": side, "event": x["e"]},
            "_ev": {"name": x["name"], "sport": lg, "match": x["e"], "line": x["l"], "multiplier": offered, "on_side": side == x["lean"],
                    "p": None if grade_only or x["po"] is None else (x["po"] if side == "over" else x["pu"]), "tag": x["model"], "prop": x["st"], "scope": x["scope"]}}


def payload(x, leg, res, e):
    """Freeze the displayed research letter only on its published side; never release stakes."""
    rec = json.loads(x["rec"])
    p_shown = x["po"] if leg["side"] == "over" else x["pu"]
    grade = rec["scout"].get("grade") if leg["side"] == x["lean"] else None
    return {"player": rec["player"]["name"], "team": rec["player"]["team"], "opponent": rec["player"]["opponent"], "matchup": rec["event"]["label"], "competition": rec["event"]["competition"],
            "stat_label": rec["market"]["stat_label"], "period_label": rec["market"]["period_label"], "platform_label": rec["offer"]["platform_label"], "scout_side": x["lean"], "on_side": leg["side"] == x["lean"],
            "displayed_p": p_shown, "grade": grade, "units": 0 if grade else None, "stake_reason": "Stakes remain 0." if grade else None,
            **_ua_receipt(rec["scout"], leg["side"] == x["lean"]),
            "research": True, "hold": (rec["scout"].get("hold") or {}).get("label"), "projection": x["mu"], "forecast_p": p_shown,
            "forecast_at": x["at"], "forecast_grade": grade, "forecast_units": 0 if grade else None, "l10": rec["history"]["l10"], "feed_at": rec["offer"]["seen_at"], "rules_version": e.get("rules_version"), "entry_type": e.get("entry_type")}


def _ua_receipt(sc, on):
    """ua-1: a new receipt keeps the stake the member saw on Grader's side (the forecast's own stake stays 0)."""
    if not on or "units_model" not in (sc or {}):
        return {}
    return {"units": sc.get("units"), "units_model": sc["units_model"], "stake_reason": sc.get("stake_reason")}


def receipt_fields(x, leg, lg, res, e):
    side, oid = leg["side"], offer_id(x["r"], x["p"])
    mult = (x["m"] or [None, None])[0 if side == "over" else 1]
    return {"sport": lg, "row_id": x["rid"], "offer_rev": x["rev"], "side": side, "line": x["l"], "line_type": x.get("line_type") or "standard", "pick_id": None, "forecast_id": x["fid"], "match_slug": x["e"], "match_id": x["e"],
            "match_key": x["e"], "nick": x["pkey"], "prop": x["st"], "scope": x["scope"], "start_utc": x["start"], "model_version": x["model"], "payload": payload(x, leg, res, e),
            "settle_key": f"{lg}|{x['p']}|{oid}|{side}|{x['l']}", "settle_ref": {"league": lg, "platform": x["p"], "offer_id": oid, "side": side, "line": x["l"], "team": x["team"], "multiplier": mult}}


def entry_link(x, side):
    return x.get("ud")


def entry_projection(x, side):
    if x.get('p')!='prizepicks':return None
    return {'book':'prizepicks','projection_id':offer_id(x.get('r'),'prizepicks'),'side':side,
            'line':x.get('l'),'odds_type':x.get('variant')}


# ---------------------------------------------------------------------------------------------------------------- settlement

RESULT = {"win": "hit", "loss": "miss", "push": "push", "void": "void"}


def settle(srv, lg, rows, now=None):
    """sports/slips/settle's leg results for these keys: each leg at its own line from the canonical settlement. Asked only after
    the start, at most SETTLE_CALLS reads a pass; the rest wait their turn. Down raises, and every result stays as it was."""
    now = now or datetime.now(timezone.utc)
    due = {}
    for w in rows:
        t = _ts(w.get("start_utc"))
        if t is not None and t <= now:
            due.setdefault(w["ref"]["platform"], []).append(w)
    out, calls = {}, 0
    for platform, legs in sorted(due.items()):
        for i in range(0, len(legs), SETTLE_LEGS):
            if calls >= SETTLE_CALLS:
                return out
            calls += 1
            part = legs[i:i + SETTLE_LEGS]
            slip = {"league": lg, "platform": platform, "legs": [{"platform": platform, "offer_id": w["ref"]["offer_id"], "side": w["ref"]["side"], "line": w["ref"]["line"], "team": w["ref"].get("team"),
                                                                  "multiplier": w["ref"].get("multiplier")} for w in part]}
            doc, _ = call(srv, "/api/sports/slips/settle", {"slip": json.dumps(slip, separators=(",", ":"))})
            for w, lr in zip(part, doc.get("leg_results") or []):
                res = RESULT.get(lr.get("status"))
                out[w["settle_key"]] = {"result": res, "actual": lr.get("value"), "source": "espn", "settled_at": None, "final": res is not None,
                                        "mark": _hash(lr.get("status"), lr.get("value"), lr.get("settlement_id"), lr.get("revision"))}
    return out


# ---------------------------------------------------------------------------------------------------------------- line moves
# SCOUT_LINE_MOVE_NOTES (workspace_api._receipt_moves, wording only): a settled NBA / NFL receipt's opening and closing line, from
# the sports API's stored offer revisions (GET /api/sports/offers/moves - sports/line_moves.py: opening = the offer's first stored
# revision, closing = the last one before the game's real start). Never the in-memory first sightings above (_MOVES): those reset
# on a restart and leave 6 h after the start. At most MOVE_CALLS reads of MOVE_KEYS offers per My picks build, behind a bounded
# cache: an answer for a game that started more than MOVES_FINAL_S ago is kept, anything else is asked again after MOVES_TTL.
MOVE_KEYS, MOVE_CALLS, MOVE_TIMEOUT = 60, 2, 2.5
MOVES_TTL, MOVES_FINAL_S, MOVES_CACHE_MAX = 300, 24 * 3600, 20000
_SETTLED_MOVES = {}
_SETTLED_LOCK = threading.Lock()


def settle_key_offer(settle_key):
    """(league, platform, offer_id) from a receipt's settle_key "<league>|<platform>|<offer_id>|<side>|<line>", or None."""
    parts = str(settle_key or "").split("|")
    if len(parts) < 5 or parts[0] not in LEAGUES or not parts[1] or not parts[2]:
        return None
    return parts[0], parts[1], "|".join(parts[2:-2])


def line_moves(srv, keys, now=None):
    """{(platform, offer_id): (opening, closing)} for the offers the sports API knows both lines of. keys: (platform, offer_id,
    start). The sports API down (or slow) = nothing new to say; what is cached still answers."""
    now = time.time() if now is None else now
    out, need, seen = {}, [], set()
    for platform, oid, start in keys:
        k = (platform, oid)
        if k in seen:
            continue
        seen.add(k)
        with _SETTLED_LOCK:
            e = _SETTLED_MOVES.get(k)
        if e is not None and (e[2] or now - e[1] <= MOVES_TTL):
            if e[0] is not None:
                out[k] = e[0]
        else:
            need.append((k, start))
    for i in range(0, min(len(need), MOVE_KEYS * MOVE_CALLS), MOVE_KEYS):
        part = need[i:i + MOVE_KEYS]
        try:
            doc, _ = call(srv, "/api/sports/offers/moves", {"keys": json.dumps([list(k) for k, _ in part], separators=(",", ":"))},
                          timeout=MOVE_TIMEOUT)
        except Down:
            break
        got = {}
        for m in (doc or {}).get("moves") or []:
            if isinstance(m, list) and len(m) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in m[2:]):
                got[(m[0], m[1])] = (float(m[2]), float(m[3]))
        with _SETTLED_LOCK:
            for k, start in part:
                st = _ts(start)
                _SETTLED_MOVES.pop(k, None)
                _SETTLED_MOVES[k] = (got.get(k), now, st is not None and now - st.timestamp() > MOVES_FINAL_S)
                while len(_SETTLED_MOVES) > MOVES_CACHE_MAX:
                    _SETTLED_MOVES.pop(next(iter(_SETTLED_MOVES)))
                if got.get(k) is not None:
                    out[k] = got[k]
    return out


# ---------------------------------------------------------------------------------------------------------------- research

def _player(srv, lg, pid, path):
    """One player's file, shared across members per player. No slot within a second: the page shows what it already holds."""
    def compute():
        if not _PLAYER.acquire(timeout=1.0):
            return 200, None, 1
        try:
            doc, _ = call(srv, path, {"league": lg, "id": pid})
            return 200, trim(doc, lg)
        except Down:
            return 200, None, 5
        finally:
            _PLAYER.release()
    return srv.shared(("ws_sp_file", path, lg, pid), compute, ttl=HISTORY_TTL if path == "/api/sports/history" else PLAYER_TTL)[1]


def _player_files(srv, lg, pid):
    """(game log, player file) of one player. cards-1222 (SCOUT_CARD_FILES_TOGETHER, on unless "0"): when neither is in memory the two
    reads leave together instead of one after the other. Same shared reads, same three slots, same count."""
    paths = ("/api/sports/history", "/api/sports/player")
    if os.environ.get("SCOUT_CARD_FILES_TOGETHER", "1").strip() != "0":
        kept = getattr(srv, "_RESULTS", None) or {}
        now = time.time()
        if all(not (e := kept.get(("ws_sp_file", p, lg, pid))) or e[3] <= now for p in paths):
            got = []
            t = threading.Thread(target=contextvars.copy_context().run, args=(lambda: got.append(_player(srv, lg, pid, paths[1])),),
                                 name="card-player-file", daemon=True)
            try:
                t.start()
            except RuntimeError:                        # no thread under load: one after the other
                t = None
            if t is not None:
                hist = _player(srv, lg, pid, paths[0])
                t.join()
                return hist, got[0] if got else _player(srv, lg, pid, paths[1])
    return _player(srv, lg, pid, paths[0]), _player(srv, lg, pid, paths[1])


SPLIT_GAMES = 82        # the classic player page's splits read the last 82 games held (web/sports/app.js historyPanel)
OPP_PARTS = ("min", "targets", "rush_att", "pass_att")


def _q(q):
    """One book quote of the player file, as the classic line strip reads it (sides with price / payout / bid-ask)."""
    sides = {}
    for x in q.get("sides") or []:
        if x.get("side") in ("over", "under"):
            sides[x["side"]] = {k: x.get(k) for k in ("offered", "price", "price_format", "multiplier", "bid", "ask") if x.get(k) is not None}
    return {"platform": q.get("platform"), "line": q.get("line"), "variant": q.get("variant"), "seen_at": q.get("last_seen_at"), "over": sides.get("over") or {}, "under": sides.get("under") or {}}


def _fc(f):
    d = f.get("detail") or {}
    return {"line": f.get("line"), "mean": f.get("projection_mean"), "at": f.get("forecast_at"), "model": f.get("model_version"), "reasons": list(f.get("reason_codes") or [])[:12],
            **({"confirmed_at": f["confirmed_at"]} if f.get("confirmed_at") else {}),     # fc-confirm-1204
            **{k: f[s] for k, s in (("artifact", "artifact_version"), ("calibration", "calibration_version"), ("grade_policy", "grade_policy_version")) if f.get(s)},
            "contributions": [{"label": c.get("label") or c.get("feature"), "value": c.get("value")} for c in f.get("contributions") or []][:20],
            "interval": d.get("interval"), "median": d.get("median"),
            "inputs": [{**({"id": x["id"]} if x.get("id") else {}), "label": x.get("label"), "value": x.get("value"), "definition": x.get("definition")} for x in d.get("factors") or []][:30]}


def _det(d):
    p = (d or {}).get("pmf") or {}
    return {"bins": [b for b in p.get("bins") or [] if isinstance(b, list) and len(b) == 3][:80] if not d.get("ladder_withheld") else [],
            "ladder": [{k: r.get(k) for k in ("line", "p_over", "p_under", "p_push", "stored")} for r in d.get("ladder") or []][:20]}


def trim(doc, league=None):
    """Only what research reads, so a cached player costs little. The classic player page's panels (owner 2026-11-09: the hub card
    shows them too): home / away and season type for the splits, the opportunity parts for the trend, every book quote and Kalshi rung
    of each market, and each of the player's forecasts with its distribution ladder - values as served, nothing recomputed."""
    if "games" in doc:
        lg = {"basketball": "nba", "football": "nfl"}.get(doc.get("family"))      # B8: one team code
        boxes = doc.get("research_boxes") if isinstance(doc.get("research_boxes"), dict) else {}
        return {"player_id": doc.get("player_id"), "league": lg or league,
                **({"research_context": doc["research_context"]} if isinstance(doc.get("research_context"), dict) else {}),
                "games": [{"start_utc": g.get("start_utc"), "opponent": _team(g.get("opponent"), lg), "opp_id": (g.get("opponent") or {}).get("team_id"), "home": g.get("home"), "played": g.get("participation") == "played", "values": g.get("values") or {},
                           "season": g.get("season"), "season_type": g.get("season_type"),
                           # The private, bounded player-file cache also serves player_research. Keep the original game
                           # identity, team that night and scoped box values here. /line still selects its existing fields.
                           "event_id": g.get("event_id"), "team": _team(g.get("team"), lg),
                           "period_values": g.get("period_values") or {},
                           **({"box": boxes[g["event_id"]]} if g.get("event_id") in boxes else {}),
                           "parts": {k: v for k, v in (g.get("parts") or {}).items() if k in OPP_PARTS and v is not None}} for g in (doc.get("games") or [])[:SPLIT_GAMES]]}
    f = doc.get("factors") or {}
    fcs = doc.get("forecasts") or {}
    dets = doc.get("forecast_detail") or {}
    ne = doc.get("next_event") or {}
    lg = league
    return {"position": doc.get("position"), "status": doc.get("status"), "injury": doc.get("injury"), "next_event": doc.get("next_event"), "context": f.get("context") or [], "stats": f.get("stats") or [],
            "engine": f.get("engine"), "next_opp": _team(ne.get("opponent"), lg) if ne.get("opponent") else None, "next_home": ne.get("home"),
            "markets": [{"stat": m.get("stat"), "scope": m.get("scope") or "full_game", "quotes": [_q(q) for q in (m.get("quotes") or []) + (m.get("alternates") or [])][:40],
                         "kalshi": [{"line": k.get("line"), "bid": ((k.get("sides") or [{}])[0]).get("bid"), "ask": ((k.get("sides") or [{}])[0]).get("ask"),
                                     "volume": (k.get("liquidity") or {}).get("volume"), "oi": (k.get("liquidity") or {}).get("open_interest"), "seen_at": k.get("last_seen_at")}
                                    for k in m.get("kalshi") or []][:30]} for m in doc.get("markets") or []],
            "forecasts": {k: _fc(v) for k, v in fcs.items() if isinstance(v, dict)},
            "details": {k: _det(v) for k, v in dets.items() if isinstance(v, dict)},
            **({"line_vs_usual": doc["line_vs_usual"][:LU_MAX]} if isinstance(doc.get("line_vs_usual"), list) and doc["line_vs_usual"] else {})}


def series_of(hist, stat, lg="nba"):
    """Played games with a value for this stat, newest first: the same games the board's hit rates count."""
    out = []
    for g in ((hist or {}).get("games") or [])[:RESEARCH_MAX_GAMES]:      # the research window (the splits read further back)
        v = (g.get("values") or {}).get(stat)
        if g.get("played") and v is not None:
            out.append({"date": game_day(g.get("start_utc"), lg), "opponent": g.get("opponent") or "", "value": v})
    return out


def card_h2h(hist, stat, opponent, oid, line, lg="nba"):
    """The card's H2H block over EVERY saved game (the player file holds the board build's newest games, snapshots.MAX_GAMES),
    not the 30-game research window: the board's H2H cell (sports/board_view.h2h_season_lines) counts the newest 10 meetings of
    all of them, matched on the opponent's team id. Same games, same key, same limit -> the same over / under / n (sweep
    2026-11-23 nbanfl-1: the card cut at 30 games and disagreed on most NBA rows). Without team ids: the exact team code."""
    rows = []
    for g in (hist or {}).get("games") or []:
        v = (g.get("values") or {}).get(stat)
        if g.get("played") and v is not None:
            rows.append({"date": game_day(g.get("start_utc"), lg), "opponent": g.get("opponent") or "", "value": v, "opp_id": g.get("opp_id")})
    if oid and any(r["opp_id"] for r in rows):
        return workspace_h2h.h2h(rows, opponent, line, ids=[r["opp_id"] for r in rows], team_id=oid)
    return workspace_h2h.h2h(rows, opponent, line)


ENGINE_GROUP = "Matchup numbers (not part of Grader's forecast)"


_NFL_GROUP = {p: i for i, ps in enumerate((("QB",), ("WR", "TE", "RB", "FB", "HB"), ("OL", "C", "G", "T", "OG", "OT", "LG", "RG", "LT", "RT"),
              ("DL", "DE", "DT", "NT", "EDGE", "LB", "ILB", "OLB", "MLB", "DB", "CB", "S", "FS", "SS"))) for p in ps}


def _outs_first(outs, position, lg):
    """The absent teammates in the order they bear on this player's line (NFL): the quarterback, the ball carriers and receivers, the
    line, the defence; a defender's card has the defence first. Unknown and other positions last, the report's order inside a group.
    Order only: the count and the names are the report's."""
    if lg != "nfl":
        return outs
    group = lambda p: _NFL_GROUP.get(str(p or "").strip().upper(), 4)                       # noqa: E731
    defender = group(position) == 3
    return sorted(outs, key=lambda i: -1 if defender and group(i.get("position")) == 3 else group(i.get("position")))


def context_of(x, player, lg):
    rows = []

    def add(label, value, group="Matchup"):
        if value not in (None, "", []):
            rows.append({"label": label, "value": value, "group": group})
    add("Position", (player or {}).get("position"))
    rec = json.loads(x["rec"])
    add("Opponent", rec["player"]["opponent"])
    inj = (player or {}).get("injury")
    if inj:
        add("Injury report", " · ".join(str(v) for v in (inj.get("status"), inj.get("detail")) if v))
    for c in (player or {}).get("context") or []:
        if c.get("key") == "teammates_out":
            add(c.get("label"), c.get("value"))
            items = c.get("items") or []
            # card-and-chips 2026-11-06: the definite outs over the WHOLE report (the rows below keep only the first six), so the
            # card's "teammates out" names and count are never cut short; day-to-day / questionable stay off it (no-hedge rule)
            outs = [i for i in items if i.get("player") and str(i.get("status") or "").lower() in ("out", "injured_reserve", "suspended")]
            outs = [str(i["player"]) for i in _outs_first(outs, (player or {}).get("position"), lg)]
            if outs:
                rows.append({"label": "Teammates out", "value": len(outs), "group": "Matchup", "names": outs[:12]})
            for i in items[:6]:
                add(i.get("player"), i.get("status"))
        elif isinstance(c.get("value"), bool):
            add(c.get("label"), "Yes" if c["value"] else "No")
        else:
            add(c.get("label"), c.get("value"))
    for s in (player or {}).get("stats") or []:
        for w in s.get("windows") or []:
            if w.get("window") and w.get("mean") is not None:
                add(f"{s.get('label')}, {w['window']}", w["mean"], "Averages")
    # the factor engine's rows are context (sports/player_context.py: weight 0, the Grader model does not use them): their heading
    # says so, never "Model inputs" (grading-factor rule, card-and-chips 2026-11-06)
    for r in ((player or {}).get("engine") or {}).get("rows") or []:
        # no status hedge in an engine label (a player file built before sports-factors/2 still says "Teammates Out /
        # Doubtful" until the next player-context rebuild): that row is left out (no-unsure-labels)
        if r.get("label") and r.get("value") is not None and not card_grade_inputs.HEDGE.search(str(r["label"])):
            add(r.get("label"), r.get("value"), ENGINE_GROUP)
    return {"rows": rows[:200]}


def _line6(v):
    try:
        return round(float(v), 6)
    except (TypeError, ValueError):
        return None


# cw-1204b (owner 2026-12-04): the hold versions that say the model's estimate for this player and stat is unsupported (not
# only one line's price) - ue-1204 and rg-1203's role codes (= sports/board_view.ROW_UNSUPPORTED_CODES' versions)
ROW_UNSUPPORTED_HV = ("ue-1204", "rg-1203")
# combined-1204 review (owner correction 3): the row-wide sub-rule (keep only unheld quoted rungs, drop the chart) is NFL only
# (= sports/board_view.CW_LEAGUES, where ue-1204 has a registered result); NBA role holds are high probability alone
# (logs/combined_1204/NBA_EXTREMES.md), so an NBA prop's unheld cards keep their chart and ladder (minus withheld lines).
ROW_UNSUPPORTED_LEAGUES = ("nfl",)


def cw_all_held_on():
    """cw-1204b hub reader (SCOUT_CW_ALL_HELD, default on; "0" = round 1's card-ladder fallback exactly). The marks themselves
    come from Sports (SPORTS_CW_ALL_HELD); this switch only gates the hub's unquoted-rung fallback in line_doc."""
    return os.environ.get("SCOUT_CW_ALL_HELD", "1").strip().lower() not in ("0", "false", "off", "no")


def withheld_lines_of(snap, x, keep_out=None, lg=None):
    """cw-1204: {line} of this prop's records (every book, same event / player / stat / period) whose chance is withheld.
    keep_out (a list, optional, cw-1204b): gets one item - None, or when a record of an NFL prop (lg) is withheld under
    ue-1204 / a role hold, the {line} of the prop's records that PRINT a chance (the card ladder keeps only those rungs).
    cw-1204b review (2026-12-04, SCOUT_CW_ALL_HELD on): a "free" line is one a record prints a chance at (not withheld, a
    chance in the index - never a record with no forecast / line read); a withheld line that is also free is NOT dropped (its
    rung is the unheld record's own valid chance; the withheld record's own card shows no ladder at all)."""
    out, free, unsupported = set(), set(), False
    for bk, i in snap["props"].get((x["e"], x["pkey"], x["st"], x["scope"]), []):
        o = snap["index"].get((bk, i))
        if o is None:
            continue
        if o.get("wh"):
            out.add(_line6(o.get("l")))
            unsupported = unsupported or o.get("hv") in ROW_UNSUPPORTED_HV
        elif o.get("po") is not None or o.get("pu") is not None:
            free.add(_line6(o.get("l")))
    out.discard(None)
    free.discard(None)
    on = cw_all_held_on()
    if keep_out is not None:
        keep_out.append(free if unsupported and on and lg in ROW_UNSUPPORTED_LEAGUES else None)
    return out - free if on else out


def current_line(lg, book, rid, *, player_only=False):
    """Pin the two *current* publications for this exact card, or let snapshot/view refresh them.

    A member just opened the board. Its shared result can have been evicted
    already or have a rebuild in flight. Use neither the stale grace period
    nor a previous generation here. A special ladder id always goes through
    its resolver. The caller checks both publications again after player I/O.
    """
    if (lg not in LEAGUES or book not in PICKEM or not rid.startswith(("s-", "i-"))
            or os.environ.get("SCOUT_RESEARCH_1220") == "0"):
        return None
    import workspace_listings as listings
    if not listings.enabled():
        return None
    snap, view, now, key = _SNAP.get(lg), listings.LIVE.get(lg), time.time(), (book, rid)
    if not (snap and view and snap.get("body") and view.get("body") and snap.get("gen") and snap["gen"] == view.get("gen")):
        return None
    try:
        hold = view.get("hold")
        pair_refresh = hold is not None and not now < hold
        if pair_refresh:
            window = view.get("pair_refresh")
            if not (player_only and window and window[0] == hold and hold <= now < window[1]):
                return None
        if (not 0 <= now - snap["at"] < BOARD_TTL or not 0 <= now - view["at"] < listings.READ_TTL
                or not now < view["stop"] or not 0 <= now - view["stats"][book]["read_at"] < listings.FRESH
                or snap["ua"] != units_all.key() or snap["exchange_on"] != _exchange_on()
                or any(due is not None and not now < due for due in
                       (snap.get("price_due"), snap.get("exchange_due"), view.get("proof_until")))
                or any(key in view[k] for k in ("omit", "moved", "missing"))):
            return None
        special = rid.startswith("i-v-")
        if rid.startswith("s-"):
            x = snap["index"][key]
            if (x["started"] or x["line_type"] != "standard" or snap["feeds"][book]["state"] != "ok"
                    or _feeds(snap["as_of"], [book], snap.get("built_at"), snap.get("src"))[book]["state"] != "ok"):
                return None
            rec = json.loads(x["rec"])
            # When the app read is newer than the primary quote, require
            # positive confirmation of this exact number, event and sides.
            read_at = view["stats"][book]["read_at"]
            if (listings._ts(rec["offer"]["seen_at"]) < read_at
                    and (not listings.seen_again_on() or int(view["again"][key]) != read_at)):
                return None
            if ((x["p"], x["rid"], x["rev"], x["l"], x["read_rev"], x["e"], x["pkey"], x["st"], x["scope"]) !=
                    (book, rid, rec["offer"]["revision"], rec["offer"]["line"], rec["scout"]["read_rev"], rec["event"]["id"],
                     rec["player"]["key"], rec["market"]["stat"], rec["market"]["period"])):
                return None
        else:
            cards = view
            if special:
                # Only a visible alternate lead bound to this exact group. Resolve
                # its own sides, identity and expiry again, just as line() does.
                import workspace_ladders
                from history_point import ladders
                if (book != workspace_ladders.APP or view["ladder_cards"][key] is not view["ladders"][rid]
                        or not (cards := workspace_ladders.resolve(view, rid, now))):
                    return None
            rec = json.loads(cards["cards"][key][0])
            if not rec["inventory_only"] or not now < rec["inventory_until"]:
                return None
            if special and not (rec["price_ladder_only"] and rec["view_only"] and rec["slip_ok"] is False
                                and rec["market"]["line_type"] in ladders.TYPES
                                and listings._ts(rec["offer"]["seen_at"]) == view["stats"][book]["read_at"]):
                return None
        import grade_every
        if pair_refresh:
            # Only an independent single-player pass may use this pin. Never
            # let the early pair refresh authorize a board, combo or ladder.
            groups, player = view.get("card_groups"), rec["player"]
            if (special or rec.get("pair_form") or rec["market"]["period"] != "full_game"
                    or " + " in player["name"] or not grade_every._person_id(lg, player)
                    or not groups or groups[0] is not view["body"]
                    or not groups[1].get(grade_every._name(lg, player["name"]))):
                return None
        offer = rec["offer"]
        if (rec["sport"] == lg and (offer["platform"], offer["offer_id"]) == key
                and offer["revision_kind"] == "exact" and offer["revision"] and offer["seen_at"]
                and (special or rec["market"]["line_type"] == "standard") and rec["state"]["kind"] == "ok"
                and rec["event"]["start_utc"] and rec["event"]["lock_utc"] and now < grade_every._donor_until(rec, now)):
            return snap, view
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
        pass                                      # incomplete receipt: use the normal board read
    return None


def line_state(snap, book, rid, lg):
    """lw-1209: what a card's ladder / chart depends on in this snapshot - the opened record's revision, read revision (its
    hold and chances), withheld mark and hold version, and the prop's withheld lines / kept rungs (withheld_lines_of). It joins
    the shared card key (workspace_api._line_for), so a card doc cached while the record (or a sibling line) was unheld is
    never served once the board withholds it, and the reverse; the doc is built from this same snapshot (line_doc snap=)."""
    x = snap["index"].get((book, rid)) if snap else None
    if x is None:
        return None
    keep = []
    wl = withheld_lines_of(snap, x, keep, lg)
    return (x.get("rev"), x.get("read_rev"), bool(x.get("wh")), x.get("hv"), tuple(sorted(wl)),
            None if keep[0] is None else tuple(sorted(keep[0])))


def shared_line_state(snap, book, rid, lg):
    """The raw card also carries publication-specific prices and confirmation times.
    A clock-only change need not evict prepared cards, which verify their own content.
    """
    import workspace_listings as listings
    confirmation = (listings.confirmed(lg, book, rid), listings.payout(lg, book, rid)) if book in PICKEM else None
    return line_state(snap, book, rid, lg), snap.get("gen"), confirmation


def line_doc(srv, lg, book, rid, snap=None):
    snap = _SNAP[lg] if snap is None else snap          # lw-1209: the snapshot the shared card key was read from
    x = snap["index"].get((book, rid))
    if x is None:
        return 404, {"error": "not found"}
    rec = json.loads(x["rec"])
    pid = x["pid"] if _PID_RE.match(str(x["pid"] or "")) else None
    hist, player = _player_files(srv, lg, pid) if pid else (None, None)
    series = series_of(hist, x["st"], lg) if x["scope"] == "full_game" else None
    books = []
    for bk, i in snap["props"].get((x["e"], x["pkey"], x["st"], x["scope"]), []):
        o = snap["index"].get((bk, i))
        if o is not None:
            r = json.loads(o["rec"])
            books.append({"platform": bk, "platform_label": r["offer"]["platform_label"], "row_id": i, "key": r["key"], "line": o["l"], "line_type": o.get("line_type") or "standard", "over": r["offer"]["over"], "under": r["offer"]["under"],
                          "seen_at": r["offer"]["seen_at"], "scout_side": o["lean"], "p_side": r["scout"]["p_side"], "grade": r["scout"]["grade"]})
    same, other = (_exchange_listed(lg, snap, rec, b) for b in x.get("books") or ([], []))
    mk = rec.get("market_chance")
    forecast = {"id": x["fid"], "logged_at": x["at"], "model_version": x["model"], "p_saved": None} if x["fid"] else None
    if forecast and lg == "nba" and rec["scout"].get("projection_model"):
        forecast.update({k: rec["scout"][k] for k in ("projection", "projection_model", "projection_at", "rotation")})
    if forecast and rec["scout"].get("confirmed_at"):   # fc-confirm-1204: re-checked with the same inputs at
        forecast["confirmed_at"] = rec["scout"]["confirmed_at"]
    tally = rec["history"]["l10"]
    avg = round(sum(s["value"] for s in series[:10]) / len(series[:10]), 1) if series else None
    hist_out = {"tally": tally, "avg": avg, "series": series[:20] if series else None}
    if series:
        # ar-1130: every played game with this stat in the cached player file (newest first, the board build's window), not the
        # 30-entry research cut - the card's "matching games since <date>" count
        import card_sample
        mt = card_sample.matching([{"date": game_day(g.get("start_utc"), lg), "value": (g.get("values") or {}).get(x["st"])}
                                   for g in (hist or {}).get("games") or [] if g.get("played")])
        if mt:
            hist_out["matching"] = mt
    if series is None and hist:
        # a Q1 / first-half line has no results at its own scope in the saved file: the card shows his full-game log beside it as
        # context, labelled full game and never counted against this line (card-and-chips 2026-11-06; same file, no extra read)
        fg = series_of(hist, x["st"], lg)
        if fg:
            hist_out["full_game"] = fg[:10]
    doc = {"record": rec, "forecast": forecast, "history": hist_out, "books": books, "market_books": {"same": same, "other": other},
                 "h2h": card_h2h(hist, x["st"], rec["player"]["opponent"], x.get("oid"), x["l"], lg) if series else None,
                 "context": context_of(x, player, lg), "sports_card": sports_card(x, hist, player, lg),
                 "market": {"available": True, "p_over": mk["p_over"], "p_under": mk["p_under"], "source": _market_source(mk["sources"], same)} if mk else {"available": False, "reason": "No market price at this exact line."}}
    if lg == "nba" and x.get("model") == "sm-1" and x.get("st") in _NBA_ROTATION_STATS and "projection" in rec["scout"]:
        # The player cache can still carry the superseded starter mean after
        # the board has reverted to the native point or suppressed it.
        card = doc.get("sports_card") or {}
        if card.get("forecast"):
            point = dict(card["forecast"], mean=rec["scout"]["projection"])
            if rec["scout"].get("rotation"):
                point["projection_at"] = rec["scout"]["projection_at"]
            doc["sports_card"] = dict(card, forecast=point)
    if x.get("pa") and isinstance(doc.get("sports_card"), dict) and doc["sports_card"].get("forecast"):
        # pa-1b: the card prints the corrected projection; the uncorrected distribution, its median and steps do not describe it
        fc_ = {k: v for k, v in doc["sports_card"]["forecast"].items() if k not in ("median", "contributions")}
        det_ = doc["sports_card"].get("detail")
        doc["sports_card"] = dict(doc["sports_card"], forecast=dict(fc_, mean=rec["scout"].get("projection"), interval=rec["scout"].get("range80")),
                                  **({"detail": dict(det_, bins=[])} if isinstance(det_, dict) else {}))
    if x.get("wh") and isinstance(doc.get("sports_card"), dict) and doc["sports_card"].get("detail"):
        # cw-1204 / po-1204: the forecast's ladder and distribution chart are chances too - withheld on this held line (a new
        # dict: the cached player file is not touched). x.wh covers the po-1204 price_old holds too (record_of above)
        doc["sports_card"] = dict(doc["sports_card"], detail={"bins": [], "ladder": [], "ladder_withheld":
                                                                   PRICE_AGE_VERSION if x.get("hv") == PRICE_AGE_VERSION else "cw-1204"})
    elif isinstance(doc.get("sports_card"), dict) and isinstance(doc["sports_card"].get("detail"), dict):
        # cw-1204 (review 2026-12-04): a sibling line's card ladder reads the same distribution - its rung at a withheld line of
        # this prop is dropped too (Sports drops it when it builds the ladder; this covers a player file built before that)
        keep = []
        wl = withheld_lines_of(snap, x, keep, lg)
        keep = keep[0]                               # cw-1204b: an NFL ue-1204 / role-held prop keeps only unheld quoted rungs
        det = doc["sports_card"]["detail"]
        if (wl or keep is not None) and det.get("ladder"):
            doc["sports_card"] = dict(doc["sports_card"], detail=dict(det, ladder=[
                r for r in det["ladder"] if _line6(r.get("line")) not in wl and (keep is None or _line6(r.get("line")) in keep)]))
        if keep is not None and doc["sports_card"]["detail"].get("bins"):
            # cw-1204b review (2026-12-04): the distribution chart of a ue-1204 / role-held prop is withheld on every card
            # (its bins add up to the withheld chances; covers a player file built before Sports dropped it)
            doc["sports_card"] = dict(doc["sports_card"], detail=dict(doc["sports_card"]["detail"], bins=[]))
    if isinstance(doc.get("sports_card"), dict):
        doc["sports_card"] = board_ladder(doc["sports_card"], rec, x)
    lvu = line_vs_usual(x, player)                  # lu-1 (weight 0): absent when Sports sent no usual line for this exact line
    if lvu:
        doc["line_vs_usual"] = lvu
    try:                                            # "Behind the grade": the record's numbers + this forecast's saved inputs (display only)
        gin = card_grade_inputs.sports(x, rec, player, lg)
        if gin:
            doc["grade_inputs"] = gin
    except Exception:
        pass
    if "line_vs_usual" in doc:                      # the card contract: the member-safe item (registered codes, no hedge,
        card_grade_inputs.attach_line_vs_usual(doc)  # direction re-checked), also copied into grade_inputs; never raises
    return 200, doc


GP_CODE_RE = re.compile(r"^gp(?:_band)?:")


def board_ladder(card, rec, x):
    """sweep-1212 (owner rule: board and card agree): every chance the card's forecast panel prints is the board's.
      - the ladder rung at this row's own line prints the record's own chances (the shown basis when the record has one -
        pb-2 excl_push), exactly what the board and the card header print;
      - when the board's chance at this quote is calibrated (x.cal: cal-mi-1 / pc-1 on the quote, not a cf-1 identity
        fallback), the other rungs are dropped: the calibration reads each quote (its market chance at that quote), so no
        rung at another line has a board chance to print; the ladder is marked "ladder_scope": "this_line";
      - the forecast's raw letter-band codes (gp: / gp_band:, the raw chance's band) are dropped from its reasons.
    New dicts only (the cached player file is shared by every book's card). Runs after the cw-1204 filters, never adds a rung."""
    fc, det = card.get("forecast"), card.get("detail")
    out = card
    if isinstance(fc, dict) and any(GP_CODE_RE.match(str(c)) for c in fc.get("reasons") or []):
        out = dict(out, forecast=dict(fc, reasons=[c for c in fc["reasons"] if not GP_CODE_RE.match(str(c))]))
    if not isinstance(det, dict) or not det.get("ladder"):
        return out
    sc = rec.get("scout") or {}
    sh = sc.get("shown") if isinstance(sc.get("shown"), dict) else None
    src = sh or sc
    po, pu, pp = src.get("p_over"), src.get("p_under"), src.get("p_push")
    if po is None and pu is None and not x.get("wh"):
        po, pu, pp = x.get("po"), x.get("pu"), x.get("pp")      # the index entry's chances = the record's (same sc)
    own, cal = _line6(x.get("l")), bool(x.get("cal") or x.get("pa"))
    rows = []
    for r in det["ladder"]:
        if _line6(r.get("line")) == own:
            if po is not None or pu is not None:
                rows.append(dict(r, p_over=po, p_under=pu, p_push=pp))
        elif not cal:
            rows.append(r)
    extra = {"ladder_scope": "this_line"} if cal else {}
    return dict(out, detail=dict(det, ladder=rows, **extra))


LU_MAX = 120          # lu-1 entries kept per cached player file (one per offered standard line; a player has a few dozen)
LU_LINE_TYPES = ("standard", "over only", "under only")     # lc-4: standard lines, two-sided or one-sided


def lu_on():
    """SCOUT_LINE_USUAL: on unless set to "0" (the sports service reads the same switch)."""
    return os.environ.get("SCOUT_LINE_USUAL", "1").strip() != "0"


def line_vs_usual(x, player):
    """The card's lu-1 block for THIS line, copied from the player file Sports built (sports/line_vs_usual.py) - same platform,
    game, stat, scope and line, standard lines only - plus the member headline (line_usual.headline). No new upstream read: the
    player file is the one the card already fetched through the shared _player read. Reasons are re-checked against the card's
    hedge words (card_grade_inputs.HEDGE); a block whose reasons all drop is shown as the gap alone. Tied to the forecast
    revision: an entry built beside a forecast ("f", the forecast attached to that quote at that build) is not shown on a card
    whose own forecast (x["fid"]) is a DIFFERENT one - a card on a newer forecast gets no block until Sports rebuilds the
    player file. A card with no forecast id of its own (a line read, a market-only view) shows it as before. Every reason is
    context (weight 0): no forecast revision records a contribution from it.
    lc-4 (owner 2026-11-29 item 1): a standard line with only one side offered ('over only' / 'under only', line_type_of) gets
    its block too - the block compares the line with the usual line and names no side, so an unavailable side is never shown."""
    if not lu_on() or not player or x.get("line_type") not in LU_LINE_TYPES:
        return None
    for ent in player.get("line_vs_usual") or ():
        b = ent.get("b") if isinstance(ent, dict) else None
        if not isinstance(b, dict) or ent.get("p") != x.get("p") or ent.get("e") != x.get("e"):
            continue
        if "f" in ent and x.get("fid") is not None and ent.get("f") != x["fid"]:
            continue                                    # built beside another forecast revision of this line
        if ent.get("stat") != x.get("st") or (ent.get("scope") or "full_game") != x.get("scope"):
            continue
        if not isinstance(x.get("l"), (int, float)) or b.get("line") != float(x["l"]):
            continue
        out = dict(b, reasons=[r for r in b.get("reasons") or [] if not card_grade_inputs.HEDGE.search(str(r.get("text") or ""))])
        if out["dir"]:
            out["explained"] = bool(out["reasons"])
        out["headline"] = line_usual.headline(out)
        return out
    return None


def _part_of(lg, stat):
    """The opportunity measure the classic page charts for this stat (web/sports/app.js contextPanel)."""
    if lg == "nba":
        return "min", "Minutes"
    s = str(stat or "")
    return ("targets", "Targets") if re.search(r"rec|targets", s) else ("rush_att", "Carries") if "rush" in s else ("pass_att", "Pass attempts")


def sports_card(x, hist, player, lg):
    """The classic player page's panels for this line (owner 2026-11-09), from the two cached player files the card already reads:
    the games for the splits and the opportunity trend, this forecast's distribution ladder and inputs, the matchup engine's rows for
    this stat, every book quote and Kalshi rung of this market. Values as served by Sports; display only, never a grade input."""
    part, part_label = _part_of(lg, x["st"])
    games = []
    for g in (hist or {}).get("games") or []:
        v = (g.get("values") or {}).get(x["st"])
        games.append({"d": game_day(g.get("start_utc"), lg), "o": g.get("opponent") or "", "h": g.get("home"), "s": g.get("season"), "t": g.get("season_type"),
                      "pl": bool(g.get("played")), "v": v, "p": (g.get("parts") or {}).get(part)})
    p = player or {}
    mk = next((m for m in p.get("markets") or [] if m.get("stat") == x["st"] and (m.get("scope") or "full_game") == x["scope"]), None) or {}
    eng = p.get("engine") or {}
    fid = x.get("fid")
    out = {"part": part, "part_label": part_label, "games": games, "next_opp": p.get("next_opp"), "next_home": p.get("next_home"),
           "stats": p.get("stats") or [], "forecast": (p.get("forecasts") or {}).get(fid) if fid else None, "detail": (p.get("details") or {}).get(fid) if fid else None,
           "quotes": [dict(q, label=book_label(q.get("platform"))) for q in mk.get("quotes") or []], "kalshi": [k for k in mk.get("kalshi") or [] if k.get("bid") is not None or k.get("ask") is not None],
           "engine": {"label": eng.get("label"), "as_of": eng.get("as_of"), "rows": ((eng.get("by_stat") or {}).get(x["st"]) or [])[:60]} if eng.get("by_stat") else None}
    return out if games or out["forecast"] or out["quotes"] or out["engine"] else None


# ---------------------------------------------------------------------------------------------------------------- results

def _public(srv):
    def compute():
        try:
            doc, _ = call(srv, "/api/sports/results/public")
            return 200, doc
        except Down as e:
            return 503, {"error": str(e)}
    return srv.shared(("ws_sp_public",), compute, ttl=RESULTS_TTL)


def _line(name, leans, stated=None, games=None):
    n = leans.get("n") or 0
    return {"name": name, "picks": n, "wins": leans.get("wins"), "losses": leans.get("losses"), "pushes": leans.get("pushes"), "observed": leans.get("hit_rate"), "printed": stated, "matches": games}


def _letters(d):
    """The research grades the page's own Results show: none while the league is contained or the grades are withheld. The public file
    keeps no stated chance per letter, so that cell stays empty."""
    grades = d.get("grades") or {}
    if (d.get("model_gate") or {}).get("contained") or grades.get("withheld"):
        return []
    return [{"name": g.get("grade"), "picks": g.get("n") or 0, "wins": g.get("wins"), "losses": g.get("losses"), "pushes": g.get("pushes"), "observed": g.get("hit_rate"), "printed": None}
            for g in grades.get("rows") or [] if g.get("n")]


def auto_build_history(srv, lg):
    """Internal same-version aggregates from the cached Results response."""
    st, doc = _public(srv)
    if st == 200:
        import auto_build_evidence
        group = ((doc.get("leagues") or {}).get(lg) or {}).get("auto_build")
        return auto_build_evidence.same_clock(group, doc.get("as_of"))
    return None


def results(srv, lg):
    """The sports Results file for one league. Not ready or down raises Down: the page says so, and never shows a zero for it."""
    st, doc = _public(srv)
    if st != 200:
        raise Down("results")
    d = (doc.get("leagues") or {}).get(lg)
    if not d:
        raise Down("no league")
    leans = d.get("leans") or {}
    wl = [b for b in d.get("bands") or [] if b.get("stated") is not None and b.get("n")]
    n = sum((b.get("wins") or 0) + (b.get("losses") or 0) for b in wl)
    stated = round(sum(b["stated"] * ((b.get("wins") or 0) + (b.get("losses") or 0)) for b in wl) / n, 4) if n else None
    by_band = [{"name": b.get("band"), "picks": b.get("n") or 0, "wins": b.get("wins"), "losses": b.get("losses"), "pushes": b.get("pushes"), "printed": b.get("stated"), "observed": b.get("hit_rate")} for b in d.get("bands") or [] if b.get("n")]
    by_stat = [_line(k, v.get("leans") or {}, None, v.get("games")) for k, v in sorted((d.get("stats") or {}).items()) if (v.get("leans") or {}).get("n")]
    hh = next((h for h in (d.get("head_to_head") or {}).get("rows") or [] if h.get("stat") == "all"), None)
    return {"sport": lg, "label": f"{lg.upper()} research record", "as_of": doc.get("as_of"), 'calendar':d.get('calendar'),
            "population": "Saved forward Grader forecasts with a lean, each scored at its own line from the final box score." + ("" if _letters(d) else " These are research estimates, with grades held."),
            "rule": "Over when its chance of Over is above 50% and its projection is above the line, Under mirrored. Share won is wins over wins plus losses. Pushes stay apart, voids and unresolved props stay out.",
            "totals": {"picks": leans.get("n") or 0, "wins": leans.get("wins"), "losses": leans.get("losses"), "pushes": leans.get("pushes"), "observed": leans.get("hit_rate"), "ci": leans.get("hit_rate_ci95"),
                       "printed": stated, "matches": d.get("games"), "void": d.get("void"), "match_word": "games"},
            "groups": {"chance": by_band, "stat": by_stat}, "letters": _letters(d), "gate": (d.get("gate") or {}).get("text"),
            "market": {"pairs": hh.get("pairs"), "games": hh.get("games"), "scout_brier": hh.get("scout_brier"), "market_brier": hh.get("market_brier"), "market": hh.get("market")} if hh else None}
