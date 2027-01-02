"""ns-member-1: the persisted member snapshot of each hidden new sport (WNBA, CBB, CFB, MLB, NHL, Valorant, CoD), and the
read-only member routes over it. Plumbing only: every switch below is default OFF and nothing here grades or forecasts.

SWITCHES (exact names; "1" = on, anything else = off; read per call)
  SCOUT_NEWSPORT_MEMBER_SNAPSHOT     sports service: the background builder (python -m sports.new_sports.member, scheduler job
                                     new-sports-member). Off -> {"status": "disabled"} and NOTHING is written.
  SCOUT_NEWSPORT_MEMBER_<SPORT>      SPORT in WNBA CBB CFB MLB NHL VALORANT COD. Set on BOTH services: the web shows the tab /
                                     answers its routes only with it on (workspace_newsports.py); here the board and validate
                                     routes answer that sport only with it on. Off -> exactly the answer of an unknown sport.
  The route family (board / validate / settle) is registered in sports/web.py ROUTES only while the snapshot switch or any
  sport switch is on; all off -> every one of these paths is the service's own unknown route (404 {"error": "not found"}).
  ROLLBACK NOTE (review 2026-12-11): legs tracked while a sport was on settle through /settle. Turning ONE sport off keeps
  them settling (the route family stays while any switch is on). Turning EVERY switch off (snapshot switch included) removes
  the route: those legs stay pending (never voided) and the web's settle health names the sport failing until a switch
  (SCOUT_NEWSPORT_MEMBER_SNAPSHOT=1 on the sports service is enough) is back on.

THE SNAPSHOT (<root>/<sport>/member-snapshot.json, written atomically: temp file, fsync, os.replace)
  Built ONLY by the background job from (a) the sport's current offer snapshots (offers.json, underdog-offers.json; file and
  per-offer quote at most QUOTE_MAX_AGE_S old, start in the future) and (b) the shadow forecast receipts
  (forecast-receipts.db, written by sports.new_sports.shadow). A request never builds, fits or forecasts: it reads this file.
  ns-all-lines-1212 (owner 2026-12-12 "we should have all lines for all sports"): EVERY fresh offer that passes the offer checks
  below (sport, platform, member variant, sides, offer id + revision, sport-prefixed provider event / player ids, start in the
  future, quote at most QUOTE_MAX_AGE_S old, no duplicate_conflict) is a row. A row that joins no forecast (no receipt, a refusal,
  another model, a stale forecast or history source) is an UNJOINED row: offer + quote ages + "no_forecast" (the coverage code,
  coverage() below: "stat_not_graded" / "line_not_graded" when the model never covers this stat / period, else "no_forecast") and
  NO forecast, identity, join or policy block - no chance, no letter, no stake, never a slip leg (validate answers "withheld").
  An unjoined row whose provider event / player id a joined row of the same build bound to its identity proof carries that
  canonical id ("link"), so one game / player keeps one key. An offer the time budget never examined is left off (counted):
  "no forecast" would not be a fact for it.
  A JOINED row (every field below exactly as before) is an offer that joins EXACTLY one ok forecast receipt of the current model:
    sport, platform, offer id, stat, scope, line, start, offer revision, variant, offered sides (with payouts), provider
    event / player ids  ==  the receipt's quote;  receipt version / ARTIFACT_SHA256 == sports.new_sports.forecast's;
    observed + prospective + wall clock;  settle.identity_problem(offer, receipt identity) is None (the proof is bound to this
    offer's provider ids and start, pregame);  outcome probabilities finite and summing to 1.
  The forecast is the NEWEST receipt of the current model for the current quote (a later refusal withholds an older ok
  one); an offer id twice in one platform's snapshot with different copies is no row (duplicate_conflict).
  Each row carries the join: offer revision, identity proof (sha256 + source event / player ids), forecast receipt id,
  model version, ARTIFACT_SHA256, protocol id + sha256, quote observed_at + age + fresh, forecast_confirmed_at + age,
  source_checked_at + age, evaluated_at and expires_at (the first of: start, quote + QUOTE_MAX_AGE_S, forecast confirmation
  + FORECAST_MAX_AGE_S, source success + SOURCE_MAX_AGE_S). Bounded: MAX_ROWS rows and MAX_BYTES - joined rows are kept
  first, then the soonest start (unjoined rows leave before any joined row); the kept rows are written soonest start first.
  Research history is the receipt's OWN inputs (the exact-stat values the forecast used; esports: one value per series over
  the scoped maps, only series where every scoped map is present - missing is never zero). No history store is read.

POLICY
  Each row's letter / stake / slip_ok / side come from gradecore.new_sports_policy.grade for its EXACT cohort (sport,
  platform, variant, stat, scope, the receipt's model version and model artifact sha256). The routes re-derive the policy at
  read time (remove only: a row the current policy does not authorise loses its letter, stake and slip_ok). Withheld rows
  have no letter, no stake and are not slip_ok. Sub-threshold picks stay "Lean" (shared policy, 0U) like every sport; a line
  whose MODEL side is not offered (a one-sided line, the model's own chances favouring the missing side - os-3
  model_side_not_offered) gets no letter and no Lean: "Model estimate", view only, never a slip leg.

ROUTES (sports/api_newsports.py, MEMBER)
  /api/sports/newsports/board?sport=       the persisted snapshot (403-free: unknown / off sport = 404 not found; missing,
                                           unreadable or older than SNAPSHOT_MAX_AGE_S = 503 board_unavailable)
  /api/sports/newsports/validate?sport=&id=&side=&rev=&line=&variant=   slip-time re-validation of one leg against the current
                                           snapshot AND the current policy: problems gone / stale / started / expired / moved /
                                           side / variant / withheld
  /api/sports/newsports/settle?sport=&ids=  per forecast receipt id, the latest settlement receipt of each offered side
                                           (sports.new_sports.settle receipts, live + archived via receipt_archive). Append-only:
                                           a correction is a new receipt; nothing is rewritten here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
from contextlib import closing, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import cfb_role
from .catalog import NEW_SPORTS

VERSION = "ns-member-1"
SCHEMA = "ns-member-snapshot-1"
SNAPSHOT_ENV = "SCOUT_NEWSPORT_MEMBER_SNAPSHOT"
SWITCH_PREFIX = "SCOUT_NEWSPORT_MEMBER_"
SNAPSHOT_NAME = "member-snapshot.json"
SNAPSHOT_MAX_AGE_S = 180            # the job runs every 60 s; older than this the board is unavailable (never a stale board)
QUOTE_MAX_AGE_S = 300               # an offer file / quote older than this is not on the board; also each row's expiry
# Each source is age-checked from its OWN timestamp, independently (review 2026-12-11). Any one stale or unknown -> no joined row
# (a stale forecast or source: the offer shows unjoined - no chance, letter, stake or slip; a stale quote: no row at all).
#   quote     the offer's observed_at and its file's built_at              <= QUOTE_MAX_AGE_S (above)
#   forecast  the forecast's last confirmation: max(receipt forecast_at, shadow ledger capture_attempts.last_attempt of this
#             exact offer key + quote hash). The shadow re-forecasts an unchanged quote at most every shadow.RECAPTURE_MIN_S
#             (3600 s) and an unchanged result keeps the FIRST receipt (forecast.capture), so forecast_at alone is not the age;
#             each confirmation re-resolves the identity proof under settle.IDENTITY_MAX_AGE_S.   <= FORECAST_MAX_AGE_S
#   source    the sport's history worker (automation.db jobs, kind 'recent') last_success (epoch s)  <= SOURCE_MAX_AGE_S
FORECAST_MAX_AGE_S = 3 * 3600
SOURCE_MAX_AGE_S = 6 * 3600
FORECAST_DB = "forecast-receipts.db"   # = forecast.DB_NAME (pinned by a test; requests never import the forecaster)
LEDGER_DB = "shadow-ledger.db"         # = shadow.LEDGER
AUTOMATION_DB = "automation.db"        # sports.new_sports.automatic
# ns-estimates-1212: 2,000 rows clipped live CBB (PrizePicks 944 + Underdog 1,224 = 2,168 current lines; current_offers read exactly
# 2,000). MAX_ROWS = 7,000 (= workspace_sports.MAX_RECORDS, the main boards' bound; workspace_newsports.MAX_ROWS follows it).
# Bytes, measured (local synthetic CBB, 20-game histories): a JOINED row is ~4.9 KB (1,600 joined rows = 7.9 MB), an unjoined
# row ~0.7 KB, so 2,168 joined CBB lines need ~10.6 MB and the old 8 MiB cap would clip ~550 of them once every line carries an
# estimate. MAX_BYTES = 12 MiB stays under the web's remote.RESP_MAX (16 MiB). Memory: the member job peaked 110 MB building
# 1,600 joined rows (cap 180 MB); a 7.9 MB snapshot parses to ~27 MB, which the sports service keeps per sport (_READ) beside the
# encoded body (_BOARD) - at full CBB + NHL coverage ~70 MB more than today's mostly-unjoined boards (watch its rss vs MAX_MB).
MAX_ROWS = 7000
MAX_BYTES = 12 * 1024 * 1024
RECEIPTS_PER_OFFER = 8              # newest receipts (any status) read per offer (one indexed query, payloads bounded)
OFFER_FILE_MAX_BYTES = 16 * 1024 * 1024
OFFER_ROWS_MAX = 10000
BUDGET_S = 60.0
SNAPSHOTS = (("prizepicks", "offers.json"), ("underdog", "underdog-offers.json"))
VARIANTS = ("standard",)            # the only variants the new-sport collectors keep (offers.prizepicks / underdog.parse)
SETTLE_IDS_MAX = 40
HISTORY_MAX = 20
REPORT = "member-runs.jsonl"
RUSHED_SWITCH = "SPORTS_NHL_KEEP_WHOLE_0102"     # "0" = every finished pass is written, as before
RUSHED_ROWS = 100
RUSHED_AGE_S = 90
STATUS_NAME = "member-status.json"        # per sport, read like capture_health reads quote-status.json (checked_at = epoch s)
REPORT_MAX_BYTES = 1024 * 1024
OUTCOMES = {"win": "win", "loss": "loss", "push": "push", "void": "void"}
_ID_RE = re.compile(r"^n-[0-9a-f]{24}$")
_FID_RE = re.compile(r"^nsf-[0-9a-f]{32}$")
_REV_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def switch_name(sport):
    return SWITCH_PREFIX + str(sport).upper()


def member_on(sport, env=None):
    env = os.environ if env is None else env
    return sport in NEW_SPORTS and (env.get(switch_name(sport)) or "").strip() == "1"


def snapshot_on(env=None):
    env = os.environ if env is None else env
    return (env.get(SNAPSHOT_ENV) or "").strip() == "1"


def routes_on(env=None):
    """The member route family exists at all (sports/web.py ROUTES, read at import)."""
    return snapshot_on(env) or any(member_on(s, env) for s in NEW_SPORTS)


def row_id(sport, platform, offer_id):
    """The member row id: sport-namespaced, so the same provider id in two sports is two rows."""
    return "n-" + hashlib.sha256(f"{sport}|{platform}|{offer_id}".encode()).hexdigest()[:24]


def _instant(v):
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("timezone required")
    return d.astimezone(timezone.utc)


def _iso(d):
    return d.astimezone(timezone.utc).isoformat()


def _num(v):
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def _canon(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _size(x):
    """Same bytes as _canon(x).encode(). Key order cannot affect the ASCII length."""
    return len(json.dumps(x, ensure_ascii=True, separators=(",", ":"), allow_nan=False))


def _reverified_on(env):
    from offer_contracts import nhl_reverified as wire
    return (wire.enabled() and env.get(wire.SWITCH, "1") == "1"
            and env.get("SCOUT_QUOTE_HISTORY", "1") == "1"
            and env.get("SCOUT_RESEARCH_1220", "1") == "1"
            and env.get("SCOUT_NEWSPORT_CURRENT_QUOTES", "1") == "1")


def _append_reverified(doc, packets, max_bytes, spare=None, *, used=None):
    """Optional games are charged last. Never displace an offer or enrich its forecast."""
    from offer_contracts import nhl_reverified as wire
    if isinstance(packets, dict) and 0 < len(packets) <= wire.LIMIT:
        try:
            size = _size(doc) if used is None else used
            if _size(packets) + 128 + size <= max_bytes and (spare is None or spare()):
                doc[wire.FIELD] = packets
        except (TypeError, ValueError, OverflowError):
            return


def _default_root():
    from ..config import DATA_DIR
    return DATA_DIR / "new_sports"


# ---------------------------------------------------------------- inputs

def _confirmed_empty(path, board, built, sport, now):
    """Do not label a scheduled empty-board pause an outage. Never extend a quote."""
    from . import capture_health
    if (board.get('offers') != [] or type(board.get('received')) is not int
            or board['received'] != 0 or not (0 <= (now-built).total_seconds() <= capture_health.EMPTY_LIMIT_S)):
        return False
    try:
        from .quotes import empty_backoff_on
        if not empty_backoff_on():
            return False
        with (path.parent/'quote-status.json').open('rb') as f:
            status=json.loads(f.read(capture_health.MAX_BYTES+1))
        checked=status['checked_at']
        return (status.get('sport')==sport and status.get('platform')=='prizepicks'
                and status.get('status')=='captured'
                and type(status.get('offers')) is int and status['offers']==0
                and type(status.get('received')) is int and status['received']==0
                and _num(checked) and abs(checked-built.timestamp())<=45
                and 0 <= now.timestamp()-checked <= capture_health.EMPTY_LIMIT_S)
    except (OSError,ValueError,TypeError,AttributeError,KeyError):
        return False


def read_offers(root, sport, now, counts, feeds, price_sources=None):
    """Current offers of one sport: each snapshot file under OFFER_FILE_MAX_BYTES, of this sport, built at most
    QUOTE_MAX_AGE_S ago. A bad or stale file is a feed state, never an empty board in disguise."""
    out = []
    for platform, name in SNAPSHOTS:
        path = Path(root) / sport / name
        if not path.exists():
            continue
        try:
            if path.stat().st_size > OFFER_FILE_MAX_BYTES:
                feeds[platform] = {"state": "failed", "at": None}
                counts["offers_oversize"] = counts.get("offers_oversize", 0) + 1
                continue
            origin = None
            if sport == "nhl" and platform == "prizepicks":
                raw = path.read_bytes()
                origin = hashlib.sha256(raw).hexdigest()
                board = json.loads(raw.decode("utf-8"))
                del raw
            else:
                board = json.loads(path.read_text(encoding="utf-8"))
            if board.get("sport") != sport:
                raise ValueError("snapshot sport mismatch")
            built = _instant(board["built_at"])
            offers = board.get("offers") or []
            if not isinstance(offers, list) or len(offers) > OFFER_ROWS_MAX:
                raise ValueError("snapshot row bound")
        except Exception:                               # noqa: BLE001 - the collector rewrites it every cycle
            feeds[platform] = {"state": "failed", "at": None}
            counts["offers_unreadable"] = counts.get("offers_unreadable", 0) + 1
            continue
        age = (now - built).total_seconds()
        recent = 0 <= age <= QUOTE_MAX_AGE_S
        if not recent and platform == "prizepicks" and not offers:
            recent = _confirmed_empty(path,board,built,sport,now)
            if recent:
                # The status file independently confirms zero raw and zero
                # parsed quotes for this exact scheduled offseason pause.
                counts["confirmed_empty_pp_at"] = int(built.timestamp())
        feeds[platform] = {"state": "ok" if recent else "stale", "at": _iso(built)}
        if feeds[platform]["state"] != "ok":
            counts["offers_stale"] = counts.get("offers_stale", 0) + len(offers)
            continue
        if price_sources is not None and isinstance(board.get("research_prices"), dict):
            price_sources[platform] = board["research_prices"]
            if origin:
                from . import nhl_full
                price_sources[platform].pop(nhl_full.PROOFS, None)
                price_sources[platform].pop(nhl_full.SOURCE, None)
                if (nhl_full.contract.enabled() and board.get("inventory_v") == 1 and board.get("platform") == platform
                        and board.get("inventory_rows") == len(offers) and type(board.get("received")) is int
                        and board["received"] >= len(offers)):
                    price_sources[platform].update({nhl_full.SOURCE: origin, nhl_full.PROOFS: {}})
        out.extend((platform, o) for o in offers if isinstance(o, dict))
    return out


def _offer_ok(sport, platform, o, now, counts):
    def no(why):
        counts[why] = counts.get(why, 0) + 1
        return False
    if o.get("sport") != sport:
        return no("cross_sport_offer")
    if o.get("platform") != platform:
        return no("platform_mismatch")
    if o.get("variant") not in VARIANTS:
        return no("variant_not_member")
    sides = o.get("sides")
    if not isinstance(sides, dict) or not sides or any(s not in ("over", "under") for s in sides):
        return no("sides_unknown")
    if not o.get("offer_id") or not isinstance(o.get("revision"), str) or not _REV_RE.match(o["revision"]):
        return no("offer_identity_missing")
    try:
        start, seen = _instant(o["start"]), _instant(o["observed_at"])
    except (KeyError, TypeError, ValueError):
        return no("offer_time_missing")
    if start <= now:
        return no("started")
    if not 0 <= (now - seen).total_seconds() <= QUOTE_MAX_AGE_S:
        return no("quote_stale")
    return True


def _receipt_cursor(con, sport, platform, offer_id):
    """Stream one bounded, indexed read. A newer refusal takes precedence over an older success.

    Keep the two receipt limits as bound integers inside CAST. A bare LIMIT ?
    can force SQLite to recompile an ordered statement on every offer.
    Most joins stop on the first row. Avoid fetching all the older, often multi-page
    game histories when we already have the answer for this quote.
    """
    return con.execute("SELECT id, payload FROM forecasts WHERE sport=? AND platform=? AND offer_id=?"
                       " ORDER BY forecast_at DESC, rowid DESC LIMIT CAST(? AS INTEGER)",
                       (sport, platform, str(offer_id), RECEIPTS_PER_OFFER))


def _receipts_for(con, sport, platform, offer_id):
    """Audit and replay callers need the entire ordered list, including refusals."""
    return _receipt_cursor(con, sport, platform, offer_id).fetchall()


def quote_matches(offer, r):
    """The receipt was made for exactly this offer's current quote (every identity field of the quote)."""
    from .history import number
    q = r.get("quote") or {}
    want = {"platform": offer.get("platform"), "offer_id": str(offer.get("offer_id")), "event_id": offer.get("event_id"),
            "player_id": offer.get("player_id"), "stat": offer.get("stat"), "scope": offer.get("scope"),
            "line": number(offer.get("line")), "start": offer.get("start"), "sides": offer.get("sides"),
            "revision": offer.get("revision"), "variant": offer.get("variant")}
    return r.get("sport") == offer.get("sport") and all(q.get(k) == v for k, v in want.items())


