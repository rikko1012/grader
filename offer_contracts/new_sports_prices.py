"""Compact optional quoted alternatives. No offer here grants eligibility."""
from datetime import datetime, timezone
from itertools import islice
import hashlib
import json
import math
import os
import re

from history_point import ladders


PP, UD = "prizepicks", "underdog"
SPORTS = ("nhl", "cfb", "cbb", "wnba", "mlb", "valorant", "cod")
MAX_WIRE = 3_500_000
MAX_GROUPS = 2400
MAX_PERIOD_GROUPS = 1200
PERIOD_SCOPE = {"nhl": "first_period", "cfb": "first_half"}
PERIOD_COUNTS = ("received", "prices", "groups", "rejected", "capacity", "unavailable")
MAX_PRICES = 24
LIFE = 300
ANALYSIS_LIFE = 180
# nhl-blink-1230. 180 s is the life of the worker's document, not of what a first-period proof says: his finished games at one exact
# offer. The next document needs up to 260 s to reach a board (passes up to 194 s apart, then 35 to 65 s), so every first period on it
# lost its games together until then. This one kind of proof holds PROOF_LIFE from the pass which issued it, never past the offer's own
# end, the start, a lock or the six hours of its two sources (nhl_period.source_end). Prices, full games and other sports keep 180 s.
PROOF_LIFE = 300
PROOF_SWITCH = "SCOUT_NHL_1P_PROOF_1230"          # "0" on either service = 180 s on both
IDENTITY = ("event_id", "player_id", "player", "role", "team", "team_name", "teams",
            "opponent", "opponent_name", "match", "stat", "label", "scope", "start")
OFFER = (*IDENTITY, "offer_id", "variant", "line", "revision")


def enabled(app):
    return (app in (PP, UD) and os.environ.get("SCOUT_RESEARCH_1220") != "0"
            and (app != PP or ladders.enabled()))


def proof_on():
    return os.getenv(PROOF_SWITCH, "1") == "1"


def proof_life(block):
    """The life the issuing pass stamped on its block, and only while this service reads it too. Everything else: ANALYSIS_LIFE."""
    if (proof_on() and isinstance(block, dict) and (block.get("sport"), block.get("platform")) == ("nhl", PP)
            and type(block.get("nhl_1p_life")) is int and block["nhl_1p_life"] == PROOF_LIFE):
        return PROOF_LIFE
    return ANALYSIS_LIFE


def is_period(sport, compact):
    return sport == "nhl" and compact[OFFER.index("scope")] == "first_period"


def with_held(sport, block):
    """groups(), each with the proof kept beside it. Past 180 s a proof travels in its own field: a reader of before refuses a whole
    offer over an older proof inside it, and must go on showing the price instead."""
    held = block.get("nhl_1p_held") if proof_life(block) > ANALYSIS_LIFE else None
    for item in groups(sport, block["other"]):
        if isinstance(held, dict) and item[2] is None and is_period(sport, item[0]):
            oid = item[0][OFFER.index("offer_id")]
            if isinstance(oid, str) and oid in held:
                item = [item[0], item[1], held[oid]]
        yield item


def periods_on():
    return enabled(PP) and os.getenv("SCOUT_PP_PERIOD_PRICES", "1") == "1"


def period_counts(report):
    """Return aggregate counts only, with an exact partition of the source."""
    if not isinstance(report, dict) or not all(
            type(report.get(k)) is int and 0 <= report[k] <= 100000 for k in PERIOD_COUNTS):
        return
    if (report["groups"] <= report["prices"] and
            sum(report[k] for k in ("prices", "rejected", "capacity", "unavailable")) == report["received"]):
        return {k:report[k] for k in PERIOD_COUNTS}


