"""PG-04F. Read a fixed control after publication. No grade, fit, or stake writer."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import time
from types import SimpleNamespace
import zlib

OPEN = 1797206400  # Dec 14, 2026, 00:00 UTC
END = OPEN + 31 * 86400
CONTROL = "expansion-count-predictive-v1.1"
CALIBRATION = "b991ca1dcb65d4705eae37a62ef6251719778511a131792e7fda9dea186fa053"
REGISTERED = "2fdf6786a8c9f269911ab8773bae26258c5d2c32f3848996e1e3ce060c2601aa"
STORE = "pg04-forward-1213.db"
CAP = 96 * 1024 * 1024
FREE = 1024 * 1024 * 1024
SIDES = ("over", "under")
SPORTS = ("tennis", "soccer")
MAX_ROW = 12288


def enc(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(enc(value)).hexdigest()


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def epoch(s):
    if not isinstance(s, str) or not s or len(s) > 48:
        raise ValueError("unverified clock")
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        raise ValueError("unknown zone")
    return d.timestamp()


def numeric(x):
    return type(x) in (float, int) and math.isfinite(x)


@lru_cache(maxsize=1)
def frozen():
    raw = Path(__file__).with_name("calibration_1213.json").read_text(encoding="utf8").encode()
    if hashlib.sha256(raw).hexdigest() != CALIBRATION:
        raise ValueError("calibration digest mismatch")
    artifact = json.loads(raw)
    if (artifact["version"] != CONTROL or artifact["registration"]["spec"] != REGISTERED
            or artifact["eligible_for_release"] is not False):
        raise ValueError("model or registration mismatch")
    return artifact


def adjust(prob, coeff):
    p = min(1 - 1e-9, max(1e-9, prob))
    z = coeff["intercept"] + coeff["slope"] * (math.log(p) - math.log1p(-p))
    return 1. / (1. + math.exp(-max(-60., min(60., z))))


def direction(p):
    return "over" if p >= .5 else "under"


def classify(old, new, flags):
    if flags.get(new) is None:
        return "availability_unknown"
    if old == new:
        return "unchanged_offered" if flags[new] else "unchanged_unavailable"
    return "flip_offered" if flags[new] else "flip_unavailable"


def blank(o, f, at):
    z = {k: o.get(k) for k in ("sport", "platform", "offer_id", "revision", "stat", "scope",
                                 "variant", "line", "observed_at", "source_updated_at", "start")}
    z.update(issued=utc(at), policy="pg04f-1", calibration=CALIBRATION,
             evidence="forecast_only", entry_id=None, entry_terms=None, entry_ev=None,
             entry_status="unlinked", eligible_for_release=False, source_event=o.get("event_id"),
             source_player=o.get("player_id"), p_void=None, offered={}, multipliers={}, prices={})
    sides = o.get("sides")
    for s in SIDES:
        # Only a non-empty provider side map establishes that an absent key is unavailable.
        v = sides.get(s) if isinstance(sides, dict) else None
        valid = isinstance(v, dict)
        z["offered"][s] = (True if valid else False if isinstance(sides, dict) and sides and s not in sides else None)
        for field, dest in (("multiplier", "multipliers"), ("price", "prices")):
            val = v.get(field) if valid else None
            z[dest][s] = val if numeric(val) and (field != "multiplier" or val > 0) else None
    build = os.environ.get("RENDER_GIT_COMMIT", "")
    z["capture_build"] = build if len(build) == 40 and all(ch in "0123456789abcdef" for ch in build) else None
    # The current service's code is NOT the build that originally issued
    # an old forecast. The forecast ID hashes the original inputs and policy.
    z["feature_cutoff"] = None
    if f:
        z.update({k: f.get(k) for k in ("model_version", "made_at", "projection", "side", "grade", "units",
                                        "p_over", "p_under", "p_push", "p_side", "sample", "grade_policy",
                                        "history_scope", "settlement_scope", "distribution")})
        ident = f.get("identity") or {}
        z.update(forecast_id=f.get("id"), event=ident.get("event_id"), player=ident.get("player_id"),
                 competition=ident.get("competition"), control_hash=digest(f),
                 policy_hash=digest([f.get("grade_policy"), f.get("grade_reason"), f.get("stake_reason"),
                                     f.get("grade"), f.get("units")]),
                 rule_hash=digest([f.get("grade_policy"), f.get("scope_rule"), f.get("history_scope"),
                                   f.get("settlement_scope"), f.get("probability_basis")]))
    return z


def validate(o, f, z, at, published, fact):
    # Only genuinely new base forecasts may enter PG-04F.
    return paired_input(o, f, z, at, published, fact, OPEN)


def paired_input(o, f, z, at, published, fact, control_after):
    """Shared identity, freshness and payout evidence checks for separate shadow trials."""
    from .expansion_offers import finish
    from .tennis_schedule import conflict

    if not OPEN <= at < END:
        return "outside_window"
    if not all(isinstance(o.get(k), str) and o[k].strip() for k in ("stat", "scope", "offer_id", "variant")):
        return "offer_incomplete"
    if (o["sport"] not in SPORTS or o["platform"] not in ("prizepicks", "underdog")
            or not numeric(o["line"]) or o["line"] < 0):
        return "offer_invalid"
    if finish({k: v for k, v in o.items() if k != "revision"})["revision"] != o["revision"]:
        return "offer_revision_mismatch"
    if (set(o.get("sides") or {}) - set(SIDES) or not any(z["offered"].values())
            or None in z["offered"].values()):
        return "availability_unknown"
    if not 0 <= at - epoch(o["observed_at"]) <= 300:
        return "stale_quote"
    if o.get("source_updated_at") and epoch(o["source_updated_at"]) > at:
        return "future_price"
    start = epoch(o["start"])
    if start - at < 1800:
        return "late"
    if not f:
        return "no_exact_forecast"
    if (any(f.get(k) != o[k] for k in ("sport", "stat", "scope", "line", "platform", "offer_id", "start"))
            or f.get("offer_revision") != o["revision"]):
        return "forecast_mismatch"
    if f.get("model_version") != CONTROL or f.get("calibrated") is not False:
        return "other_model"
    if not all(isinstance(z.get(k), str) and z[k].strip() for k in ("forecast_id", "event", "player", "competition")):
        return "unresolved_identity"
    made = epoch(f["made_at"])
    if made < control_after:
        return "pre_registration"
    if not made <= published <= at or at - published > 600:
        return "stale_publication"
    if not fact or fact.get("identity") != f.get("identity"):
        return "changed_identity"
    event = fact.get("event") or {}
    if (event.get("status") != "scheduled" or event.get("event_id") != z["event"]
            or not event.get("start") or epoch(event["start"]) != start):
        return "schedule_unconfirmed"
    if z["sport"] == "tennis" and conflict(o, fact):
        return "schedule_conflict"
    if f.get("side") not in SIDES or z["offered"].get(f["side"]) is not True:
        return "control_unavailable"
    p, u, push, side = (z[k] for k in ("p_over", "p_under", "p_push", "p_side"))
    if (not all(numeric(x) and 0 <= x <= 1 for x in (p, u, push, side))
            or abs(p + u + push - 1.) > 1e-7 or p + u <= 1e-9):
        return "bad_mass"
    if abs((p if f["side"] == "over" else u) / (p + u) - side) > 1e-7:
        return "wrong_probability_basis"
    return None


def prediction(o, f, at, published, fact):
    """No inference from a blank side flag, missing entry or later correction."""
    z = blank(o, f, at)
    z.update(published=utc(published))
    reason = validate(o, f, z, at, published, fact)
    if reason:
        return dict(z, reason=reason)
    key = "|".join((z["sport"], z["stat"], z["scope"], z["platform"], z.get("settlement_scope") or "unknown"))
    coeff = frozen()[z["sport"]]["fits"].get(key) or {}
    p = z["p_over"] / (z["p_over"] + z["p_under"])
    z.update(control=p, neutral=direction(p), cohort=key, prior_n=coeff.get("n", 0),
             prior_events=coeff.get("events", 0), probability_basis="over_given_decision")
    if "slope" not in coeff:
        return dict(z, reason=coeff.get("reason", "untrained"))
    q = adjust(p, coeff)
    return dict(z, reason=None, candidate=q, candidate_under=1-q, candidate_side=direction(q),
                neutral_change=classify(z["neutral"], direction(q), z["offered"]),
                selected_change=classify(z["side"], direction(q), z["offered"]))

def disk_ok(path):
    if shutil.disk_usage(path.parent).free < FREE:
        return False
    return sum(p.stat().st_size for p in (path, Path(str(path)+"-wal"), Path(str(path)+"-journal"))
               if p.exists()) < CAP - 2 * 1024 * 1024


def write_rows(path, rows, deadline, *, clock=time.time):
    """One bounded private DB. Dedupe a repeated observation by immutable evidence.

    Persist omissions as well as estimates. A later valid pair never replaces a
    prior rejection. No time-only revision churn and no outcome lookups here.
    """
    n, saved, reasons = 0, 0, {}
    state = "complete"
    if not disk_ok(path):
        return dict(state="storage_hold", issued=0, examined=0)
    if time.monotonic() >= deadline:
        return dict(state="deadline", issued=0, examined=0)
    with closing(sqlite3.connect(path, timeout=.05)) as db:
        db.execute("PRAGMA cache_size=-1024")
        block = db.execute("PRAGMA page_size").fetchone()[0]
        db.execute(f"PRAGMA max_page_count={CAP // block}")
        db.execute("CREATE TABLE IF NOT EXISTS issued(seq INTEGER PRIMARY KEY, evidence TEXT UNIQUE NOT NULL,"
                   "issued REAL NOT NULL, start REAL, payload BLOB NOT NULL)")
        # Commit small batches so busy slates can resume after interruption.
        for r in rows:
            if time.monotonic() >= deadline:
                state = "deadline"
                break
            n += 1
            reason = r["reason"] or "pair"
            reasons[reason] = reasons.get(reason, 0) + 1
            key = digest([r.get(k) for k in ("sport", "platform", "offer_id", "revision", "forecast_id",
                                              "control_hash", "calibration", "reason")])
            data = enc(r)
            if len(data) > MAX_ROW:
                raise ValueError("oversized evidence")
            try:
                start = epoch(r.get("start"))
            except (ValueError, TypeError, OverflowError):
                start = None
            if not r["reason"] and (start is None or start - clock() < 1800):
                state = "boundary"
                continue
            inserted = db.execute("INSERT INTO issued(evidence,issued,start,payload) VALUES (?,?,?,?) "
                                  "ON CONFLICT(evidence) DO NOTHING",
                                  (key, epoch(r["issued"]), start, zlib.compress(data, 2)))
            saved += inserted.rowcount
            if n % 48 == 0:
                db.commit()
                if not disk_ok(path):
                    state = "storage_hold"
                    break
        db.commit()
        total = db.execute("SELECT COALESCE(max(seq),0) FROM issued").fetchone()[0]
    return dict(state=state, added=saved, examined=n, counts=reasons, last=total,
                db_bytes=path.stat().st_size)


def issue(sport, cycle, deadline):
    """Run only after successful publication, in unused learning time.

    No requests, no write access to any product database and no execution
    in the member service. A stale schedule cannot be made new by a price.
    """
    if sport not in SPORTS or os.getenv("SPORTS_FORWARD_CAL_1213", "1") != "1":
        return {"state": "off"}
    at = time.time()
    if at >= END:
        return {"state": "ended"}
    if time.monotonic() >= deadline:
        return {"state": "deferred"}
    from . import expansion_board as boards, expansion_forecasts as fc, expansion_research as research

    frozen()
    if at < OPEN:
        return {"state": "registered", "opens": utc(OPEN), "calibration": CALIBRATION}
    status, board = boards.board(SimpleNamespace(query={"sport": sport}))
    if status != 200 or board.get("sport") != sport:
        return {"state": "feed_missing"}
    current = fc.attach(sport, board)
    if current.get("forecasts_at") != cycle:
        return {"state": "publication_changed"}
    published = epoch(cycle)
    facts = research.saved(sport).get("players", {})
    directory = boards.root(sport)
    offers = current["offers"]
    # Avoid permanently dropping the last page on unusually large slates.
    offset = (int(at) // 60 * 127) % max(1, len(offers))

    def rows():
        for i in range(len(offers)):
            if time.monotonic() >= deadline:
                break
            o = offers[(offset + i) % len(offers)]
            observed = time.time()
            if observed >= END:
                break
            try:
                if o.get("sport") != sport:
                    raise ValueError("sport")
                f = current["forecasts"].get(fc.offer_key(o))
                fact = facts.get(research.key(o))
                row = prediction(o, f, observed, published, fact)
                if len(enc(row)) > MAX_ROW:
                    raise ValueError("size")
            except (ValueError, KeyError, ArithmeticError, TypeError, AttributeError):
                row = dict(sport=sport, platform=o.get("platform"), revision=o.get("revision"),
                           offer_id=o.get("offer_id"), reason="invalid_input", issued=utc(observed),
                           calibration=CALIBRATION, eligible_for_release=False)
            yield row

    info = write_rows(directory/STORE, rows(), deadline)
    if info["examined"] != len(offers) and info["state"] == "complete":
        info["state"] = "partial"
    return dict(info, total_offers=len(offers), calibration=CALIBRATION)


def capture(sport, cycle, deadline):
    t = time.monotonic()
    try:
        return {**issue(sport, cycle, min(t + .85, deadline)), "seconds": round(time.monotonic() - t, 3)}
    except Exception as exc:
        return dict(state="error", reason=type(exc).__name__)


def unpack(blob):
    stream = zlib.decompressobj()
    data = stream.decompress(blob, MAX_ROW + 1)
    if len(data) > MAX_ROW or not stream.eof or stream.unused_data:
        raise ValueError("bad row")
    return json.loads(data)


def export(sport, after, through, limit):
    """Owner-only, stable prefix, compact and independent of feed updates."""
    from .expansion_board import root

    if (sport not in SPORTS or not 0 <= after < 2**53 or not 1 <= limit <= 120
            or (through is not None and not after <= through < 2**53)):
        raise ValueError("cursor")
    path = root(sport) / STORE
    items, high = [], 0
    if path.exists():
        uri = path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=.1)) as db:
            high = db.execute("SELECT COALESCE(max(seq),0) FROM issued").fetchone()[0]
            if through is not None and through <= high:
                high = through
            items = db.execute("SELECT seq,payload FROM issued WHERE seq>? AND seq<=? ORDER BY seq LIMIT ?",
                               (after, high, limit)).fetchall()
    if (through is not None and high != through) or high < after:
        raise ValueError("cursor range")
    if len(items) != min(limit, high - after):
        raise ValueError("missing receipt")
    return dict(sport=sport, schema="pg04f-1", through=high, eligible_for_release=False,
                opens=utc(OPEN), closes=utc(END), calibration=CALIBRATION,
                next=items[-1][0] if items and items[-1][0] < high else None,
                rows=[dict(unpack(payload), seq=seq) for seq, payload in items])


def http_admin(req):
    q = req.query
    if not set(q) <= {"sport", "through", "after", "limit"}:
        return 400, {"error": "bad page"}
    try:
        return 200, export(q.get("sport"), int(q.get("after", 0)),
                           int(q["through"]) if "through" in q else None, int(q.get("limit", 100)))
    except (ValueError, TypeError):
        return 400, {"error": "invalid range or receipt"}
    except (sqlite3.Error, OSError, zlib.error):
        return 503, {"error": "receipts unavailable"}