def _ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def source_success(root, sport):
    """The sport's history worker's last successful 'recent' pass (epoch s), or None when there is no automation store / the
    worker never succeeded. ns-sweep-1212 (owner rule: a transient failure keeps the last state or hides the line, never
    downgrades it): a sqlite error reading automation.db RAISES - the build fails, the previous snapshot stays until its
    SNAPSHOT_MAX_AGE_S life ends - instead of reading as 'unknown' and taking every forecast of the sport off the board."""
    path = Path(root) / AUTOMATION_DB
    if not path.exists():
        return None
    with closing(_ro(path)) as con:
        row = con.execute("SELECT last_success FROM jobs WHERE sport=? AND kind='recent'", (sport,)).fetchone()
    v = row[0] if row else None
    return float(v) if _num(v) else None


# ns-sweep-1212: the join failures that are transient (the forecast exists; its confirmation, the history source or the quote
# moved on). A row failing on one of these whose offer HAS a current-model ok receipt is dropped and counted - never shown as
# "No forecast" (that would downgrade a forecast line to a no-forecast line on a blip). Without such a receipt it is an
# unjoined row as before.
TRANSIENT = ("forecast_stale", "source_stale", "source_unknown", "quote_differs")
OK_RECEIPTS_READ = 16                   # newest current-version ok receipts examined per offer (one indexed query)


def has_ok_receipt(con, sport, platform, offer_id):
    """True when this offer has a receipt of the CURRENT model (version + artifact) that is an ok, prospective, wall-clock
    forecast of this sport with usable chances - for any quote of the offer. Quote / time agnostic on purpose (see TRANSIENT)."""
    from . import forecast
    if con is None:
        return False
    rows = con.execute("SELECT payload FROM forecasts WHERE sport=? AND platform=? AND offer_id=? AND version=? AND status='ok'"
                       " ORDER BY forecast_at DESC, rowid DESC LIMIT CAST(? AS INTEGER)",
                       (sport, platform, str(offer_id), forecast.VERSION, OK_RECEIPTS_READ))
    for (payload,) in rows:
        try:
            r = json.loads(payload)
        except ValueError:
            continue
        if r.get("version") != forecast.VERSION or r.get("artifact_sha256") != forecast.ARTIFACT_SHA256 \
                or r.get("status") != "ok" or r.get("sport") != sport or (r.get("identity") or {}).get("sport") != sport:
            continue
        if r.get("availability_mode") != "observed" or r.get("evidence") != "prospective" \
                or (r.get("shadow") or {}).get("clock") != "wall":
            continue
        probs = r.get("outcome_probs") or {}
        ps = [probs.get(k) for k in ("over", "under", "push")]
        if all(_num(p) and 0 <= p <= 1 for p in ps) and abs(sum(ps) - 1) <= 1e-6 and ps[2] < 1 and _num(r.get("projection")):
            return True
    return False


def confirmed_at(ledger, offer, r):
    """The forecast's last confirmation: max(its forecast_at, the shadow's last capture attempt of this exact offer key and
    quote hash). An attempt is recorded only after its capture was written (a new receipt or the unchanged one)."""
    made = _instant(r["forecast_at"])
    if ledger is None or not r.get("quote_hash"):
        return made
    key = f"{offer['sport']}|{offer.get('platform')}|{offer.get('offer_id')}|{offer.get('line')}"     # = shadow's offer key
    try:
        row = ledger.execute("SELECT last_attempt FROM capture_attempts WHERE offer_key=? AND quote_hash=?",
                             (key, r["quote_hash"])).fetchone()
        last = _instant(row[0]) if row else None
    except (sqlite3.Error, TypeError, ValueError):
        last = None
    return max(made, last) if last is not None else made


def join_problem(offer, r, now):
    """None when forecast receipt payload `r` is the exact forecast of `offer` under the current model, else the reason."""
    from . import forecast
    from .history import number
    from .settle import identity_problem
    if r.get("version") != forecast.VERSION or r.get("artifact_sha256") != forecast.ARTIFACT_SHA256:
        return "other_model"
    if r.get("availability_mode") != "observed" or r.get("evidence") != "prospective" \
            or (r.get("shadow") or {}).get("clock") != "wall":
        return "not_prospective_wall_clock"
    if r.get("status") != "ok":
        return "forecast_not_ok"
    sport = offer["sport"]
    if r.get("sport") != sport:
        return "cross_sport_receipt"
    q = r.get("quote") or {}
    want = {"platform": offer.get("platform"), "offer_id": str(offer.get("offer_id")), "event_id": offer.get("event_id"),
            "player_id": offer.get("player_id"), "stat": offer.get("stat"), "scope": offer.get("scope"),
            "line": number(offer.get("line")), "start": offer.get("start"), "sides": offer.get("sides"),
            "revision": offer.get("revision"), "variant": offer.get("variant")}
    if any(q.get(k) != v for k, v in want.items()):
        return "quote_differs"
    if (r.get("platform"), r.get("offer_id"), r.get("market"), r.get("period"), r.get("line"), r.get("start_at")) != \
            (want["platform"], want["offer_id"], want["stat"], want["scope"], want["line"], want["start"]):
        return "receipt_differs"
    ident = r.get("identity") or {}
    if identity_problem(offer, ident):
        return "identity_not_bound"
    if sport == "cbb" and "cbb_number" in ident["proof"]:
        from .cbb_roster import bound
        if not bound(offer, ident["proof"]):
            return "identity_not_bound"
    if r.get("event_id") != ident.get("event_id") or r.get("player_id") != ident.get("player_id"):
        return "identity_not_bound"
    try:
        made = _instant(r["forecast_at"])
    except (KeyError, TypeError, ValueError):
        return "malformed_receipt"
    if not made <= now or made >= _instant(offer["start"]):
        return "not_prospective_wall_clock"
    probs = r.get("outcome_probs") or {}
    ps = [probs.get(k) for k in ("over", "under", "push")]
    if not all(_num(p) and 0 <= p <= 1 for p in ps) or abs(sum(ps) - 1) > 1e-6 or ps[2] >= 1:
        return "probabilities_invalid"
    if not _num(r.get("projection")):
        return "probabilities_invalid"
    return None


def positions(scope):
    from .settle import positions as p
    return p(scope)


def history_of(r, line):
    """(games newest first, windows) from the receipt's own rate inputs. Esports: one value per series, the sum over the
    scoped map positions, only series where every scoped position is present (NS-REL-2's baseline rule)."""
    try:
        scoped = positions(r.get("period"))
    except ValueError:
        return [], {}
    rows = [i for i in (r.get("inputs") or []) if isinstance(i, dict) and "rate" in (i.get("used_for") or ())
            and _num(i.get("value"))]
    def detail(i):
        # Use only the receipt's original units. Never pool different modes or denominators.
        fields = {p.get("exposure_field") for p in r.get("prior") or []
                  if isinstance(p, dict) and p.get("mode") == i.get("mode")}
        x = i.get("exposure")
        if len(fields) != 1 or not _num(x) or x <= 0:
            return {}
        return {"volume": x, "unit": fields.pop(), "mode": i.get("mode")}

    games = []
    if scoped is None:
        seen = set()
        for i in rows:
            if i.get("event_id") in seen:
                continue
            seen.add(i.get("event_id"))
            games.append({"event_id": i.get("event_id"), "start": i.get("start"), "value": i["value"], **detail(i)})
    else:
        by = {}
        for i in rows:
            m = re.fullmatch(r"map(\d)", str(i.get("scope") or ""))
            if m:
                by.setdefault(i.get("event_id"), {}).setdefault(int(m[1]), i)
        for eid, maps in by.items():
            if all(p in maps for p in scoped):
                games.append({"event_id": eid, "start": maps[scoped[0]].get("start"),
                              "value": sum(maps[p]["value"] for p in scoped),
                          "splits": [{"position": p, "value": maps[p]["value"], **detail(maps[p])} for p in scoped]})
    games.sort(key=lambda g: str(g.get("start") or ""), reverse=True)
    games = games[:HISTORY_MAX]

    def tally(n):
        w = games[:n]
        return {"n": len(w), "over": sum(g["value"] > line for g in w), "under": sum(g["value"] < line for g in w),
                "push": sum(g["value"] == line for g in w)}
    return games, {f"l{n}": tally(n) for n in (5, 10, 20)}