def price_warning(row):
    """An observed capacity or unavailable partition in a fresh combined PP read."""
    if (not isinstance(row, dict) or row.get("platform") != PP or row.get("source") != "combined"
            or row.get("sport") not in SPORTS or row.get("state") not in ("fresh","empty")
            or row.get("within_quote_window") is not True or row.get("over_member_ttl")
            or type(row.get("age_s")) not in (int,float) or not 0 <= row["age_s"] < LIFE
            or not enabled(PP)):
        return
    received, n = row.get("received"), row.get("price_capacity")
    held = (n if row["state"] == "fresh" and type(received) is int and type(n) is int
            and 0 < n <= received <= 100000 else 0)
    tab = period_counts(row.get("period_prices"))
    if (row["sport"] not in PERIOD_SCOPE or not periods_on() or not tab
            or not 0 < tab["received"] or tab["groups"] > MAX_PERIOD_GROUPS
            or tab["prices"] > tab["groups"] * MAX_PRICES):
        tab = None
    if held or (tab and (tab["capacity"] or tab["unavailable"])):
        detail = dict(sport=row["sport"], platform=PP, price_capacity=held)
        if tab:
            detail["period_prices"] = tab
        return detail


def groups(sport, rows):
    """The writer orders full-game groups first. An optional tab cannot displace them."""
    scope = PERIOD_SCOPE.get(sport)
    extra = MAX_PERIOD_GROUPS if scope and periods_on() else 0
    regular = MAX_GROUPS
    for item in islice(rows, MAX_GROUPS + extra):
        if not (isinstance(item, list) and len(item) == 3 and isinstance(item[0], list)
                and len(item[0]) == len(OFFER) + 1):
            continue
        if scope and item[0][OFFER.index("scope")] == scope:
            if not extra:
                continue
            extra -= 1
        else:
            if not regular:
                continue
            regular -= 1
        yield item


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and abs(value) <= 1_000_000


def ts(s):
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if not t.tzinfo:
        raise ValueError("missing zone")
    return t.timestamp()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False,
                                    separators=(",", ":")).encode()).hexdigest()[:32]


def sized_digest(value):
    """The same canonical stamp and the exact number of bytes passed to it."""
    data = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()[:32], len(data)


def ident(o):
    return (o["sport"], o["platform"], *(tuple(o[k]) if k == "teams" else o.get(k) for k in IDENTITY))


def seal(o, prices):
    return digest([o["sport"], o["platform"], o["observed_at"], [o.get(k) for k in OFFER], o["sides"], prices])


def mask(o):
    return int("over" in o["sides"]) + 2 * int("under" in o["sides"])


def valid(o):
    app = o["platform"]
    sport = o["sport"]
    if sport not in SPORTS or app not in (PP, UD) or not number(o["line"]):
        return False
    keys = ("event_id", "player_id", "offer_id", "player", "team", "opponent", "label", "scope", "stat", "start")
    for k in keys:
        value = o.get(k)
        if (not isinstance(value, str) or not 0 < len(value) <= 160 or value.strip() != value
                or "\n" in value or "\r" in value or "\0" in value):
            return False
    prefix = sport + ":" + app + ":"
    pair = o.get("teams")
    # On esports PP sends the exact opponent + duration as the description,
    # and no away/home metadata. The collector checks its league and game IDs.
    named = (sport in ("valorant", "cod") and app == PP and pair == []
             and o.get("match") == o["opponent"] + " " + o["label"].rsplit(" ", 1)[0])
    return (all(o[k].startswith(prefix) and len(o[k]) > len(prefix) for k in ("event_id", "player_id"))
            and o["team"] != o["opponent"] and " + " not in o["player"]
            and (named or (isinstance(pair, list) and len(pair) == 2 and set(pair) == {o["team"], o["opponent"]}))
            and re.fullmatch(r"[0-9a-f]{64}", o["revision"]) is not None
            and ts(o["observed_at"]) < ts(o["start"]))


def pack(o):
    return [o.get(k) for k in OFFER] + [mask(o)]


def unpack(sport, seen, data):
    if not isinstance(data, list) or len(data) != len(OFFER)+1 or type(data[-1]) is not int or data[-1] not in (1, 2, 3):
        return
    o = dict(zip(OFFER, data), platform=PP, sport=sport, observed_at=seen)
    o["sides"] = {side:{"multiplier":None} for bit, side in ((1,"over"),(2,"under")) if data[-1] & bit}
    if o["variant"] in ladders.TYPES and valid(o):
        return o