def _release_env(root, sport, offer, env):
    from . import physical_release, valcod_release
    gate = physical_release if sport in physical_release.SPORTS else valcod_release
    out = gate.env_for(root, sport, offer, env)
    # ga-1: the open policy (SCOUT_NEWSPORTS_OPEN) still obeys the sport's own letter switch (SCOUT_<S>_GRADES / VAL_GRADES /
    # COD_GRADES / the release switch = 0): an owner kill switch keeps the sport fail-closed.
    e = env if env is not None else os.environ
    if not gate.grades_on(sport, e) or not isinstance(offer, dict) or not gate._platform_on(offer.get("platform"), e):
        # also a paused platform / collector / settlement rule (the same authority env_for withdraws)
        out = {**dict(out if out is not None else os.environ), "SCOUT_NEWSPORTS_OPEN": "0"}
    return out


def _policy(sport, offer, r, env, root=None):
    """gradecore.new_sports_policy.grade for this row's exact cohort (the receipt's own model version and artifact)."""
    from gradecore import new_sports_policy as nsp
    p = r["outcome_probs"]
    env = _release_env(root, sport, offer, env)
    try:
        g = nsp.grade(sport, p["over"], p["under"], p["push"], tuple(offer["sides"]), offer["platform"], r["version"],
                      env=env, variant=offer["variant"], stat=offer["stat"], scope=offer["scope"],
                      model_artifact_sha256=r["artifact_sha256"])
    except ValueError:
        return None
    out = {"policy": g["policy"], "letters": bool(g["letters"]), "letter": g["letter"], "stake_units": g["stake_units"],
           "slip_ok": bool(g["slip_ok"]), "chosen_side": g["chosen_side"], "chosen_p": g["chosen_p"],
           "label": g["label"], "chances": g["chances"], **({"ga": g["ga"]} if g.get("ga") else {})}
    # review 2026-12-11 (os-3 model_side_not_offered, as offer_sides.classify on every other sport): the shared policy grades
    # the best OFFERED side, so an Over-only line where the model favours Under reads "Lean Over" at 30%. The model's own side
    # is the larger of its two decided chances (a tie = no side); when that side is not offered there is no pick on this line:
    # no letter, no Lean, no stake, never a slip leg. A Lean on the model's own (offered) side stays a Lean. Remove only.
    own = r.get("shown_model", r["version"]) == r["version"] or (out.get("ga") and cfb_role.serves(sport, offer["stat"], r))
    if not own or ((r.get("identity") or {}).get("proof") or {}).get("roster_basis"):
        return _withheld(out)
    if out["letters"] and model_side(p["over"], p["under"]) not in (None, *offer["sides"]):
        out = _withheld(out)
    if out["letters"] and out.get("ga"):
        # ga-1 keep-guard: only on a letter the open policy alone gives (a released cohort's rows are exactly as before).
        # The opened cohort is the one Codex's model band describes: a standard PrizePicks / Underdog line from a forecast
        # with its model's own minimum sample (no letter from a role / population prior), never a hold-type row.
        n = len({i.get("event_id") for i in r.get("inputs") or [] if "rate" in (i.get("used_for") or ())})   # = row sample
        if not _ga_cohort(sport, offer, n, r):
            return _withheld(out)
        why = implausible(r.get("projection"), offer.get("line"), (p.get("over"), p.get("under")), env)
        if why:
            out = dict(_withheld(out), hold=why)
    return out


def _ga_cohort(sport, offer, sample, *fields):
    """ga-1: the cohort an opened letter may reach = the one Codex's model band describes (standard PrizePicks / Underdog line,
    the model's own minimum sample - never a role / population prior - and no hold-type field)."""
    from . import forecast
    return (offer.get("variant") == "standard" and offer.get("platform") in ("prizepicks", "underdog")
            and type(sample) is int and sample >= (1 if sport in ("cod", "valorant") else forecast.MIN_GAMES)
            and not any(f.get(k) for f in fields for k in ("hold", "chance_withheld", "reliability", "letter_held", "no_stake")))


def implausible(mu, line, chances, env=None):
    """ga-1 keep-guard for the opened new-sports letters: the NBA/NFL plausibility holds (sports/board_view sg-1 ratio,
    sg-2 floor / certain, rg-1203 role) with the same constants -> a reason code, or None. Runs whenever
    SCOUT_NEWSPORTS_OPEN is open (the rollback =0 is exactly the policy as before). Never lowers or raises a chance:
    a held row keeps its chance and shows no letter, stake or slip."""
    from gradecore.open_grades import is_open
    if not is_open("SCOUT_NEWSPORTS_OPEN", env):
        return None
    from .. import board_view as bv
    try:
        line = float(line)
        mu = None if mu is None else float(mu)
    except (TypeError, ValueError):
        return "no_line"
    if mu is not None and line >= bv.RATIO_MIN_LINE:
        if mu < bv.RATIO_LOW * line:
            return "ratio_low"
        if mu > bv.RATIO_HIGH * line:
            return "ratio_high"
    if mu is not None and mu <= bv.MU_FLOOR + 1e-9:
        return "floor"
    # Whole lines show a chance conditional on a decided outcome. Both the
    # certainty and the role checks must see the same number the card shows.
    if not all(_num(c) and 0 <= c <= 1 for c in chances) or not 0 < sum(chances) <= 1 + 1e-6:
        return "chances"
    decided = sum(chances)
    chances = (*chances, *(c / decided for c in chances))
    if any(c >= bv.CERTAIN_P - 1e-12 for c in chances):
        return "certain"
    return bv._role_code(mu, line, chances)


def model_side(p_over, p_under):
    """The side the model itself favours: the larger chance; a tie (or an unusable pair) = None. = offer_sides.model_side."""
    if not (_num(p_over) and _num(p_under)):
        return None
    return "over" if p_over > p_under else "under" if p_under > p_over else None


OFFER_KEYS = ("sport", "platform", "offer_id", "event_id", "player_id", "player", "role", "team", "team_name", "teams", "opponent", "opponent_name",
              "match", "stat", "label", "scope", "line", "variant", "start", "sides", "revision", "observed_at")


def coverage(sport, stat, scope):
    """Why a line with no forecast has none, from the model's own fixed tables (never a guess): "stat_not_graded" when the model
    does not cover this stat (research.MARKETS, forecast.UNSUPPORTED / MISSING_EXPOSURE / exposure_field), "line_not_graded"
    for a period it never models, else "no_forecast". CoD is judged under Search & Destroy (the mode every CoD stat is modelled
    in), so a stat modelled in one mode is never called not graded."""
    from . import forecast
    from .research import MARKETS
    if stat not in MARKETS.get(sport, {}):
        return "stat_not_graded"
    try:
        scoped = positions(scope)
    except ValueError:
        return "line_not_graded"
    if (scoped is not None) != (sport in ("valorant", "cod")):
        return "line_not_graded"
    kind, _ = forecast.exposure_field(sport, stat, forecast.SND if sport == "cod" else None)
    return "stat_not_graded" if kind in ("distribution_unsupported", "missing_exposure") else "no_forecast"


def _history_requirement(o, r, now, source_at):
    """Only the model's own recent refusal count. Displayed logs need not equal its usable sample."""
    from . import forecast
    from .settle import identity_problem
    n, minimum = r.get("usable_games"), r.get("min_games")
    if (r.get("status") != "insufficient_history" or type(n) is not int or type(minimum) is not int
            or minimum != forecast.MIN_GAMES or not 0 <= n < minimum
            or any(r.get(k) is not None for k in ("projection", "outcome_probs", "pmf"))):
        return None
    # Caller already required newest exact quote, current artifact and prospective wall clock.
    # The forecast_not_ok path exits join_problem before the identity and timing checks.
    try:
        ident = r["identity"]
        made, written = _instant(r["forecast_at"]), _instant(r["captured_at"])
        if (not made <= written <= now or identity_problem(o, ident, at=made, max_age_s=forecast.IDENTITY_MAX_AGE_S)
                or (r["player_id"], r["event_id"]) != (ident["player_id"], ident["event_id"])
                or (r["platform"], r["offer_id"], r["market"], r["period"], r["line"], r["start_at"]) !=
                   (o["platform"], str(o["offer_id"]), o["stat"], o["scope"], o["line"], o["start"])
                or r["quote"].get("fresh") is not True or r["quote_hash"] != forecast._digest(r["quote"])):
            return None
        if o["sport"] == "cbb" and "cbb_number" in ident["proof"]:
            from .cbb_roster import bound
            if not bound(o, ident["proof"]):
                return None
        until = min(_instant(o["start"]), _instant(ident["source_start"]),
                    made + timedelta(seconds=FORECAST_MAX_AGE_S),
                    datetime.fromtimestamp(source_at, timezone.utc) + timedelta(seconds=SOURCE_MAX_AGE_S))
        if now < until:
            return {"usable_games": n, "min_games": minimum, "until": _iso(until)}
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        pass  # optional detail only, never suppress an otherwise current quote
    return None


def _bare_row(sport, rid, o, now, *, pending=False):
    """An unjoined row: the offer and its quote ages only (no forecast, identity, join or policy). Never a chance or a leg."""
    seen = _instant(o["observed_at"])
    offer = {k: o.get(k) for k in OFFER_KEYS}
    if sport == "cfb" and o.get("pair"):
        offer["pair"] = o["pair"]
    return {"row_id": rid, "offer": offer,
            "no_forecast": "no_forecast" if pending else coverage(sport, o.get("stat"), o.get("scope")),
            "quote": {**({"missing_reason": "refresh_pending"} if pending else {}),
                      "observed_at": o["observed_at"], "age_s": round((now - seen).total_seconds(), 1), "fresh": True,
                      "evaluated_at": _iso(now),
                      "expires_at": _iso(min(_instant(o["start"]), seen + timedelta(seconds=QUOTE_MAX_AGE_S)))}}


def fit_rows(doc, max_rows, max_bytes):
    """Apply identical resource bounds after a build or an inventory change.
    Keep joins ahead of pending lines. Never mutate a previously served row.
    Return the exact size for reuse only when the measured document still fits."""
    counts, rows = doc["counts"], doc["rows"]
    if len(rows) > max_rows:
        counts["over_row_cap"] = len(rows) - max_rows
        rows.sort(key=lambda row: "forecast" not in row)
        del rows[max_rows:]
    size = _size(doc)
    measured = size if size <= max_bytes else None
    if size > max_bytes:
        # Reconciled quotes can carry optional refusal detail. Never evict a line for it.
        for i, row in enumerate(rows):
            if "history_requirement" in row.get("quote", {}):
                q = dict(row["quote"])
                size -= _size({"history_requirement": q.pop("history_requirement")}) - 1
                rows[i] = dict(row, quote=q)
    if size > max_bytes:
        rows.sort(key=lambda row: "forecast" not in row)
        # Only remove the actual overflow, not ten percent of the board
        # each time a single row would have brought it under the cap.
        while rows and size + 128 > max_bytes:
            size -= _size(rows.pop()) + 1
            counts["over_byte_cap"] = counts.get("over_byte_cap", 0) + 1
    rows.sort(key=lambda r: (str(r["offer"]["start"]), str(r["offer"]["platform"]), str(r["offer"]["offer_id"])))
    return measured


def _tail_measure(doc):
    """One worker, after every row extension. Weather and box labels add top-level fields only."""
    saved = None

    def measure(board):
        nonlocal saved
        if board is not doc:
            return _size(board)
        rows = board["rows"]
        shape = (id(rows), tuple((id(row), len(row)) for row in rows))
        if saved is None or saved[0] != shape:
            saved = shape, _size(rows) - 2  # both encodings already include []
        return saved[1] + _size(dict(board, rows=[]))

    return measure


def add_weather(doc, data, max_bytes, *, measure=None):
    """Optional CFB calendar context always comes after inventory, joins and restored logs."""
    if data:
        size = _size(data)
        if size <= 32_768 and size + 128 + (measure or _size)(doc) <= max_bytes:
            doc["research_weather"] = data


def build(root, sport, *, now=None, env=None, max_rows=MAX_ROWS, max_bytes=MAX_BYTES, budget_s=BUDGET_S, clock=time.monotonic,
          form_deadline=None, nhl_proofs=None, cbb_proofs=None, college_proofs=None):
    """-> the snapshot doc of one sport (not written). Pure read of the offer files and the forecast receipts."""
    if sport not in NEW_SPORTS:
        raise ValueError("unknown new sport")
    from gradecore import new_sports_protocol as protocol
    from . import forecast
    from .history import number
    env = os.environ if env is None else env
    t0 = clock()
    now = _instant(now) if now is not None else datetime.now(timezone.utc)
    root = Path(root)
    counts, feeds = {}, {}
    before_logs = None
    if sport == "nhl":
        from . import nhl_pp_clock
        before_logs = getattr(nhl_pp_clock.current.get(), "before", None)
    # The optional point comparison runs last, from spare board time and bytes.
    rate_rows = None
    if sport in ("cbb", "nhl") and env.get("SCOUT_MEMBER_WORKLOAD", "1") == "1":
        try:
            from . import member_rate
            rate_rows = {}
        except Exception as exc:  # Optional fit errors must never prevent a board refresh.
            counts["workload_unavailable"] = type(exc).__name__
    rotation = None
    if sport == "cbb" and env.get("SPORTS_CBB_ROTATION", "1") == "1":
        from . import cbb_rotation
        rotation = {}

    def count(k, n=1):
        counts[k] = counts.get(k, 0) + n
    offers, aged = [], {}
    price_sources = {}
    nhl_pages = None
    if (sport == "nhl" and budget_s > .025 and env.get("SCOUT_RESEARCH_1220") != "0"
            and env.get("SPORTS_NHL_CALENDAR_PIN_1229", "1") == "1"):
        from . import discover
        nhl_pages = discover.pin_nhl(root / sport, now)
    for p, o in read_offers(root, sport, now, counts, feeds, price_sources):
        before = counts.get("quote_stale", 0)
        if _offer_ok(sport, p, o, now, counts):
            offers.append((p, o))
        elif counts.get("quote_stale", 0) > before:
            seen = _instant(o["observed_at"])
            aged[p] = max(aged.get(p, seen), seen)
    cfb_pages = None
    if (sport == "cfb" and (offers or price_sources) and env.get("SCOUT_RESEARCH_1220") != "0"
            and env.get("SPORTS_CFB_CALENDAR_PIN_1228", "1") == "1"):
        from . import discover
        cfb_pages = discover.pin_cfb(root / sport, now)
    # ns-sweep-1212: a fresh offer file whose every quote is older than QUOTE_MAX_AGE_S is a stale feed (since its newest
    # quote), never 'ok' with nothing on the board
    for p, t in aged.items():
        if (feeds.get(p) or {}).get("state") == "ok" and not any(q == p for q, _ in offers):
            feeds[p] = {"state": "stale", "at": _iso(t)}
    if (sport == "nhl" and (feeds.get("prizepicks") or {}).get("state") == "ok"
            and "prizepicks" not in price_sources and os.getenv("SPORTS_NHL_PP_FACTS_1227", "1") == "1"):
        from . import nhl_pp_facts
        nhl_pp_facts.retire(root / sport)
    # Duplicates: one offer id twice in a platform's snapshot. Identical copies are one row; copies that differ in anything
    # (line, revision, sides, start ...) are ambiguous - neither is on the board.
    by_id = {}
    for p, o in offers:
        by_id.setdefault(row_id(sport, p, o["offer_id"]), []).append(o)
    keep = []
    for p, o in offers:
        copies = by_id[row_id(sport, p, o["offer_id"])]
        if len(copies) > 1 and any(_canon(c) != _canon(copies[0]) for c in copies):
            count("duplicate_conflict")
            continue
        keep.append((p, o))
    offers = keep
    offers.sort(key=lambda po: (str(po[1]["start"]), str(po[1]["platform"]), str(po[1]["offer_id"])))
    from . import row_parity
    rows, bare, seen, unexamined = [], [], {}, {}
    gaps = {}
    rescheduled = []
    check_val = (sport == "valorant" and env.get("SCOUT_NEWSPORT_CURRENT_QUOTES", "1") != "0"
                 and env.get("SPORTS_VAL_RESCHEDULE_FORM", "1") == "1")
    fpath, lpath = root / forecast.DB_NAME, root / LEDGER_DB
    if before_logs is not None:
        before_logs.finish("inputs")
    src = source_success(root, sport)                   # raises on a sqlite error: no snapshot this pass, the last one stays
    src_age = (now.timestamp() - src) if src is not None else None
    src_ok = src_age is not None and 0 <= src_age <= SOURCE_MAX_AGE_S
    pending_cbb = None
    if (sport == "cbb" and src_ok and src_age + SNAPSHOT_MAX_AGE_S < SOURCE_MAX_AGE_S
            and env.get("SCOUT_NEWSPORT_CURRENT_QUOTES", "1") != "0"
            and env.get("SCOUT_QUOTE_HISTORY", "1") != "0" and env.get("SPORTS_CBB_PENDING_LOGS", "1") == "1"):
        from .cbb_pending import Pending as PendingCBB
        pending_cbb = PendingCBB(now, cbb_proofs)
    pending_hockey = None
    check_stale_hockey = False
    if (sport == "nhl" and src_ok and src_age + SNAPSHOT_MAX_AGE_S < SOURCE_MAX_AGE_S
            and env.get("SCOUT_NEWSPORT_CURRENT_QUOTES", "1") != "0"
            and env.get("SCOUT_QUOTE_HISTORY", "1") != "0"):
        from .nhl_pending import Pending
        pending_hockey = Pending(now)
        check_stale_hockey = _reverified_on(env)
        pending_hockey.observed_enabled = env.get("SPORTS_NHL_PENDING_OBSERVED_1229", "1") == "1"
        pending_hockey.pp_enabled = (env.get("SPORTS_NHL_PP_STANDARD_HISTORY_0101", "1") == "1"
                                     and os.environ.get("SPORTS_NHL_PP_STANDARD_HISTORY_0101", "1") == "1")
        pending_hockey.game_proofs = nhl_proofs
        if nhl_proofs is not None:
            from . import nhl_reprice
            if nhl_reprice.enabled(env):
                nhl_proofs.repricing = nhl_reprice.Bindings()
        if nhl_proofs is not None:
            from . import nhl_refresh
            carry_on = nhl_refresh.carry_enabled(env)
            mark_on = nhl_refresh.mark_enabled(env)
            nhl_proofs.carry_context = (src, {k: v.copy() for k, v in feeds.items()}, carry_on)
            nhl_proofs.mark_enabled = mark_on
            nhl_proofs.restart_enabled = nhl_refresh.restart_enabled(env)
            if mark_on and src_ok:
                nhl_proofs.capture_mark(root / sport, _iso(now))
        if nhl_proofs is not None and env.get("SPORTS_NHL_BOARD_FACTS_1229", "1") == "1":
            nhl_proofs.board_source = (src, (feeds.get("underdog") or {}).copy())
        if env.get("SPORTS_NHL_POSITION_FORM_1227", "1") == "1":
            pending_hockey.position_links = {}
    src_why = None if src_ok else "source_unknown" if src is None else "source_stale"
    if not src_ok:
        # the history source is stale or unknown: every forecast of this sport rests on it - no forecast joins. An offer that
        # has a current-model ok forecast is left off (transient, never "No forecast"); any other offer is an unjoined row.
        count(src_why, len(offers))
    # the receipts are read even when the source is stale: they decide which offers have a forecast to protect
    con = _ro(fpath) if fpath.exists() and offers else None
    ledger = None
    if lpath.exists() and offers and src_ok:
        try:
            ledger = _ro(lpath)
        except sqlite3.Error:
            ledger = None
    try:
        if before_logs is not None:
            before_logs.finish("sources")
        for platform, o in offers:
            if clock() - t0 > budget_s:
                count("not_examined_budget")
                unexamined[platform] = unexamined.get(platform, 0) + 1
                continue
            rid = row_id(sport, platform, o["offer_id"])
            if rid in seen:
                count("duplicate_offer")
                continue
            seen[rid] = row_parity.price(o)
            latest = latest_ok = None

            def unjoined(why=None, refusal=None):
                # ns-sweep-1212: a transient failure of an offer that HAS a current-model ok forecast hides the line (counted
                # under its reason, as before); it never becomes a "No forecast" row
                if why in TRANSIENT and has_ok_receipt(con, sport, platform, o["offer_id"]):
                    count("withheld_transient")
                    seen[rid] = None
                    # The inventory bridge shows these current quotes as Updating.
                    # Stage a fresh history check only for a change of start.
                    if check_val and why == "quote_differs" and latest and platform == "underdog":
                        from . import vlr_shift
                        vlr_shift.stage(rescheduled, rid, o, latest, now)
                    if pending_hockey is not None and why == "quote_differs" and (latest_ok or latest) and platform == "underdog":
                        use_rec = (latest_ok or latest) if (
                            env.get("SPORTS_NHL_PENDING_CARRY_0101", "1") != "0"
                            and os.environ.get("SPORTS_NHL_PENDING_CARRY_0101", "1") != "0"
                        ) else latest
                        if use_rec:
                            pending_hockey.stage(rid, o, use_rec)
                    if (pending_hockey is not None and pending_hockey.pp_enabled
                            and why == "quote_differs" and (latest_ok or latest) and platform == "prizepicks"):
                        pending_hockey.stage_pp(rid, o, latest_ok or latest, stale=False)
                    if pending_cbb is not None and latest and why in ("forecast_stale", "quote_differs"):
                        pending_cbb.stage(rid, o, latest)
                    return
                # the member key of a row with no identity proof is this sport's provider event / player ids; a line must be a number
                if not all(str(o.get(k) or "").startswith(sport + ":") for k in ("event_id", "player_id")):
                    count("unjoined_ids_missing")
                    seen[rid] = None
                elif not _num(number(o.get("line"))):
                    count("unjoined_line_missing")
                    seen[rid] = None
                else:
                    bare.append(_bare_row(sport, rid, o, now))
                    if why in ("quote_differs", "forecast_stale", "forecast_not_ok", "other_model", "identity_not_bound"):
                        bare[-1]["quote"]["missing_reason"] = why
                    if refusal is not None and bare[-1]["no_forecast"] == "no_forecast":
                        gap = _history_requirement(o, refusal, now, src)
                        if gap:
                            key = f"{sport}|{platform}|{o['offer_id']}|{o['line']}"
                            gaps[rid] = (gap, refusal["player_id"], refusal["event_id"], key, refusal["quote_hash"])
            if not src_ok:
                unjoined(src_why)
                continue
            if con is None:
                count("no_forecast_receipts")
                unjoined()
                continue
            chosen, why = None, "no_forecast"
            for fid, payload in _receipt_cursor(con, sport, platform, o["offer_id"]):
                try:
                    r = json.loads(payload)
                except ValueError:
                    why = "malformed_receipt"
                    continue
                if r.get("version") != forecast.VERSION or r.get("artifact_sha256") != forecast.ARTIFACT_SHA256:
                    why = "other_model"
                    continue
                if latest is None and (check_val or pending_hockey is not None or pending_cbb is not None):
                    latest = r
                if latest_ok is None and pending_hockey is not None and r.get("status") == "ok":
                    latest_ok = r
                if not quote_matches(o, r):
                    why = "quote_differs"
                    continue
                # the NEWEST receipt of the current model for this exact quote is the forecast's current state: a later
                # refusal (identity stale, history short, quote stale ...) withholds it; an older ok one never stands in
                why = join_problem(o, r, now)
                if why is None:
                    chosen = (fid, r)
                break
            if chosen is None:
                count(why)
                unjoined(why, r if why == "forecast_not_ok" else None)
                continue
            fid, r = chosen
            confirmed = confirmed_at(ledger, o, r)
            f_age = (now - confirmed).total_seconds()
            if not 0 <= f_age <= FORECAST_MAX_AGE_S:
                count("forecast_stale")
                unjoined("forecast_stale")
                # The exact selected receipt can veto an identity only. Keep it
                # withheld. Only an independent, current box read can supply games.
                if (check_stale_hockey and platform == "underdog" and f_age > FORECAST_MAX_AGE_S
                        and seen[rid] is None):
                    pending_hockey.stage_stale(rid, o, r)
                if (pending_hockey is not None and pending_hockey.pp_enabled
                        and platform == "prizepicks" and f_age > FORECAST_MAX_AGE_S
                        and seen[rid] is None):
                    pending_hockey.stage_pp(rid, o, r, stale=True)
                continue
            line = number(o["line"])
            pol = _policy(sport, o, r, env, root)       # valcod-1220
            if pol is None:
                count("probabilities_invalid")
                unjoined()
                continue
            games, windows = history_of(r, line)
            ident = r["identity"]
            seen_at = _instant(o["observed_at"])
            src_at = datetime.fromtimestamp(src, timezone.utc)
            # the row's life ends at the first of: the start, the quote's, the forecast's and the source's own expiry
            expires = min(_instant(o["start"]), seen_at + timedelta(seconds=QUOTE_MAX_AGE_S),
                          confirmed + timedelta(seconds=FORECAST_MAX_AGE_S), src_at + timedelta(seconds=SOURCE_MAX_AGE_S))
            if (ident.get("proof") or {}).get("delayed_slot"):
                expires = min(expires, _instant(ident["source_start"]))
                if now >= expires:
                    count("started")
                    seen[rid] = None
                    continue
            probs = r["outcome_probs"]
            rows.append({
                "row_id": rid,
                **({"source_lock": ident["source_start"]} if (ident.get("proof") or {}).get("delayed_slot")
                   and _instant(ident["source_start"]) < _instant(o["start"]) else {}),
                **({"inferred_roster": True} if (ident.get("proof") or {}).get("roster_basis") else {}),
                "offer": {k: o.get(k) for k in ("sport", "platform", "offer_id", "event_id", "player_id", "player", "role",
                                                 "team", "team_name", "teams", "opponent", "opponent_name", "match", "stat", "label", "scope",
                                                 "line", "variant", "start", "sides", "revision", "observed_at")},
                "forecast": {"id": fid, "version": r["version"], "artifact_sha256": r["artifact_sha256"],
                             "forecast_at": r["forecast_at"], "captured_at": r.get("captured_at"),
                             "p_over": probs["over"], "p_under": probs["under"], "p_push": probs["push"],
                             "projection": r["projection"], "quote_hash": r.get("quote_hash"),
                             # games (esports: series) the rate used - one per source event, never a count of map rows
                             "sample": len({i.get("event_id") for i in r.get("inputs") or [] if "rate" in (i.get("used_for") or ())})},
                "identity": {"event_id": ident["event_id"], "player_id": ident["player_id"], "source": ident.get("source"),
                             "checked_at": ident.get("checked_at"),
                             "proof_sha256": hashlib.sha256(_canon(ident).encode()).hexdigest()},
                "join": {"offer_revision": o["revision"], "forecast_receipt_id": fid, "model_version": r["version"],
                         "artifact_sha256": r["artifact_sha256"], "protocol": protocol.PROTOCOL,
                         "protocol_sha256": protocol.PROTOCOL_SHA256, "quote_observed_at": o["observed_at"],
                         "quote_age_s": round((now - seen_at).total_seconds(), 1),
                         "quote_fresh": True, "forecast_confirmed_at": _iso(confirmed),
                         "forecast_age_s": round(f_age, 1), "source_checked_at": _iso(src_at),
                         "source_age_s": round(src_age, 1), "evaluated_at": _iso(now), "expires_at": _iso(expires)},
                "policy": pol,
                "history": {"games": games, "windows": windows,
                            "avg": (sum(g["value"] for g in games[:10]) / len(games[:10])) if games else None},
            })
            if pending_hockey is not None and nhl_proofs is not None:
                nhl_proofs.observe(rows[-1], ident, _iso(now), receipt=r)
            if pending_cbb is not None and cbb_proofs is not None and platform == "prizepicks":
                pending_cbb.stage(rid, o, r, joined=True)
            if (pending_hockey is not None and pending_hockey.position_links is not None
                    and platform == "underdog" and o["stat"] == "shots_on_goal" and o["scope"] == "full_game"):
                if len(pending_hockey.position_links) < 256:
                    pending_hockey.position_links[rid] = ident
                else:
                    pending_hockey.position_links = None  # Never rely on a partial set of anchors.
            if sport == "cbb" and o["platform"] == "underdog":
                from .cbb_roster import binding
                rows[-1]["identity"]["cbb_binding"] = binding(o, rows[-1], numbered="cbb_number" in ident["proof"])
            if rotation is not None:
                cbb_rotation.prepare(rotation, rows[-1], r, now)
            if rate_rows is not None:
                member_rate.prepare(rate_rows, rows[-1], r, now, env)
        # A re-observed older receipt can conflict with the latest stored refusal.
        # Do this only after all offer joins and never wait on an optional ledger read.
        if gaps and lpath.exists():
            try:
                if ledger is None:
                    gaps.clear()
                else:
                    ledger.execute("PRAGMA busy_timeout=0")
                    for rid, (_, _, _, key, qhash) in list(gaps.items()):
                        latest = ledger.execute("SELECT status FROM capture_outcomes WHERE offer_key=? AND quote_hash=?",
                                                (key, qhash)).fetchone()
                        if latest and latest[0] != "insufficient_history":
                            del gaps[rid]
            except sqlite3.Error:
                gaps.clear()
    finally:
        if con is not None:
            con.close()
        if ledger is not None:
            ledger.close()
    if before_logs is not None:
        before_logs.finish("joins")
    # one game / player, one key: a provider event / player id that a joined row of this build bound to its identity proof gives
    # an unjoined row of the same provider id the same canonical id ("link"; an id bound to two canonical ids links nothing)
    links = {}
    for r in rows:
        for k in ("event_id", "player_id"):
            links.setdefault((k, r["offer"].get(k)), set()).add(r["identity"][k])
    for b in bare:
        got = {k: next(iter(links[(k, b["offer"][k])])) for k in ("event_id", "player_id")
               if len(links.get((k, b["offer"][k])) or ()) == 1}
        if got:
            b["link"] = got
            count("unjoined_linked")
    # bounds: joined rows first, then the soonest start (both lists are already in start order); unjoined rows leave first
    rows.extend(bare)
    row_parity.record(counts, rows, seen, feeds, unexamined)
    doc = {"schema": SCHEMA, "version": VERSION, "sport": sport, "built_at": _iso(now),
           "expires_at": _iso(now + timedelta(seconds=SNAPSHOT_MAX_AGE_S)),
           "model": {"version": forecast.VERSION, "artifact_sha256": forecast.ARTIFACT_SHA256},
           "protocol": {"id": protocol.PROTOCOL, "sha256": protocol.PROTOCOL_SHA256}, "feeds": feeds,
           "source": {"last_success": _iso(datetime.fromtimestamp(src, timezone.utc)) if src is not None else None,
                      "age_s": round(src_age, 1) if src_age is not None else None, "max_age_s": SOURCE_MAX_AGE_S},
           "counts": counts, "rows": rows}
    measured = fit_rows(doc, max_rows, max_bytes)
    previous_counts = _size(counts)
    counts["rows"] = len(rows)
    counts["rows_joined"] = sum(1 for r in rows if "forecast" in r)

    def free_bytes():
        # Between fitting and the first optional extension only counts can
        # change. Consume that measurement once, then size the full board
        # again after any extension (including a partial or failed one).
        nonlocal measured
        if measured is None:
            return max_bytes - _size(doc)
        size, measured = measured, None
        return max_bytes - size - (_size(counts) - previous_counts)

    # mw-1220 (mlb-wnba-1220): MLB / WNBA mw-1 shown chance on walk-forward-passed markets, no letter on those rows
    # (sports/new_sports/mlbwnba.py, SPORTS_MLB / SPORTS_WNBA, default on, "0" = the ns-base-3 rows as before). Reads the
    # tables file only (refit runs after publication, below in main). Optional: never blocks the board.
    if sport in ("mlb", "wnba") and rows:
        try:
            from . import mlbwnba
            mlbwnba.attach(root, sport, doc, now, env, free_bytes() - 256,
                           max(0.0, budget_s - (clock() - t0)), counts, clock)
        except Exception as exc:
            counts["mw1_unavailable"] = type(exc).__name__
    # /mw-1220
    if sport == "cfb" and rows:                         # cfb-role-1: passing and rushing from the games he started
        try:
            cfb_role.attach(root, doc, now, env, free_bytes() - 256, budget_s - (clock() - t0) - 1)
        except Exception as exc:                        # optional: ns-base-3's rows stand
            counts["cfb_role_unavailable"] = type(exc).__name__
    dfs_private = None
    if (rotation and env.get("SPORTS_CBB_DFS_BOXES_0101", "1") == "1"
            and env.get("SCOUT_RESEARCH_1220") != "0"):
        try:
            from . import dfs_history
            dfs_private = dfs_history.RotationBoxes(env)
        except Exception:
            pass
    if rotation:
        try:
            cbb_rotation.attach(root / sport / "history.db", doc, rotation,
                                free_bytes() - 256, budget_s - (clock() - t0),
                                **({"dfs": dfs_private} if dfs_private is not None else {}))
        except Exception as exc:
            counts["rotation_unavailable"] = type(exc).__name__
        rotation.clear()
    cfb_calendar, map_logs, box_logs = [], {}, {}
    game_teams = {} if sport in ("wnba", "cbb", "cfb", "nhl", "mlb") and env.get("SCOUT_RESEARCH_1220") != "0" else None
    # This dict never leaves a single build. Only the two research calls can share it.
    research_scope = ({"nhl_handoff": {}} if sport == "nhl" and price_sources
                 and env.get("SCOUT_RESEARCH_1220") != "0" and env.get("SPORTS_NHL_PP_REUSE_1226", "1") == "1" else {})
    if cfb_pages:
        research_scope["cfb_pages"] = cfb_pages
    if nhl_pages:
        research_scope["nhl_pages"] = nhl_pages
    pending_hockey_work = (pending_hockey and env.get("SPORTS_NHL_PENDING_CARRY_0101", "1") != "0"
                           and os.environ.get("SPORTS_NHL_PENDING_CARRY_0101", "1") != "0"
                           and (pending_hockey.wait or pending_hockey._later or pending_hockey._stale_carry))
    if src_ok and (rows or pending_cbb and pending_cbb.wait or pending_hockey_work) and (root / sport / "history.db").exists():
        # Use spare bytes for exact-opponent meetings and map forecasts after every offer has its place.
        try:
            from . import member_research
            if before_logs is not None:
                before_logs.finish("pack")
            n = member_research.attach(root / sport, sport, rows, _iso(now),
                                       free_bytes() - 128, budget_s - (clock() - t0),
                                       metrics=counts, **research_scope,
                                       **({"college_proofs": college_proofs} if college_proofs is not None else {}),
                                       **({"pending_cbb": pending_cbb} if pending_cbb and
                                          (pending_cbb.wait or pending_cbb.joined) else {}),
                                       **({"pending_hockey": pending_hockey} if pending_hockey and
                                          (pending_hockey.n or pending_hockey.has_stale or pending_hockey.position_links is not None
                                           or nhl_proofs is not None) else {}),
                                       **({"form_deadline":form_deadline} if sport in ("nhl", "cfb") or
                                          sport == "cbb" and env.get("SPORTS_CBB_FORM_WAIT_1229", "1") == "1" else {}),
                                       **({"map_logs":map_logs} if sport in ("valorant", "cod") and
                                          env.get("SCOUT_RESEARCH_1220") != "0" else {}),
                                       **({"box_logs":box_logs} if sport in ("wnba","cbb","cfb","nhl","mlb") and
                                          env.get("SCOUT_RESEARCH_1220") != "0" else {}),
                                       **({"cfb_calendar":cfb_calendar} if sport == "cfb" and
                                          env.get("SCOUT_RESEARCH_1220") != "0" else {}),
                                       **({"game_teams":game_teams} if game_teams is not None and rows else {}))
            if n:
                counts["research_logs"] = n
            if sport in ("cod","valorant"):
                if sport=="cod":
                    from . import cod_pregame as prior_maps
                else:
                    from . import vlr_later as prior_maps
                later = prior_maps.attach(root / sport, rows, _iso(now),
                    max_bytes - _size(doc) - 128, budget_s - (clock()-t0))
                if later:
                    counts["research_logs"]=n+later
                    counts["previous_map_logs"]=later
                if sport=="valorant":
                    from . import vlr_history
                    past=vlr_history.attach(root / sport,rows,_iso(now),
                        max_bytes - _size(doc) - 128, budget_s - (clock()-t0))
                    if past:
                        counts["research_logs"]=n+later+past
                        counts["prior_players"]=past
        except Exception:  # Optional research can never block publication of the current board.
            counts["research_unavailable"] = 1
    if rescheduled and src_ok:
        try:
            from . import vlr_shift
            vlr_shift.attach(root / sport, doc, rescheduled, now, max_rows, max_bytes, budget_s - (clock() - t0))
        except Exception:
            counts["reschedule_research_unavailable"] = 1
    if rate_rows and src_ok and budget_s - (clock() - t0) > .25:
        try:
            member_rate.attach(root / sport / "history.db", doc, rate_rows,
                               max_bytes - _size(doc) - 512, budget_s - (clock() - t0))
        except Exception as exc:  # Never suppress the base publication or a research log.
            counts["workload_unavailable"] = type(exc).__name__
    # The remaining supplements read the rows synchronously. Recount all
    # other keys each time. A failed extension or a quote edit ends reuse.
    measure = _tail_measure(doc) if cfb_calendar or map_logs or box_logs else _size
    if cfb_calendar and budget_s - (clock() - t0) > .25:
        try:
            from .. import player_research_cfb
            add_weather(doc, player_research_cfb.collect(cfb_calendar, rows, now.timestamp()), max_bytes, measure=measure)
        except Exception:
            measure = _size
    if (map_logs or box_logs) and budget_s - (clock() - t0) > .25:
        try:
            from offer_contracts import research_maps
            if box_logs:
                from offer_contracts import research_boxes
                data = research_boxes.collect(sport, box_logs, now, time.monotonic() + .12)
                research_maps.attach(doc, data, max_bytes, _canon, field="research_boxes", measure=measure)
            else:
                data = research_maps.collect(sport, map_logs, now, time.monotonic() + .12)
                research_maps.attach(doc, data, max_bytes, _canon, measure=measure)
        except Exception:
            measure = _size
    if gaps and budget_s - (clock() - t0) > .25:
        # The receipt and current game log must still be the same player in the same fixture.
        # Allocate these optional details last so no offer or research log is displaced.
        room = max_bytes - measure(doc) - 128
        for row in rows:
            if row["row_id"] not in gaps or "forecast" in row:
                continue
            gap, pid, eid, _, _ = gaps[row["row_id"]]
            if any((x.get("player_id", pid), x.get("event_id", eid)) != (pid, eid)
                   for x in (row.get("link") or {}, row.get("research_log") or {})):
                continue
            extra = {"history_requirement": gap}
            room -= _size(extra)
            if room < 0:
                break
            measure = _size
            row["quote"].update(extra)
    reverified = pending_hockey.reverified if check_stale_hockey else None

    def publish_hockey(priced_size=None):
        # This callback runs synchronously before the price pass releases
        # the document. A skipped/failed pass takes the ordinary recount.
        nonlocal pending_hockey
        task, pending_hockey = pending_hockey, None
        if (task and (task.done or task.position_forms or task.peers)
                and not counts.get("research_unavailable") and budget_s - (clock()-t0) > .25):
            try:
                if priced_size is None:
                    task.publish(doc, max_rows, max_bytes)
                else:
                    task.publish(doc, max_rows, max_bytes, priced_size=priced_size)
            except (TypeError, ValueError, OverflowError):
                pass  # Optional games cannot block an otherwise valid board.

    named = {}
    if price_sources and env.get("SCOUT_RESEARCH_1220") != "0" and budget_s - (clock()-t0) > .25:
        from . import price_options
        directory = root / sport if src_ok and (root / sport / "history.db").exists() else None
        if pending_hockey and (pending_hockey.done or pending_hockey.position_forms or pending_hockey.peers):
            research_scope["nhl_pending"] = pending_hockey
            if env.get("SPORTS_NHL_PENDING_BYTES_1229", "1") == "1":
                research_scope["nhl_publish"] = publish_hockey
        if measure is not _size:
            research_scope["base_size"] = measure
        if sport == "cbb" and directory is not None:
            research_scope["cbb_pending"] = pending_cbb.done if pending_cbb else ()
        if (sport == "nhl" and directory is not None and form_deadline is not None
                and env.get("SPORTS_NHL_PP_SPARE_1231", "1") == "1"):
            # Only the full worker owns a shared, monotonic deadline. A
            # repricing pass must never claim the remaining job allowance.
            research_scope["nhl_spare_until"] = form_deadline
        if (sport == "nhl" and directory is not None and env.get("SCOUT_QUOTE_HISTORY", "1") == "1"
                and env.get("SPORTS_NHL_NAMED_GAMES_1231", "1") == "1"):
            research_scope["nhl_named"] = named
        price_options.attach(doc, price_sources, now, max_bytes, directory=directory,
                             seconds=budget_s - (clock()-t0) - .15, max_rows=max_rows, **research_scope)
    if (pending_cbb and pending_cbb.done and not counts.get("research_unavailable")
            and budget_s - (clock()-t0) > .25):
        try:
            pending_cbb.publish(doc, max_rows, max_bytes)
        except (TypeError, ValueError, OverflowError):
            pass  # Never let optional logs block the current board.
    if pending_hockey:
        publish_hockey()
    supplemental = None
    if (sport == "nhl" and price_sources.get("prizepicks") and env.get("SCOUT_QUOTE_HISTORY", "1") != "0"
            and budget_s - (clock() - t0) > .5):
        from . import nhl_full
        supplemental = nhl_full.issue(doc, price_sources["prizepicks"], max_bytes)
    reserved = 0
    if named and budget_s - (clock()-t0) > .5:
        used = supplemental[0] if supplemental else _size(doc)
        if used + (charge := _size(named) + 128) <= max_bytes:
            doc["nhl_named_games"] = named
            reserved = charge
    if supplemental and budget_s - (clock()-t0) > .25:
        supplemental[1](reserved)
    # Names of past opponents get priority over optional comparison packets.
    last_size = None
    if game_teams is not None and rows and src_ok and budget_s - (clock() - t0) > 1 and (root / sport / "history.db").exists():
        try:
            from . import game_teams as teams
            before = teams.add(doc, root / sport / "history.db", sport, game_teams, _iso(now), max_bytes, .4)
            if reverified and before is not None:
                last_size = before + (_size({"game_teams": doc["game_teams"]}) - 1 if "game_teams" in doc else 0)
        except Exception as exc:  # Optional: the games keep their dates and values.
            counts["game_teams_unavailable"] = type(exc).__name__
    if (reverified and not counts.get("research_unavailable") and not counts.get("history_read_errors")
            and budget_s - (clock() - t0) > .5):
        _append_reverified(doc, reverified, max_bytes, spare=lambda: budget_s - (clock() - t0) > .25, used=last_size)
    # Fantasy-only and last of all. Only the original in-memory boxes can
    # prove participation and knowledge time. No quota from a price or log.
    if (sport == "cbb" and doc.get("research_boxes") and env.get("SPORTS_CBB_DFS_BOXES_0101", "1") == "1"
            and budget_s - (elapsed := clock() - t0) > .25):
        try:
            from . import dfs_history
            deadline = time.perf_counter() + .035 - (dfs_private.cost if dfs_private else 0)
            instant = now + timedelta(seconds=elapsed)
            dfs_history.publish(doc, box_logs, instant, max_bytes, measure, deadline=deadline)
            if dfs_private is not None:
                dfs_private.supplement(doc, box_logs, instant, max_bytes, measure, deadline)
        except Exception:
            pass  # No optional fantasy component may delay the existing board.
    return doc