def public(rows, offer, now, limit):
    """Read only the exact primary's own provider, capture, sides and current clock."""
    try:
        app, seen = offer["platform"], offer["observed_at"]
        if not enabled(app) or not rows or not valid(offer):
            return []
        partial = app == PP and offer["scope"] == PERIOD_SCOPE.get(offer["sport"])
        if partial and (not periods_on() or mask(offer) != 1 or offer["variant"] not in ("demon","goblin")):
            return []
        stamp, choices = rows
        if not isinstance(choices, list) or not 0 < len(choices) <= MAX_PRICES or stamp != seal(offer, choices):
            return []
        end = min(ts(offer["start"]), ts(seen) + LIFE, limit)
        if not ts(seen) <= now < end:
            return []
        result, known = [], set()
        for item in choices:
            kind, line, bits = item[:3]
            pair = kind, line
            if (not number(line) or type(bits) is not int or bits not in (1,2,3)
                    or pair in known or (offer["variant"] == "standard" and line == offer["line"])):
                return []
            known.add(pair)
            expires = end
            data = dict(platform=app, line_type=kind, line=line, over=bool(bits & 1), under=bool(bits & 2), seen_at=seen)
            if app == PP:
                if (len(item) != 3 or kind not in ladders.TYPES
                        or (partial and (bits != 1 or line <= 0 or kind not in ("demon","goblin")))):
                    return []
            else:
                if len(item) != 6 or kind != "alternate" or not number(item[3] - ts(seen)):
                    return []
                expires = min(end, item[3])
                if expires <= now:
                    continue
                for bit, mult, name in ((1,item[4],"over_multiplier"), (2,item[5],"under_multiplier")):
                    if bits & bit:
                        if not number(mult) or mult <= 0:
                            return []
                        data[name] = mult
                    elif mult is not None:
                        return []
            result.append(dict(data, expires_at=iso(expires)))
        if offer["variant"] != "standard" and [offer["variant"], offer["line"], mask(offer)] not in choices:
            return []
        return result
    except (AttributeError, ValueError, OSError, KeyError, TypeError, OverflowError, IndexError):
        return []


def rid(o):
    return "n-" + hashlib.sha256(f'{o["sport"]}|{o["platform"]}|{o["offer_id"]}'.encode()).hexdigest()[:24]


def extra(sport, seen, data, now, life=ANALYSIS_LIFE):
    """Unpack one actual offer. A corrupt optional log cannot substitute another athlete."""
    try:
        compact, prices, analysis = data
        o = unpack(sport, seen, compact)
        if not o:
            return
        until = min(ts(seen) + LIFE, ts(o["start"]))
        if not public(prices, o, now, until):
            return
        row = dict(offer=o, row_id=rid(o), no_forecast="stat_not_graded", price_ladder_only=True)
        evaluated = seen
        if analysis:
            stamp, checked, lock, log = analysis
            if (stamp != digest([sport, seen, compact, checked, lock, log]) or
                    not ts(seen) - (life if is_period(sport, compact) else ANALYSIS_LIFE) <= ts(checked) <= now):
                return
            evaluated = checked
            if lock:
                until = min(until, ts(lock))
                row["source_lock"] = lock
            if log and sport == "nhl" and o["scope"] == "first_period":
                from . import nhl_period
                if not nhl_period.checked(o, log, checked):
                    return
                stop = ts(checked) + ANALYSIS_LIFE
                if life > ANALYSIS_LIFE:
                    # Not the quote's own end: that moves with every price feed. The quote takes the whole offer with it.
                    stop = min(ts(checked) + life, ts(o["start"]), ts(lock) if lock else math.inf, nhl_period.source_end(log))
                if now >= stop:
                    log = None  # A quote can outlive its optional evidence.
                else:
                    row["period_until"] = stop
            if log:
                if (log.get("scope") != o["scope"] or log.get("stat") != o["stat"]
                        or not isinstance(log.get("games"), list) or not 0 < len(log["games"]) <= 20
                        or any(log.get(k) for k in ("schedule_difference","participants","late_roster_at","prior_only"))):
                    return
                row["link"] = {k:log[k] for k in ("event_id", "player_id")}
                row["research_log"] = log
        if now < until:
            row["quote"] = dict(fresh=True, observed_at=seen, evaluated_at=evaluated, expires_at=iso(until))
            return row, prices
    except (AttributeError, TypeError, KeyError, ValueError, OSError, IndexError, OverflowError):
        return