def write(path, doc):
    """Atomic: a reader sees the old file or the new one, never a part."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    data = _canon(doc).encode("utf-8")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    try:                                                # POSIX: persist the rename (Windows cannot open a directory)
        fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass
    return len(data)


def _rushed(root, sport, doc, now, env):
    """A hockey pass which ran out of time may not replace a whole one which still holds.

    Live 2027-01-02 00:34Z: a final had come in, every player was read again, and the pass left 950 of 1,362 quotes without
    their games. It replaced a file of 68 s in which only 60 were missing. Keep that file, as if this pass were late: prices have
    their own refresh, every clock in it goes on, and past RUSHED_AGE_S the next pass is written whatever it lacks."""
    if sport != "nhl" or env.get(RUSHED_SWITCH, "1") == "0":
        return False
    short = doc["counts"].get("nhl_pp_time_deferred") or 0
    if short < RUSHED_ROWS:
        return False
    last = _load_snapshot(root, sport, cache=False)
    try:
        return (0 < (now - _instant(last["built_at"])).total_seconds() <= RUSHED_AGE_S
                and short >= (last["counts"].get("nhl_pp_time_deferred") or 0) + RUSHED_ROWS
                and last["counts"]["nhl_pp_logs"] > doc["counts"]["nhl_pp_logs"]
                and {k: v["state"] for k, v in last["feeds"].items()} == {k: v["state"] for k, v in doc["feeds"].items()})
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def run(root=None, *, now=None, env=None, sports=None, **kw):
    """One background pass over the sports. Switch off -> {"status": "disabled"}, nothing created or written."""
    env = os.environ if env is None else env
    if not snapshot_on(env):
        return {"job": VERSION, "status": "disabled"}
    root = Path(root) if root is not None else _default_root()
    fixed = _instant(now) if now is not None else None
    report = {"job": VERSION, "status": "ok", "sports": {}}
    # Only use spare time early in this 90 s job. Leave at least 48 s for
    # remaining sports, writes and the independent listed-research pass.
    form_deadline = time.monotonic() + 42 if env.get("SCOUT_FORM_WAIT_1221", "1") == "1" else None
    nhl_first = sports is None and env.get("SPORTS_NHL_BUILD_FIRST_0101", "1") == "1"
    order = (("nhl", *(s for s in NEW_SPORTS if s != "nhl")) if nhl_first else tuple(sports or NEW_SPORTS))
    stages = None
    if "nhl" in order:
        from . import nhl_pp_clock
        if env.get(nhl_pp_clock.SWITCH, "1") == "1":
            stages = nhl_pp_clock.Before()
    for index, sport in enumerate(order):
        if stages is not None:
            stages.enter(sport)
        if not (root / sport).is_dir():
            report["sports"][sport] = {"status": "no_data"}
            continue
        try:
            # An offer captured during an earlier sport is not from the future.
            now = fixed or datetime.now(timezone.utc)
            deadline = form_deadline
            if deadline is not None and sport == "nhl" and "cfb" in order[index+1:]:
                if nhl_first:
                    cfb_dir = root / "cfb"
                    cfb_active = cfb_dir.is_dir() and any(
                        (cfb_dir / fn).exists() for _, fn in SNAPSHOTS
                    )
                    if cfb_active:
                        # Reserve CFB's ordinary 11 s while giving NHL its full fresh share first.
                        deadline = min(deadline - 11.0, time.monotonic() + 26.0)
                else:
                    # NHL before CFB must never take the added finish allowance.
                    # Reserve CFB's ordinary 11 s even in a late custom order.
                    deadline = min(deadline - 11.0, time.monotonic() + 17.0)
            proofs = None
            cbb_proofs = None
            college_proofs = None
            if sport in ("cbb", "cfb"):
                from . import college_refresh
                if college_refresh.enabled(env):
                    college_proofs = college_refresh.Proofs(root / sport)
            if sport == "cbb":
                from . import cbb_refresh
                if cbb_refresh.enabled(env):
                    cbb_proofs = cbb_refresh.Proofs()
            if sport == "nhl" and env.get("SCOUT_QUOTE_HISTORY", "1") != "0":
                from . import nhl_refresh
                if env.get(nhl_refresh.SWITCH, "1") == "1":
                    proofs = nhl_refresh.Proofs()
            sample = nullcontext()
            if sport == "nhl" and stages is not None:
                sample = nhl_pp_clock.measure(stages)
                stages = None
            with sample as pp_clock:
                doc = build(root, sport, now=now, env=env, form_deadline=deadline, **kw,
                            **({"college_proofs": college_proofs} if college_proofs is not None else {}),
                            **({"cbb_proofs": cbb_proofs} if cbb_proofs is not None else {}),
                            **({"nhl_proofs": proofs} if proofs is not None else {}))
            if _rushed(root, sport, doc, now, env):
                report["sports"][sport] = {"status": "ok", "rows": len(doc["rows"]), "built_at": doc["built_at"],
                                           "counts": dict(doc["counts"], nhl_kept_last=1)}
                del doc
                continue
            n = write(root / sport / SNAPSHOT_NAME, doc)
            rows, counts, built = len(doc["rows"]), doc["counts"], doc["built_at"]
            del doc  # release the full board before parsing its read-back
            verified=read_snapshot(root, sport, now, cache=False)
            if verified is None:
                raise ValueError("written snapshot does not read back")
            if college_proofs is not None and verified["built_at"] == built:
                counts["college_game_proofs"] = college_proofs.publish(verified)
                del college_proofs
            if cbb_proofs is not None and verified["built_at"] == built:
                try:
                    counts["cbb_verified_game_logs"] = cbb_proofs.publish(root / sport, verified)
                except cbb_refresh.BAD:
                    counts["cbb_game_log_error"] = 1
                del cbb_proofs
            if proofs is not None and verified["built_at"] == built:
                try:
                    counts["nhl_verified_game_logs"] = proofs.publish(root / sport, verified)
                except nhl_refresh.BAD:
                    counts["nhl_game_log_error"] = 1  # Never block a valid member snapshot.
                del proofs
            if sport=="cod":
                try:
                    from . import cod_pregame
                    cod_pregame.remember(root / sport, verified)
                except Exception as exc:
                    report["cod_map_proof"]=type(exc).__name__
            if pp_clock is not None and verified.get("built_at") == built:
                counts.update(pp_clock.before.out)
            del verified
            if pp_clock is not None:
                # Only the operator report. Zero bytes in the member snapshot.
                counts.update(pp_clock.counts())
            report["sports"][sport] = {"status": "ok", "rows": rows, "bytes": n, "counts": counts, "built_at": built}
            _status(root, sport, "written", rows=rows, built_at=built)
        except Exception as exc:                        # noqa: BLE001 - one sport never stops the others
            report["status"] = "error"
            report["sports"][sport] = {"status": "error", "error": type(exc).__name__, "message": str(exc)[:200]}
            _status(root, sport, "failed", error=f"{type(exc).__name__}: {str(exc)[:200]}")
    if report["status"] == "ok" and not any(v["status"] == "ok" for v in report["sports"].values()):
        report["status"] = "skipped"                    # nothing written anywhere: never a success
    try:
        path = root / REPORT
        if path.exists() and path.stat().st_size > REPORT_MAX_BYTES:
            path.replace(path.with_suffix(".jsonl.1"))
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(report, sort_keys=True) + "\n")
    except OSError:
        pass
    return report


def _status(root, sport, state, **kw):
    """The sport's stage status (atomic, small). checked_at is the wall clock of this attempt (epoch s), never the data time:
    status 'written' = a snapshot that reads back was written by this pass; 'failed' = this pass wrote nothing (the old
    snapshot, if any, stays and ages out by SNAPSHOT_MAX_AGE_S)."""
    doc = {"schema": "ns-member-status-1", "sport": sport, "stage": "member_snapshot", "status": state,
           "checked_at": time.time(), **kw}
    try:
        write(Path(root) / sport / STATUS_NAME, doc)
    except OSError:
        pass


def exit_code(report):
    """The job's exit status: 0 only when every sport with data wrote a valid snapshot (the scheduler records success on 0)."""
    return {"ok": 0, "disabled": 0, "skipped": 3}.get(report.get("status"), 2)


# ---------------------------------------------------------------- readers (requests: read only)

_READ = {}
_READ_LOCK = threading.Lock()


def read_snapshot(root, sport, now=None, *, cache=True):
    doc = _load_snapshot(root, sport, cache=cache)
    return doc if _fresh(doc, now) else None


def _fresh(doc, now):
    if not doc:
        return False
    try:
        age = ((now or datetime.now(timezone.utc)) - _instant(doc["built_at"])).total_seconds()
        return 0 <= age <= SNAPSHOT_MAX_AGE_S
    except (KeyError, TypeError, ValueError):
        return False


def _load_snapshot(root, sport, *, cache=True):
    """Internal read before the age check. Older rows may only shorten a lock.
    Detached NHL history has its own checks and cannot supply a current row.
    Parsed once per file version (path, mtime, size)."""
    path = Path(root) / sport / SNAPSHOT_NAME
    try:
        st = path.stat()
    except OSError:
        return None
    if st.st_size > MAX_BYTES + 1024:
        return None
    key = (str(path), st.st_ino, st.st_mtime_ns, st.st_size)
    with _READ_LOCK:
        hit = _READ.get(sport) if cache else None
    if hit is not None and hit[0] == key:
        doc = hit[1]
    else:
        try:
            # Only the service retains this tree across requests. Leave
            # one-shot worker verification on the standard decoder.
            decode = json.loads
            if cache:
                from .. import board_strings
                decode = board_strings.loads
            doc = decode(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if cache:
            with _READ_LOCK:
                _READ[sport] = (key, doc)
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or doc.get("sport") != sport:
        return None
    if not isinstance(doc.get("rows"), list) or len(doc["rows"]) > MAX_ROWS or not isinstance(doc.get("feeds"), dict):
        return None
    return doc


def _withheld(pol):
    pol = {k: v for k, v in pol.items() if k != "ga"}
    return dict(pol, letters=False, letter=None, stake_units=0.0, slip_ok=False, chosen_side=None, chosen_p=None,
                label="Model estimate")


def regate(doc, env=None):
    """A copy whose rows keep a letter / stake / slip_ok only where the CURRENT policy still authorises that row's exact
    cohort (remove only: nothing is ever added here)."""
    from gradecore import new_sports_policy as nsp
    env = os.environ if env is None else env
    memo, rows = {}, []
    for row in doc.get("rows") or []:
        pol = row.get("policy") or {}
        if pol.get("letters"):
            o, f = row["offer"], row["forecast"]
            k = (doc["sport"], o["platform"], o["variant"], o["stat"], o["scope"], f["version"], f["artifact_sha256"])
            if k not in memo:
                cenv = _release_env(None, k[0], o, env)
                memo[k] = nsp.status(k[0], k[5], cenv, platform=k[1], variant=k[2], stat=k[3], scope=k[4],
                                     model_artifact_sha256=k[6])
            gate = memo[k]
            keep = gate["letters"] and (f.get("shown_model", f["version"]) == f["version"]
                                        or (gate.get("open") and cfb_role.serves(doc["sport"], o["stat"], f)))
            if keep and gate.get("open"):
                # Check both formerly staked rows and previously opened cached letters.
                # Neither may bypass a new hold on the same forecast.
                if (implausible(f.get("projection"), o.get("line"), (f.get("p_over"), f.get("p_under")), env)
                        or not _ga_cohort(doc["sport"], o, f.get("sample"), f, row)):
                    keep = False
                elif not pol.get("ga"):
                    pol = dict(pol, stake_units=0.0, slip_ok=False, ga=gate["open"])
                    row = dict(row, policy=pol)
            elif keep and pol.get("ga") and not gate.get("open"):
                # a release now authorises this cohort: the row was built at 0U, so it waits for a new snapshot (remove only)
                keep = False
            # NHL's tested minimum is per cohort, but chosen_p is the individual
            # offer's decided-side chance. Withdraw a superseded grade outright:
            # only a new snapshot can award a different letter or a new Lean.
            if k[0] == "nhl" and gate.get("min_chance") is not None and pol.get("letter") != "Lean":
                p = pol.get("chosen_p")
                keep = keep and _num(p) and gate["min_chance"] <= p <= 1
            if not keep:
                previous = row
                row = dict(previous, policy=_withheld(pol))
                if previous.get("workload") and pol.get("ga"):
                    from history_point import rate_projection
                    # A policy rollback changes a field covered by the point's
                    # seal. Rebind only after validating the original join
                    # and point, without modifying the saved snapshot.
                    if rate_projection.checked(previous, doc["sport"]):
                        point = previous["workload"][0]
                        row["workload"] = [point, rate_projection.seal(row, point)]
                    else:
                        row.pop("workload", None)
        rows.append(row)
    return dict(doc, rows=rows)


def _model_band(sport, row):
    """Describe the current estimate only. Never write to the receipt, snapshot or decision.
    The member output counts series for esports, while ns-base-3 checks the underlying map sample.
    """
    from gradecore import new_sports_protocol as protocol
    from gradecore import new_sports_policy as nsp
    from . import forecast
    try:
        f, o, pol = row["forecast"], row["offer"], row["policy"]
        if (pol.get("policy") != nsp.POLICY or pol.get("letters") is not False or pol.get("letter") is not None
                or pol.get("stake_units") != 0 or pol.get("slip_ok") is not False or pol.get("chosen_side")
                or row.get("inferred_roster") or any(source.get(key) for source in (row, f, pol)
                    for key in ("hold", "chance_withheld", "reliability", "letter_held", "no_stake"))
                or o["sport"] != sport or o["variant"] != "standard" or o["platform"] not in ("prizepicks", "underdog")
                or f["version"] != protocol.MODEL_VERSION or f["artifact_sha256"] != protocol.MODEL_ARTIFACT_SHA256
                or type(f["sample"]) is not int or f["sample"] < (1 if sport in ("cod", "valorant") else forecast.MIN_GAMES)
                or not _num(f["projection"]) or coverage(sport, o["stat"], o["scope"]) != "no_forecast"):
            return None
        if f.get("shown_model"):
            from . import mlbwnba
            if not cfb_role.serves(sport, o["stat"], f) and (
                    f["shown_model"] != mlbwnba.VERSION or o["stat"] not in mlbwnba.SHOWN.get(sport, ())):
                return None
        po, pu, pp = f["p_over"], f["p_under"], f["p_push"]
        side = model_side(po, pu)
        if (not side or not isinstance(o["sides"].get(side), dict) or not (_num(pp) and 0 <= pp < 1)
                or abs(po + pu + pp - 1) > 1e-6 or min(po, pu) <= 0):
            return None
        p = max(po, pu) / (1 - pp)
        checked = pol["chances"].get(side)
        if 0.5 < p < 1 and _num(checked) and 0.5 < checked < 1 and abs(p - checked) <= 1e-6:
            # The decision engine conditions on over + under. Match its exact value at band boundaries.
            return nsp.estimate_band(checked)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        pass
    return None


_BOARD = {}
# The quote reader serializes file reads only. Concurrent cache misses were
# still re-gating and encoding several copies of a multi-MB board, and a
# slower encoder could install its older answer after a newer one.
_BOARD_LOCKS = {sport: threading.Lock() for sport in NEW_SPORTS}


def board(root, sport, env=None, now=None):
    """(status, body). The encoded member board of one sport, re-encoded only when the file or the policy state changes."""
    env = os.environ if env is None else env
    if not member_on(sport, env):
        return 404, {"error": "not found"}
    lock = _BOARD_LOCKS[sport]
    if not lock.acquire(blocking=False):
        from .. import web
        if not lock.acquire(timeout=web.REQUEST_BUDGET_S):
            raise web.Busy("member board is being prepared")
    try:
        # Check the source, expiry clock and eligibility *after* waiting.
        # No cached bytes are handed to a waiter without these checks.
        if not member_on(sport, env):
            return 404, {"error": "not found"}
        return _board_for_reader(root, sport, env, now)
    finally:
        lock.release()


def _board_for_reader(root, sport, env, now):
    from .current_quotes import current
    from . import player_images
    doc = current(root, sport, env, now)
    if doc is None:
        return 503, {"error": "board_unavailable"}
    from .valcod_release import board_env, board_key as valcod_board_key    # valcod-1220
    from . import physical_release
    env = board_env(root, sport, env)                   # valcod-1220: regate reads THIS root's cohort artifacts
    env = physical_release.board_env(root, sport, env)
    from gradecore import new_sports_policy as nsp
    art = (env.get(nsp.ARTIFACT_ENV) or "").strip()
    if art:
        nsp.load(art)                                   # stat per call (re-read when the file changes): the key below follows it
    research_on = env.get("SCOUT_RESEARCH_1220") != "0"
    key = (doc["built_at"], id(doc), str(root), art, nsp._cache.get("key") if art else None, research_on)
    from . import valcod_release
    gate = physical_release if sport in physical_release.SPORTS else valcod_release
    bands = env.get("SCOUT_MODEL_BANDS", "1") == "1" and gate.grades_on(sport, env)
    price_faces = research_on and player_images.price_photos_on(env)
    key += (player_images.stamp(Path(root) / sport), bands, price_faces)
    if sport == "cbb":
        dfs_on = research_on and env.get("SPORTS_CBB_DFS_BOXES_0101", "1") == "1"
        dfs_apps = tuple(p for p in ("prizepicks", "underdog") if dfs_on and
                         env.get("SPORTS_CBB_ROTATION", "1") == "1" and gate._platform_on(p, env))
        key += (dfs_on, dfs_apps)
    hit = _BOARD.get(sport)
    esports_key = valcod_board_key(root, sport, env)
    key += esports_key           # valcod-1220: a new / changed / expired cohort artifact re-gates
    physical_key = physical_release.board_key(root, sport, env)
    key += physical_key
    if sport == "nhl":
        nhl_key = nsp.nhl_board_key(env)
        named_on = (research_on and env.get("SPORTS_NHL_NAMED_GAMES_1231", "1") == "1"
                    and env.get("SCOUT_QUOTE_HISTORY", "1") == "1")
        reverified_on = _reverified_on(env)
        key += (nhl_key, named_on, reverified_on)
    from gradecore import open_grades                   # ga-1: a toggle of SCOUT_NEWSPORTS_OPEN / GRADE_ALL_OPEN re-gates
    key += (open_grades.key(env),)
    if hit is not None and hit[0] == key:
        return 200, hit[1]
    public = regate(doc, env)
    public.pop("_nhl_full_pass", None)  # detached worker seals belong to the quote reader alone
    if sport == "cbb" and not dfs_on:
        public.pop("dfs_blocks", None)
    elif sport == "cbb" and len(dfs_apps) < 2 and isinstance(public.get("dfs_blocks"), dict):
        # Disabling a source also covers a retained pre-rollback document.
        packet = public.pop("dfs_blocks")
        try:
            omitted = packet.get("rotation", {})
            hidden = set(omitted) - {r["row_id"] for r in public["rows"] if r["offer"]["platform"] in dfs_apps}
            keep = {k: v for k, v in packet["rows"].items() if k not in hidden}
            if keep:
                public["dfs_blocks"] = dict(packet, rows=keep,
                    rotation={k: v for k, v in omitted.items() if k in keep}) if omitted else packet
        except (KeyError, TypeError, AttributeError):
            pass  # A malformed optional component must never take down a board.
    if sport == "nhl" and not named_on:
        public.pop("nhl_named_games", None)
    if sport == "nhl" and not reverified_on:
        public.pop("nhl_reverified_games", None)
    if bands:
        # The same inputs form part of the physical/esports board keys above.
        active = {p for p in ("prizepicks", "underdog") if gate._platform_on(p, env)}
        # A withdrawn decision must never reappear as a band. Only use unreleased forecasts.
        for i, row in enumerate(public["rows"]):
            built = doc["rows"][i].get("policy") or {}
            # ga-1: a letter only the open gate gave was never a released decision - its rollback shows the band at once
            if ("forecast" in row and (row.get("offer") or {}).get("platform") in active
                    and (not built.get("letters") or (built.get("ga") and not (row.get("policy") or {}).get("letters")))):
                band = _model_band(sport, row)
                if band:
                    public["rows"][i] = dict(row, model_grade=band)
    period_refs = {}
    images = player_images.for_board(
        Path(root) / sport, sport, public["rows"], board=public if price_faces else None,
        at=(now or datetime.now(timezone.utc)).timestamp(), period_refs=period_refs)
    if images:
        public["images"] = images
        if period_refs:
            public["period_photo_refs"] = period_refs
    if not research_on:  # Also honor rollback while the file is still from the previous build.
        public.pop("research_prices", None)
        public.pop("research_maps", None)
        public.pop("research_boxes", None)
        public.pop("research_weather", None)
        public.pop("game_teams", None)
    body = _canon(public).encode("utf-8")
    if ((sport == "nhl" and nhl_key != nsp.nhl_board_key(env))
            or physical_key != physical_release.board_key(root, sport, env)
            or esports_key != valcod_board_key(root, sport, env)):
        # Keep research available during an atomic table swap. Do not cache
        # the interim response or carry a grade across a policy change.
        public["rows"] = [dict(row, policy=_withheld(row["policy"])) if (row.get("policy") or {}).get("letters")
                          else row for row in public["rows"]]
        return 200, _canon(public).encode("utf-8")
    _BOARD[sport] = (key, body)
    return 200, body


def _find(doc, rid):
    for row in doc.get("rows") or []:
        if row.get("row_id") == rid:
            return row
    return None


def validate(root, sport, q, env=None, now=None):
    """Slip-time re-validation of one leg against the current snapshot and the current policy. -> (status, body)."""
    env = os.environ if env is None else env
    if not member_on(sport, env):
        return 404, {"error": "not found"}
    rid, side = q.get("id"), q.get("side")
    if not isinstance(rid, str) or not _ID_RE.match(rid) or side not in ("over", "under"):
        return 400, {"error": "bad leg"}
    live_nhl = sport == "nhl" and now is None
    now = now or datetime.now(timezone.utc)
    from .current_quotes import current
    doc = current(root, sport, env, None if live_nhl else now)
    if live_nhl:
        # A leg can lock while this request waits for the current hockey file.
        now = datetime.now(timezone.utc)
    if doc is None:
        return 200, {"ok": False, "problems": ["stale"], "current": None}
    row = _find(doc, rid)
    if row is None or (row.get("offer") or {}).get("sport") != sport:
        return 200, {"ok": False, "problems": ["gone"], "current": None}
    if "forecast" not in row:
        return 200, _validate_bare(row, q, side, now)
    o, j = row["offer"], row["join"]
    problems = []
    if _instant(o["start"]) <= now:
        problems.append("started")
    if _instant(j["expires_at"]) <= now:
        problems.append("expired")
    # each source re-checked from its own timestamp (a row written before these fields existed is stale, never fresh)
    for k, limit in (("quote_observed_at", QUOTE_MAX_AGE_S), ("forecast_confirmed_at", FORECAST_MAX_AGE_S),
                     ("source_checked_at", SOURCE_MAX_AGE_S)):
        try:
            age = (now - _instant(j[k])).total_seconds()
        except (KeyError, TypeError, ValueError):
            age = None
        if age is None or not 0 <= age <= limit:
            if "stale" not in problems:
                problems.append("stale")
    try:
        line = float(q.get("line"))
    except (TypeError, ValueError):
        line = None
    if q.get("rev") != o["revision"] or line is None or line != float(o["line"]):
        problems.append("moved")
    if side not in (o.get("sides") or {}):
        problems.append("side")
    if (q.get("variant") not in (None, "") and q.get("variant") != o["variant"]) or o["variant"] not in VARIANTS:
        problems.append("variant")
    pol = _policy(sport, o, {"outcome_probs": {"over": row["forecast"]["p_over"], "under": row["forecast"]["p_under"],
                                               "push": row["forecast"]["p_push"]},
                             "version": row["forecast"]["version"], "artifact_sha256": row["forecast"]["artifact_sha256"],
                             "shown_model": row["forecast"].get("shown_model", row["forecast"]["version"])},
                  env, root)                            # valcod-1220
    stored = row.get("policy") or {}
    if pol is None or not pol["slip_ok"] or not stored.get("slip_ok") or pol["letter"] != stored.get("letter") \
            or pol["chosen_side"] != stored.get("chosen_side"):
        problems.append("withheld")
    return 200, {"ok": not problems, "problems": problems,
                 "current": {"row_id": rid, "rev": o["revision"], "line": o["line"], "variant": o["variant"],
                             "sides": sorted(o.get("sides") or {}), "forecast_id": row["forecast"]["id"],
                             "letter": pol["letter"] if pol else None, "slip_ok": bool(pol and pol["slip_ok"]),
                             "chosen_side": pol["chosen_side"] if pol else None, "expires_at": j["expires_at"]}}


def _validate_bare(row, q, side, now):
    """An unjoined row is never a leg: always "withheld", plus every offer-side problem it has (same codes as a joined row)."""
    o, qt = row.get("offer") or {}, row.get("quote") or {}
    problems = []
    try:
        if _instant(o["start"]) <= now:
            problems.append("started")
    except (KeyError, TypeError, ValueError):
        problems.append("started")
    try:
        if _instant(qt["expires_at"]) <= now:
            problems.append("expired")
        age = (now - _instant(qt["observed_at"])).total_seconds()
    except (KeyError, TypeError, ValueError):
        age = None
    if age is None or not 0 <= age <= QUOTE_MAX_AGE_S:
        problems.append("stale")
    try:
        line = float(q.get("line"))
    except (TypeError, ValueError):
        line = None
    if q.get("rev") != o.get("revision") or line is None or not _num(o.get("line")) or line != float(o["line"]):
        problems.append("moved")
    if side not in (o.get("sides") or {}):
        problems.append("side")
    if (q.get("variant") not in (None, "") and q.get("variant") != o.get("variant")) or o.get("variant") not in VARIANTS:
        problems.append("variant")
    problems.append("withheld")
    return {"ok": False, "problems": problems,
            "current": {"row_id": row.get("row_id"), "rev": o.get("revision"), "line": o.get("line"), "variant": o.get("variant"),
                        "sides": sorted(o.get("sides") or {}), "forecast_id": None, "letter": None, "slip_ok": False,
                        "chosen_side": None, "expires_at": qt.get("expires_at")}}


def _forecast_by_id(path, fid):
    """The forecast receipt payload of id `fid`, live first, then the sealed archive (receipt_archive read-through)."""
    from . import receipt_archive
    path = Path(path)
    if not path.exists():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as con:
        con.execute("BEGIN")
        try:
            row = con.execute("SELECT payload FROM forecasts WHERE id=?", (fid,)).fetchone()
            if row is None:
                found = receipt_archive._lookup(con, receipt_archive._root_of(path), "forecasts", "payload", "id=?", (fid,))
                row = found[0] if found else None
        finally:
            con.rollback()
    return json.loads(row[0]) if row else None


def settle_answers(root, sport, ids):
    """{forecast id: {"line", "sides": {side: latest settlement receipt summary}}} for decided sides only. Each settlement
    receipt must be of the forecast's own sport, platform, offer, line and resolved event / player."""
    from . import settle                                # never the forecaster: a request reads receipts only
    from .history import number
    root = Path(root)
    fpath, spath = root / FORECAST_DB, root / settle.DB_NAME
    out = {}
    for fid in ids:
        r = _forecast_by_id(fpath, fid)
        if not r or r.get("sport") != sport or r.get("status") != "ok":
            continue
        ident = r.get("identity") or {}
        line = number(r.get("line"))
        sides = {}
        for side in sorted(((r.get("quote") or {}).get("sides") or {})):
            key = settle.offer_key({"sport": sport, "platform": r["platform"], "offer_id": str(r["offer_id"]),
                                    "side": side, "line": line})
            chain = settle.history_of(spath, key)
            if not chain:
                continue
            last = chain[-1]
            # the settlement must be of this forecast's EXACT market: sport, resolved event and player, stat, period, line
            if last.get("status") not in OUTCOMES or last.get("event_id") != ident.get("event_id") \
                    or last.get("player_id") != ident.get("player_id") or last.get("sport") != sport \
                    or last.get("stat") != r.get("market") or last.get("scope") != r.get("period") \
                    or number(last.get("line")) != line:
                continue
            from .valcod_settle import withdrawn        # valcod-1220: a rolled-back overlay rule's results leave Track
            if withdrawn(last):
                continue
            sides[side] ={"status": last["status"], "value": last.get("value"), "outcome": last.get("outcome"),
                           "receipt_id": last.get("id"), "seq": last.get("seq"), "settled_at": last.get("settled_at")}
        if sides:
            out[fid] = {"line": line, "sides": sides}
    return out


def settle_route(root, sport, q):
    if sport not in NEW_SPORTS:
        return 404, {"error": "not found"}
    ids = [x for x in (q.get("ids") or "").split(",") if x]
    if not ids or len(ids) > SETTLE_IDS_MAX or any(not _FID_RE.match(x) for x in ids):
        return 400, {"error": "bad ids"}
    return 200, {"sport": sport, "results": settle_answers(root, sport, list(dict.fromkeys(ids)))}


# Only private comparisons rotate. The two pair sidecars, listed research,
# member snapshots and refits run on every eligible pass as before.
_TRIAL_GROUPS = (
    ('pg09', 'roles_nba'),
    ('usage_cfb', 'td_split', 'period_nhl'),
    ('period_cfb', 'roles_nfl', 'power_play'),
    ('usage_nhl', 'published', 'receiving'),
)


def _trial_turn(root, elapsed):
    """Stay ahead of the 60 s member cadence when the primary pass ran long."""
    all_trials = {name for group in _TRIAL_GROUPS for name in group}
    if not 35 <= elapsed < 65 or os.getenv('SPORTS_MEMBER_TRIAL_ROTATION_1226', '1') != '1':
        return all_trials
    # New child process each run. Advance on busy passes only, independent
    # of wall-clock phase or restarts. No athlete data or quote state.
    path = Path(root) / 'member-trial-turn.json'
    try:
        turn = 0
        if path.is_file() and path.stat().st_size <= 64:
            try:
                value = json.loads(path.read_bytes())
                if type(value) is int and 0 <= value < 24:
                    turn = value
            except (ValueError, RecursionError):
                pass
        group = _TRIAL_GROUPS[turn % 4]
        write(path, (turn + 1) % 24)
    except OSError:
        return all_trials
    # At most 4.5 s of private work per busy turn. Even on consecutive
    # late starts each comparison gets a turn within 12 passes, subject
    # to its existing deadline, enablement and storage checks.
    if elapsed >= 55:
        return {group[(turn // 4) % len(group)]}
    return set(group)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m sports.new_sports.member")
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--sport", choices=NEW_SPORTS, action="append")
    a = p.parse_args(argv)
    if not snapshot_on():
        print(json.dumps({"job": VERSION, "status": "disabled"}))
        return 0
    started = time.monotonic()
    report = run(a.root, sports=a.sport)
    if not a.sport:
        # Optional exact-period research follows the normal member publication.
        # It can neither block a primary read nor change the job result.
        try:
            from . import mlbwnba
            # The scheduler starts its clock before this module loads. Reserve
            # 10 s for that startup, final writes and exit. Reuse the refit's
            # shortened timeout calculation without changing its 20 s reserve.
            listed_end = mlbwnba.job_deadline(started) + mlbwnba.JOB_KILL_MARGIN_S - 10.0
            if time.monotonic() < listed_end:
                from .. import pp_slate, listed_research
                directory = a.root or pp_slate.location().parent
                seconds = min(11.0, listed_end - time.monotonic())
                if seconds >= 2.0:  # Leave an existing complete cache alone on very late passes.
                    result = listed_research.run(directory, None, seconds, spare=listed_end - time.monotonic())
                    if result:
                        print(json.dumps({"period_research": result}, sort_keys=True))
        except Exception as exc:
            print(json.dumps({"period_research":type(exc).__name__}))
        # mw-1220 (mlb-wnba-1220) refit: MLB / WNBA mw-1 tables (sports/new_sports/mlbwnba.py refit), after the boards are
        # written and after the listed_research step (at most 11 s); only for a sport whose member switch is
        # on and whose board has rows, only when the file is > 6 h old, and only when 1.25x the last measured refit fits
        # before mlbwnba.job_deadline (scheduler kill - 20 s). Never changes a board.
        if report.get("status") == "ok":
            try:
                from . import mlbwnba
                due = [s for s in mlbwnba.SPORTS if member_on(s) and ((report.get("sports") or {}).get(s) or {}).get("rows")]
                if due:
                    output = mlbwnba.refit(a.root or _default_root(), sports=due, deadline=mlbwnba.job_deadline(started))
                    if any(v in ("refit", "timeout", "deferred") for v in output.values()):
                        print(json.dumps({"mw1_tables": output}, sort_keys=True))
            except Exception as exc:
                print(json.dumps({"mw1_tables": type(exc).__name__}))
        # /mw-1220 refit
        # PG-09 pass is read-only on all normal stores and runs after both publications.
        spare = 68 - (time.monotonic() - started)
        trials = _trial_turn(a.root or _default_root(), 68 - spare) if report["status"] == "ok" else set()
        if "pg09" in trials and 68 - (time.monotonic() - started) >= 3:
            try:
                from . import period_trials
                trial = period_trials.run(a.root or _default_root())
                print(json.dumps({"pg09":trial},sort_keys=True))
            except Exception as exc:
                print(json.dumps({"pg09":type(exc).__name__}))
        # Separate, dated player-workload comparisons. The existing publisher
        # and PG-09 have priority. Do not use the release path for estimates.
        if report["status"] == "ok":
            for sport in ("cfb", "nhl"):
                if 68 - (time.monotonic() - started) < 1.5:
                    break
                if "usage_" + sport not in trials:
                    continue
                try:
                    from . import usage_trials
                    output = usage_trials.run_one(a.root or _default_root(), sport)
                    if output:
                        print(json.dumps({"usage": sport, "trial": output}, sort_keys=True))
                except Exception as exc:
                    print(json.dumps({"usage": sport, "error": type(exc).__name__}))
            # Reuse earlier official boxes only after member publication.
            if "td_split" in trials and 68 - (time.monotonic() - started) >= 2.5:
                try:
                    from ..model import td_split
                    spare = 68 - (time.monotonic() - started)
                    output = td_split.run(a.root or _default_root(), seconds=max(0.1,min(3.4,spare-0.9)))
                    if output:
                        print(json.dumps({"td_split":output},sort_keys=True))
                except Exception as exc:
                    print(json.dumps({"td_split":type(exc).__name__}))
            for sport in ("cfb", "nhl"):
                if 68 - (time.monotonic() - started) < 1.5:
                    break
                if "period_" + sport not in trials:
                    continue
                try:
                    from . import usage_trials
                    output = usage_trials.run_one(a.root or _default_root(), sport, supplemental=True)
                    if output:
                        print(json.dumps({"period_workload": sport, "trial": output}, sort_keys=True))
                except Exception as exc:
                    print(json.dumps({"period_workload": sport, "error": type(exc).__name__}))
            if "published" in trials and 68 - (time.monotonic() - started) >= 3:
                try:
                    from . import published_trials
                    saved = published_trials.run(a.root or _default_root(), report)
                    if saved:
                        print(json.dumps({"published_trials": saved}, sort_keys=True))
                except Exception as exc:
                    print(json.dumps({"published_trials": type(exc).__name__}))
            # Exact-quarter and half comparisons are optional and local only.
            # The normal boards and existing captures always take precedence.
            for league in ("nba", "nfl"):
                spare = 68 - (time.monotonic() - started)
                if spare < 1.6:
                    break
                if "roles_" + league not in trials:
                    continue
                try:
                    from ..model import period_book
                    recorded = period_book.run_one(a.root or _default_root(), league, seconds=min(2.4, spare-.6))
                    print(json.dumps({"period_roles":league,"result":recorded}, sort_keys=True))
                except Exception as exc:
                    print(json.dumps({"period_roles":league,"error":type(exc).__name__}))
            # Two pregame form means are separate from grades. Keep ordinary
            # boards, single-athlete estimates and earlier trials first.
            for league in ("nba", "nfl"):
                spare = 68 - (time.monotonic() - started)
                if spare < 1.4:
                    break
                try:
                    from ..model import pair_store
                    observed = pair_store.run(a.root or _default_root(), league, seconds=min(1.8, spare-.6))
                    print(json.dumps({"pair_forms":league,"result":observed}, sort_keys=True))
                except Exception as exc:
                    print(json.dumps({"pair_forms":league,"error":type(exc).__name__}))
            # A private CFB comparison may use the remaining worker time.
            # It runs after every existing capture and never changes a board.
            if "receiving" in trials and 68 - (time.monotonic() - started) >= 1.6:
                try:
                    from . import cfb_receiving_trial
                    output = cfb_receiving_trial.run(a.root or _default_root())
                    if output:
                        print(json.dumps({"cfb_receiving": output}, sort_keys=True))
                except Exception as exc:
                    print(json.dumps({"cfb_receiving": type(exc).__name__}))
            if "power_play" in trials and 68 - (time.monotonic() - started) >= 1.6:
                try:
                    from . import nhl_power_play_trial
                    output = nhl_power_play_trial.run(a.root or _default_root())
                    if output:
                        print(json.dumps({"nhl_power_play": output}, sort_keys=True))
                except Exception as exc:
                    print(json.dumps({"nhl_power_play": type(exc).__name__}))
    print(json.dumps(report, sort_keys=True))
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
