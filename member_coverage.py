"""Owner-only coverage of actual board records, independent of scrape/job health.

Read the completed grading cache, never build a board or open a provider connection.
Compare only the same publication. The board's separate price attachment has
its own cache entry and never offsets losses in primary offers.
"""
import codecs
import hashlib
import json
import math
import os
import re
import sys
import time
from collections import ChainMap, Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime
from itertools import zip_longest

import primary_offer_parity
import publication_watch

SPORTS = {"nba": "NBA", "nfl": "NFL", "nhl": "NHL", "cbb": "CBB", "cfb": "CFB",
          "soccer": "Soccer", "tennis": "Tennis", "mlb": "MLB", "wnba": "WNBA",
          "cs2": "CS2", "lol": "LoL", "dota": "Dota 2", "valorant": "Valorant", "cod": "CoD"}
_MODULE = {"cs2": "workspace_api", "lol": "workspace_lol", "dota": "workspace_dota",
           "nba": "workspace_sports", "nfl": "workspace_sports",
           "soccer": "workspace_expansion", "tennis": "workspace_expansion"}
PRIMARY = ("prizepicks", "underdog")
SHIFT_S = 20 * 60
CHUNK = 64 * 1024
MAX_ROW = 512 * 1024
MAX_ROWS = 60000
MAX_GROUPS = 512
MAX_REASONS = 12
LOST_KEEP, LOST_ROWS, LOST_S = 8, 12, 86400     # the named losses of a sport: so many events, so many rows each, for a day
_MAX_SOURCES = 48
_LIST = re.compile(br'"(records|exchange_rows|novig_rows|comparison_rows)"\s*:\s*\[')
_CACHED = {}
_PRICE_CACHE = {}
_PRICE_LIST = re.compile(br',\s*"(novig_rows|comparison_rows)"\s*:\s*\[')
_PRICE_FIELD = {"ask": "ask", "chance": "price", "decimal": "price", "raw": "price", "multiplier": "payout"}
_TAG = re.compile(r"[A-Za-z0-9._+\-]{1,56}")
_LAST = {}
_PREPARING = {}


class _Pressure(Exception):
    """Defer this diagnostic without turning an interrupted scan into evidence."""


def _headroom(held=0):
    # A replacement can land during the scan. Leave room for another copy
    # of the exact byte buffers we pin, plus row decoding and reconciliation.
    import membudget
    if not membudget.optional_room(16 + math.ceil(held / 1_000_000)):
        raise _Pressure


def _obj(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _tag(value):
    # Only metric dimensions. No player, matchup, offer ID, member or arbitrary error text.
    return value if isinstance(value, str) and _TAG.fullmatch(value) else "other"


def _unique(pairs):
    out = dict(pairs)
    if len(pairs) != len(out):
        raise ValueError("duplicate field")
    return out


def _reject(_):
    raise ValueError("non-finite value")


def _records(data, envelope=None):
    """Read the primary list. Validate and count any separate price lists without copying them."""
    if not isinstance(data, bytes):
        raise ValueError("missing board")
    offset, wrapper, lists = 0, bytearray(), {}
    while True:
        start = _LIST.search(data, offset, offset + MAX_ROW)
        end = len(data) if start is None else start.end()
        if len(wrapper) + end - offset > MAX_ROW:
            raise ValueError("oversized metadata")
        wrapper.extend(data[offset:end])
        if start is None:
            break
        key = start[1].decode("ascii")
        if key in lists:
            raise ValueError("duplicate list")
        if key == "records":
            offset = yield from _items(data, end)
            lists[key] = None
        else:
            counts = Counter()
            items = _items(data, end)
            while True:
                try:
                    row = next(items)
                except StopIteration as stop:
                    offset = stop.value
                    break
                app = _tag(_obj(row.get("offer")).get("platform"))
                counts[app if app in counts or len(counts) < _MAX_SOURCES else "other"] += 1
            lists[key] = dict(counts)
        wrapper.extend(b"]")
    if "records" not in lists:
        raise ValueError("no record list")
    meta = json.loads(wrapper, object_pairs_hook=_unique, parse_constant=_reject)
    if any(_obj(meta).get(k) != [] for k in lists):
        raise ValueError("invalid list location")
    if envelope is not None:
        envelope.update(meta)
        envelope["price_counts"] = {k: c for k, c in lists.items() if c is not None}


def _items(data, offset):
    """Bounded UTF-8 and JSON decoding, including a split inside a player name."""
    utf = codecs.getincrementaldecoder("utf8")()
    decode = json.JSONDecoder(parse_constant=_reject).raw_decode
    text = ""
    pos = size = read = 0
    need_comma = after_comma = False
    while True:
        if size - pos < 16384 and offset < len(data):
            end = min(offset + CHUNK, len(data))
            text = text[pos:] + utf.decode(data[offset:end], final=end == len(data))
            offset, pos, size = end, 0, len(text)
        while pos < size and text[pos] in " \t\r\n":
            pos += 1
        if pos == size:
            if offset >= len(data):
                raise ValueError("truncated board")
            continue
        if text[pos] == "]":
            if after_comma:
                raise ValueError("trailing comma")
            return offset - len(text[pos + 1:].encode("utf8")) - len(utf.getstate()[0])
        if need_comma:
            if text[pos] != ",":
                raise ValueError("missing delimiter")
            pos += 1
            need_comma, after_comma = False, True
            continue
        try:
            row, end = decode(text, pos)
        except json.JSONDecodeError:
            if offset >= len(data) or size - pos >= MAX_ROW:
                raise
            end = min(offset + CHUNK, len(data))
            text = text[pos:] + utf.decode(data[offset:end], final=end == len(data))
            offset, pos, size = end, 0, len(text)
            continue
        read += 1
        if not isinstance(row, dict) or end - pos > MAX_ROW or read > MAX_ROWS:
            raise ValueError("invalid or oversized board")
        yield row
        pos, need_comma, after_comma = end, True, False
        if read % 512 == 0:
            _headroom()
            time.sleep(0)  # yield to request handling, not a busy wait


def _card_key(pair):
    app, rid = pair
    if type(pair) is tuple and type(app) is str and type(rid) is str:
        return pair
    return str(app), str(rid)


def _key(row):
    o = _obj(row.get("offer"))
    app, rid = o.get("platform"), o.get("offer_id")
    if not isinstance(app, str) or not app or type(rid) not in (str, int) or not str(rid):
        return None
    return app, str(rid)


def _signature(row):
    o, m = _obj(row.get("offer")), _obj(row.get("market"))
    p, event = _obj(row.get("player")), _obj(row.get("event"))
    over, under = _obj(o.get("over")), _obj(o.get("under"))
    return (o.get("revision"), o.get("line"), m.get("stat"), m.get("period"),
            p.get("id") or p.get("key") or p.get("name"), event.get("start_utc"), event.get("id"),
            (over.get("offered"), over.get("payout"), over.get("price"), over.get("ask")),
            (under.get("offered"), under.get("payout"), under.get("price"), under.get("ask")))


def _history(row):
    t = _obj(_obj(row.get("history")).get("l10"))
    if not t:
        return "history_absent"
    n = t.get("n")
    parts = t.get("over"), t.get("under"), t.get("push", 0)
    if type(n) is not int or not 0 <= n <= 10:
        return "history_invalid"
    if not n and all(x in (None, 0) for x in parts):
        return "no_games"
    if any(type(x) is not int or x < 0 for x in parts) or sum(parts) != n:
        return "history_invalid"
    return "history_ready"


def _secondary(row, now):
    """Count separate evidence at publication. Never credit it as a sport forecast.

    The raw no_projection counter, eligibility, recommendations and regression
    flags intentionally stay independent. Do not evaluate an older observation
    against today's clock or treat an expired number as available to a member.
    """
    s, e, o = (_obj(row.get(k)) for k in ("scout", "event", "offer"))
    if not _number(now) or now <= 0:
        return "unverified_display"
    if (e.get("status") != "scheduled" or row.get("stale") or row.get("price_pending")
            or _obj(row.get("state")).get("kind", "ok") != "ok"):
        return "no_secondary"
    seen, start = _ts(o.get("seen_at")), _ts(e.get("start_utc"))
    if not seen or seen > now or not start or start <= now:
        return "no_secondary"
    for deadline in (row.get("history_until"), row.get("inventory_until"), s.get("alternate_until"),
                     e.get("lock_utc"), o.get("expires_at")):
        if deadline is not None and (_ts(deadline) or 0) <= now:
            return "no_secondary"
    if _number(_obj(row.get("dota_estimate")).get("projection")) and row.get("sport") == "dota":
        return "dota_display"
    if s.get("chance_withheld"):
        return "no_secondary"
    h, v = _obj(_obj(row.get("history")).get("l20")), _obj(s.get("offered_estimate"))
    if (row.get("sport") == "nba" and v.get("kind") == "binary" and v.get("side") == "over"
            and _number(v.get("until")) and v["until"] == s.get("alternate_until")
            and type(v.get("n")) is int and 5 <= v["n"] == h.get("n") <= 20
            and _number(v.get("p")) and 0 < v["p"] < 1 and v["p"] != .5
            and row.get("price_ladder_only") and row.get("view_only") and row.get("research_only")
            and row.get("slip_ok") is False and not s.get("units") and not s.get("units_model")
            and o.get("platform") == "prizepicks" and o.get("line") == .5
            and _obj(o.get("over")).get("offered") is True and _obj(o.get("under")).get("offered") is False):
        from history_point.nba_forms import MILESTONES, form_probability
        m = _obj(row.get("market"))
        spec = MILESTONES.get(_tag(m.get("stat")))
        if (spec and m.get("stat_label") == spec[0] and m.get("period") == "full_game"
                and m.get("line_type") == "demon" and h.get("push") == 0
                and all(type(h.get(k)) is int and h[k] >= 0 for k in ("under","over"))
                and h["over"] + h["under"] == v["n"]):
            if v["p"] == form_probability(m["stat"], h["over"], v["n"]):
                return "binary_display"
    pair = _obj(row.get("pair_form"))
    parts = pair.get("components")
    if (pair.get("model") == "paired-p1" and row.get("inventory_only") and row.get("research_only")
            and row.get("slip_ok") is False and o.get("platform") == "prizepicks"
            and _number(pair.get("valid_until")) and pair["valid_until"] > now and _number(pair.get("projection"))
            and isinstance(parts, list) and len(parts) == 2
            and all(isinstance(c, dict) and _number(c.get("mean")) and type(c.get("n")) is int
                    and 3 <= c["n"] <= 20 and c.get("name") and c.get("team") for c in parts)
            and abs(parts[0]["mean"] + parts[1]["mean"] - pair["projection"]) <= .00001
            and not s.get("grade") and not s.get("side")):
        return "paired_display"
    p = _obj(row.get("point_estimate"))
    if (p.get("model") in ("history-p1", "cfb-usage-form-1") and _number(p.get("projection"))
            and type(p.get("n")) is int and 3 <= p["n"] <= 20
            and any(_number(row.get(k)) for k in ("inventory_until", "history_until"))
            and (not s.get("side") or (row.get("price_ladder_only") and row.get("view_only")
                 and row.get("research_only") and row.get("slip_ok") is False and not s.get("grade")
                 and _obj(s.get("hold")).get("code") == "std_line" and s.get("ap") in ("model", "books")
                 and s.get("units") == 0 and s.get("units_model") == 0
                 and s.get("side") in ("over", "under") and _obj(o.get(s["side"])).get("offered") is True))):
        return "form_display"
    return "no_secondary"


def _findings(sport, row, key, signature, start, evidence=None, forms=None, issued_at=None):
    s, o = _obj(row.get("scout")), _obj(row.get("offer"))
    _, line, stat, period, pid, _, _, over, under = signature
    offered = over[0] is True or under[0] is True
    if not (key and row.get("sport") == sport and stat and period and pid and start and _number(line)):
        yield "malformed"
    reference = bool(_obj(row.get("extra")).get("reference_only"))
    if reference:
        yield "reference"
    elif not offered:
        yield "no_side"
    if row.get("inventory_only"):
        yield "inventory"
    if row.get("research_only"):
        yield "research"
    status = _history(row)
    yield status
    # An athlete-only chart can be valid while the match is unlinked.
    # Keep it outside the fixture, forecast and slip evidence counters.
    if sport == "tennis" and status == "history_absent" and row.get("view_only"):
        sample = _obj(row.get("research_sample"))
        if (sample.get("kind") == "player" and _number(line) and sample.get("line") == line
                and _number(sample.get("until")) and sample["until"] > 0
                and _history({"history": sample}) == "history_ready"):
            yield "player_sample"
    if forms is not None and (sport == "nhl" or
            (sport == "cfb" and period in ("full_game", "first_half"))):
        # Missing history can replace both internal IDs while the same
        # PrizePicks offer stays view-only. Bind to the provider terms.
        player, event, market = (_obj(row.get(k)) for k in ("player", "event", "market"))
        if (key and key[0] == "prizepicks" and offered and not reference
                and row.get("price_ladder_only") is True and row.get("view_only") is True
                and event.get("status") == "scheduled" and player.get("name")
                and signature[0] and stat and period and start and _number(line)):
            token = (key[1], signature[0], line, start, event.get("lock_utc"), stat, period,
                     market.get("line_type"), over, under, player["name"], player.get("team"),
                     player.get("opponent"), player.get("role"))
            digest = hashlib.blake2b(repr(token).encode("utf8", "surrogatepass"), digest_size=16)
            flags = 1 if status == "history_ready" else 2
            forms.append((int.from_bytes(digest.digest(), "big") << 5) | flags)
    elif forms is not None and sport != "cfb":
        view = bool(row.get("view_only"))
        ladder = bool(row.get("price_ladder_only"))
        if view:
            yield "view_only"
            if ladder:
                yield "view_ladder"
        if (key and key[0] in PRIMARY and not reference and not ladder and offered
                and stat and period and start and _number(line)):
            # A lost link replaces *both* internal IDs with provider IDs.
            # Match the app's offer independently of that mapping.
            token = (key[1], line, start, _obj(row.get("player")).get("name"))
            digest = hashlib.blake2b(repr(token).encode("utf8", "surrogatepass"), digest_size=16)
            ready = status == "history_ready"
            flags = int(ready and not view) | int(view and not ready) << 1
            forms.append((int.from_bytes(digest.digest(), "big") << 5) | flags)
    numeric = _number(s.get("projection"))
    # An app multiplier can be converted into a display estimate even
    # when an athlete's forecast is missing. Never use that conversion
    # as proof the player's projection survived on an unchanged market.
    payout_only = s.get("ap") == "payout"
    projected = numeric and not payout_only
    if payout_only:
        yield "payout_only"
    if not numeric:
        yield "no_projection"
        yield _secondary(row, issued_at)
    prob = s.get("p_side")
    if prob is None:
        yield "no_estimate"
    elif not _number(prob) or not 0 <= prob <= 1:
        yield "invalid_estimate"
    held = s.get("hold") or s.get("chance_withheld")
    if held:
        yield "held"
    letter = bool(s.get("grade"))
    decision = letter or bool(s.get("side") in ("over", "under") and _number(prob) and s.get("model_version"))
    if not letter and not held and not reference:
        yield "no_grade"
        # An intentional Lean is not an absent grade calculation.
        if not decision:
            yield "no_decision"
    if s.get("ap") == "usual":
        yield "population_only"
    # Monitor a market's actual forecasts independently of its historical results.
    # A newly listed player, a held line and deliberate research gaps do not count as outages.
    eligible = (o.get("platform") in PRIMARY and not reference and not held
                and not (s.get("std") or s.get("letter_held") or row.get("view_only") or row.get("inventory_only"))
                and _obj(row.get("state")).get("kind", "ok") == "ok" and offered)
    if eligible:
        yield "eligible"
        if projected:
            yield "eligible_projected"
        if decision:
            yield "eligible_decisions"
        if letter:
            yield "eligible_letters"
        if evidence is not None and key:
            # Use the existing identity hash once. Sort keys live for this
            # measurement only. The saved values are four evidence bits.
            item = repr((key[1], signature[1], *signature[4:7])).encode("utf8", "surrogatepass")
            ident = int.from_bytes(hashlib.blake2b(item, digest_size=16).digest(), "big")
            flags = (status == "history_ready") | projected << 1 | decision << 2 | letter << 3
            # A temporary fifth bit identifies numbers that the old monitor
            # counted only because an app multiplier provided a fallback.
            evidence.append((ident << 5) | (numeric and payout_only) << 4 | flags)
    if eligible and status == "history_ready":
        yield "tracked"
        if payout_only:
            yield "tracked_payout"
            if numeric:
                yield "payout_projected"
        if projected:
            yield "projected"
        if _number(prob) and s.get("side") in ("over", "under"):
            yield "payout_estimated" if payout_only else "estimated"
        if s.get("forecast_at") and _ts(s["forecast_at"]):
            yield "forecast_dated"
        if o.get("platform") == "underdog" and any(
                side[0] is True and _number(side[1]) and side[1] > 0 for side in (over, under)):
            yield "payouts"
    selected = s.get("side")
    side_ok = (selected == "over" and over[0] is True) or (selected == "under" and under[0] is True)
    model = s.get("units_model", s.get("units"))
    explicit = not reference and not row.get("research_only") and not row.get("inventory_only")
    prior = _obj(row.get("history")).get("prior_only") is True
    unmatched = (not s.get("forecast_at") and
                 (s.get("read_rev") == "no-forecast" or (sport == "dota" and s.get("read_rev") == "history-only")))
    dated_zero = (sport == "dota" and s.get("forecast_at") and s.get("model_version") and
                  _number(model) and model == 0 and _number(s.get("units")) and s["units"] > 0)
    if unmatched:
        yield "unmatched_forecast"
    pair = (sport in ("nba", "nfl") and row.get("inventory_only") is True
            and str(_obj(row.get("market")).get("stat") or "").startswith("pp_combo_")
            and (not _number(model) or not model))
    inventory = (sport in ("nba", "nfl") and row.get("inventory_only") is True
                 and not row.get("price_ladder_only") and s.get("read_rev") == "line-only"
                 and not s.get("forecast_at") and (not _number(model) or model <= 0))
    if _number(s.get("units")) and s["units"] > 0 and (inventory or unmatched or prior or pair or dated_zero or status != "history_ready" or not projected):
        yield "units_without_evidence"
        # A projected research estimate can have no recent games of its own. Avoid
        # treating its display floor as a model allocation or a recommended pick.
        h = _obj(row.get("history"))
        # A form Lean can keep the withheld model's projection and date.
        # A completely empty log still cannot support its display stake.
        held_lean = (s.get("source_hold") == "chance_withheld" and s.get("ga") == "ga-1"
                     and s.get("ap") == "form" and s.get("grade") == "Lean"
                     and row.get("research_only") is True and row.get("slip_ok") is False
                     and _number(model) and model <= 0)
        empty = ((not projected or held_lean) and not h.get("recent") and not _number(h.get("avg"))
                 and all(k in h and (h[k] is None or _obj(h[k]).get("n") == 0) for k in ("l5", "l10", "l20")))
        if not reference and (inventory or unmatched or prior or pair or dated_zero or empty or row.get("slip_ok") is True or
                              (eligible and explicit and _number(model) and model > 0)):
            yield "unsupported_stakes"
    if explicit and _number(model) and model > 0 and (not projected or not side_ok or held or not _number(prob)):
        yield "unsafe_units"
    if row.get("slip_ok") is True and (inventory or unmatched or prior or pair or not projected or not offered or
                                      (selected and not side_ok and explicit)):
        yield "slip_without_evidence"
    if not _ts(o.get("seen_at")):
        yield "no_quote_time"


def _evidence(rows, market):
    """Order-independent membership and flags. Never persist a row key or a list of digests."""
    members, parts = 0, {}
    for value in sorted(rows):
        ident = value >> 5
        members ^= ident
        parts.setdefault(str(ident >> 125), []).append(value)
    # Eight fixed partitions let a partial rotation retain review of stable
    # sections. Only the full market fingerprint can prove an incident.
    result = {}
    for key, values in parts.items():
        check = 0
        if len(values) > 1:
            for value in values:
                check ^= (value >> 5) & 0xffffffff
        result[key] = f"{check:08x}" + "".join("0123456789abcdef"[v & 15] for v in values)
        if market.get("payout_only"):
            mask = "".join("2" if v & 16 else "0" for v in values).lstrip("0")
            if mask:
                market.setdefault("payout_flags", {})[key] = mask
    return members, result


SOLD = 1.5                      # above "no stake", below "no pick": it may keep a side and a letter, at 0U and on no slip


def _sold_against(row):
    """grade_every's own rule: one side is sold and our projection favours the other. SCOUT_WATCH_SOLD_AGAINST=0 or no grader = no exception."""
    check = getattr(sys.modules.get("grade_every"), "_sold_against", None)
    return bool(check and os.getenv("SCOUT_WATCH_SOLD_AGAINST", "1") != "0" and check(row))


def _shown_at_zero(row):
    """What such a line may look like to a member: the one side that is sold, 0U, no slip. Anything else is a pick nobody can take."""
    s, o = _obj(row.get("scout")), _obj(row.get("offer"))
    sold = [side for side in ("over", "under") if _obj(o.get(side)).get("offered") is True]
    return (sold == [s.get("side")] and all(_number(s.get(k)) and s[k] == 0 for k in ("units", "units_model"))
            and row.get("slip_ok") is False and not s.get("featured"))


def names_on():
    """SCOUT_COVERAGE_NAMES=0: the report says how many lines lost data, but not in which market, on which app and why."""
    return os.getenv("SCOUT_COVERAGE_NAMES", "1") != "0"


def _places(rows, reasons):
    """{part of _evidence's fingerprint: {place in it: reason}}, for the lines that lack something. No identity."""
    parts, out = Counter(), {}
    for value in sorted(rows):
        ident = value >> 5
        part = str(ident >> 125)
        if ident in reasons:
            out.setdefault(part, {})[parts[part]] = reasons[ident]
        parts[part] += 1
    return out


def _name(named, key, signal, mask, size, reasons):
    """Add the lines behind one mask of _moved or _provider_losses (one hex digit a line) to the named losses."""
    if named is not None and mask:
        for place, digit in enumerate(format(mask, f"0{size}x")):
            if digit != "0":
                named[key, signal, _obj(reasons).get(place) or "no reason on the line"] += 1


def _restriction(row):
    """Compare restrictions using the raw offer, even if a renderer dropped them."""
    s = _obj(row.get("scout"))
    fact = _obj(s.get("offer_fact"))
    if fact.get("actionable") is False:
        return SOLD if _sold_against(row) else 2
    if (fact.get("stake") or fact.get("chance_withheld") or s.get("pe") is False or s.get("pb")
            or s.get("no_stake") in ("model_zero", "push_basis", "no_edge", "price_old")):
        return 1
    if row.get("sport") == "cs2" and not s.get("ap"):
        # Independent of the renderer. A native Lean needs dated proof of
        # zero allocation. An ordinary letter may have a separate board size.
        own = s.get("units_model", s.get("units"))
        if (s.get("letter_held") or s.get("ga") == "ga-1" or
                (_obj(row.get("market")).get("stat") in ("kills", "hs") and s.get("grade") in (None, "Lean", "LEAN")
                 and s.get("side") in ("over", "under") and s.get("model_version") and s.get("forecast_at")
                 and _number(own) and own == 0)):
            return 1
    if s.get("source_hold") or s.get("chance_withheld") or s.get("reliability"):
        module = sys.modules.get("grade_every")
        check = getattr(module, "_requires_source_hold", None)
        if not check or check(row):
            return 1
    # -1 means the original grade was shown without a model allocation.
    # Only a separate, identified and bounded board decision can fund it.
    return -1 if s.get("no_stake") == "grade_only" else 0


def _invalid_exchange_stake(offer, row, issued_at):
    """Independent check at publication. Never age a retained board against the audit time."""
    base, sep, feed = str(offer.get("platform") or "").lower().partition(":")
    book = feed if sep and base in ("espn", "oddsapi", "oddspapi") else base
    if book not in ("polymarket", "kalshi", "novig") or not _number(issued_at) or issued_at <= 0:
        return False
    a, b = _obj(offer.get("over")), _obj(offer.get("under"))
    if bool(a.get("offered")) == bool(b.get("offered")):
        return False
    side = a if a.get("offered") else b
    ask = side.get("ask")
    if not (_number(ask) and 0 < ask < 1 or any(_number(side.get(k)) and side[k] > 1 for k in ("payout", "price"))):
        return True
    event = _obj(row.get("event"))
    seen = _ts(offer.get("seen_at"))
    return (not seen or not 0 <= issued_at - seen < 300
            or any(t is not None and (_ts(t) or 0) <= issued_at
                   for t in (event.get("start_utc"), event.get("lock_utc"), offer.get("expires_at"))))


def _offer_errors(sport, row, before, issued_at=None):
    s = _obj(row.get("scout"))
    offer = _obj(row.get("offer"))
    if (sport == "soccer" and offer.get("platform") == "prizepicks" and
            str(_obj(row.get("market")).get("line_type") or "").lower() == "goblin"):
        yield "soccer_goblin"
    rule = max(before, _restriction(row))
    if (rule == 2 or rule == SOLD and not _shown_at_zero(row)) and (s.get("grade") or row.get("slip_ok") is True):
        yield "unavailable_pick"
    if (_number(s.get("units")) and s["units"] > 0) or s.get("featured"):
        if rule > 0 or s.get("no_stake") or _invalid_exchange_stake(offer, row, issued_at):
            yield "stake_conflict"
        elif before == -1 or s.get("stake_basis") == "board":
            until = s.get("stake_until")
            event = _obj(row.get("event"))
            start = _ts(event.get("start_utc"))
            # This is a cached board audit. Compare with its publication,
            # not today's wall clock on a later read of the same bytes.
            floor = issued_at if _number(issued_at) and issued_at > 0 else 0
            if (s.get("stake_basis") != "board" or not _number(until) or not start
                    or not floor < until <= start or any(
                        value and until > (_ts(value) or 0)
                        for value in (event.get("lock_utc"), offer.get("expires_at")))):
                yield "stake_conflict"


def measure(sport, original, body, *, empty=None, index=None, warming=(), envelope=None, issued_at=None):
    """Count and reconcile exact keys, including a lost and replaced line at equal totals."""
    totals, records, groups, books = Counter(before=0, listed=0), {}, defaultdict(Counter), defaultdict(Counter)
    rules = {}
    same = original is body
    if index is not None:
        index = {_card_key(pair) for keys in (index, warming) for pair in keys}
    source_meta, result_meta = {}, {}
    if not same:
        for row in _records(original, source_meta):
            totals["before"] += 1
            if empty and empty(row):
                totals["unavailable"] += 1
                continue
            key = _key(row)
            if not key:
                totals["bad_source"] += 1
                continue
            if key in records:
                totals["duplicate_source"] += 1
            records[key] = _signature(row)
            rule = _restriction(row)
            if rule:
                rules[key] = rule
    seen, evidence = set(), defaultdict(list)
    names, whys, gaps = names_on(), defaultdict(dict), defaultdict(Counter)
    # NBA/NFL extra listings are appended after publication_watch reads the
    # primary snapshot. They never enter the eligible forecast population.
    listed = sport in ("nba", "nfl")
    provider = defaultdict(list) if listed or sport in ("soccer", "tennis", "nhl", "cfb") else None
    for row in _records(body, result_meta):
        key = _key(row)
        signature = _signature(row)
        if key:
            if key in seen:
                totals["duplicate"] += 1
            seen.add(key)
            if not same:
                sig = records.pop(key, None)
                if sig is None:
                    totals["unexpected"] += 1
                elif sig != signature:
                    totals["mismatched"] += 1
            if index is not None and key[0] in PRIMARY and key not in index:
                totals["not_indexed"] += 1
        app = _tag(key[0]) if key else "other"
        if len(books) >= _MAX_SOURCES and app not in books:
            app = "other"
            totals["overflow"] += 1
        name = "|".join((app, _tag(signature[2]), _tag(signature[3])))
        if name not in groups and len(groups) >= MAX_GROUPS:
            name = "other"
            totals["overflow"] += 1
        group, book = groups[name], books[app]
        group["listed"] += 1
        start = _ts(signature[5])
        if start:
            group["last_start"] = max(group["last_start"], start)
        book["listed"] += 1
        flags = evidence[name] if name != "other" else None
        forms = (provider[name] if provider is not None and name != "other"
                 and (not listed or (row.get("inventory_only") is True and not row.get("price_ladder_only"))) else None)
        for k in _offer_errors(sport, row, rules.get(key, 0), issued_at):
            group[k] += 1
            book[k] += 1
        rows = [(kind, x, len(x)) for kind, x in (("why", flags), ("form_why", forms)) if x is not None] if names else ()
        for k in _findings(sport, row, key, signature, start, flags, forms, issued_at):
            group[k] += 1
            book[k] += 1
        reason = publication_watch.why(row) if names else ""
        if reason:
            gaps[name][reason] += 1
            for kind, x, size in rows:
                if len(x) > size:                       # this row was added to that list: the reason goes with its place there
                    whys[name, kind][x[-1] >> 5] = reason
    for name, values in evidence.items():
        if values:
            groups[name]["membership"], groups[name]["flags"] = _evidence(values, groups[name])
    for name, values in (provider or {}).items():
        if values:
            members, flags = _evidence(values, {})
            groups[name]["provider_forms"] = {"n": len(values), "members": members, "flags": flags}
    for (name, kind), reasons in whys.items():
        groups[name][kind] = _places(evidence[name] if kind == "why" else provider[name], reasons)
    for name, reasons in gaps.items():
        groups[name]["gaps"] = dict(reasons.most_common(MAX_REASONS))
    for book in books.values():
        totals.update(book)
    if same:
        totals["before"] = totals["listed"]
        source_meta = result_meta
    if envelope is not None:
        envelope.update(result_meta)
    if source_meta.get("feeds") != result_meta.get("feeds") or any(
            meta.get("sport", sport) != sport for meta in (source_meta, result_meta)):
        totals["wrong_feed"] += 1
    for name, apps in source_meta["price_counts"].items():
        for app, count in apps.items():
            lost = count - result_meta["price_counts"].get(name, {}).get(app, 0)
            if lost > 0:
                totals["missing_prices"] += lost
    expected = totals["tracked"] - totals["tracked_payout"]
    if expected and not (totals["estimated"] and totals["projected"]):
        totals["missing_forecasts"] = expected
    inventory = _obj(source_meta.get("coverage"))
    supplied = inventory.get("current_offers")
    if supplied is not None:
        if type(supplied) is not int or supplied < 0:
            totals["wrong_feed"] += 1
        else:
            totals["declared"] = supplied
            if supplied > totals["before"]:
                totals["before_missing"] = supplied - totals["before"]
    if _number(inventory.get("pending_history")):
        totals["pending_history"] = inventory["pending_history"]
    totals["missing"] = len(records)
    for (app, _), sig in records.items():
        tag = _tag(app)
        if len(books) < _MAX_SOURCES or tag in books:
            books[tag]["missing"] += 1
        name = "|".join((tag, _tag(sig[2]), _tag(sig[3])))
        if name in groups or len(groups) < MAX_GROUPS:
            groups[name]["missing"] += 1
        else:
            totals["overflow"] += 1
    return {"counts": dict(totals), "books": {k: dict(v) for k, v in books.items()}, "prices": result_meta["price_counts"],
            "history_at": _ts(inventory.get("history_at")),
            "markets": {k: dict(v) for k, v in groups.items()}}


def _snap(sport):
    module = sys.modules.get(_MODULE.get(sport, "workspace_newsports"))
    snap = _obj(getattr(module, "_SNAP", None))
    return dict(snap if sport in ("cs2", "lol", "dota") else _obj(snap.get(sport)))


def _ts(t):
    if _number(t):
        return t
    try:
        dt = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def _fresh(feeds, now):
    book_times = {}
    for k in PRIMARY:
        f = _obj(feeds.get(k))
        at = _ts(f.get("at"))
        if not f or f.get("state") not in ("ok", "empty") or not at or not -90 <= now - at <= SHIFT_S:
            book_times[k] = None
        else:
            book_times[k] = at
    return book_times


def _same_document(x, y):
    """Recompression can replace an immutable snapshot with identical bytes."""
    return x is y or (type(x) is bytes and type(y) is bytes and x == y)


def _origin(sport, raw, snap, now, listing=None):
    """Only compare the exact offer bytes, including feed timestamps."""
    cached = getattr(sys.modules.get("self_audit"), "_CACHE", {}).get(("board", sport))
    if cached and cached[2] is raw:
        raw = cached[0]
    index = snap.get("index")
    if _same_document(snap.get("body"), raw):
        cards = snap.get("research_cards") if sport == "cs2" else snap.get("pending_cards")
        if sport in ("soccer", "tennis", "cs2") and index is not None and cards:
            # Same fallback as workspace_expansion's member card lookup.
            return True, ChainMap(index, cards), (id(index), id(cards))
        return True, index, id(index)
    view = listing or getattr(sys.modules.get("workspace_listings"), "LIVE", {}).get(sport)
    if (sport in ("nba", "nfl") and view and _same_document(view.get("body"), raw) and
            view.get("gen") == snap.get("gen") and view.get("at", math.inf) <= now < view.get("stop", 0)):
        # A PrizePicks alternate-only market is opened by workspace_ladders,
        # not the ordinary listing table. Require the exact group from the
        # published generation. A missing group must still trip not_indexed.
        extra = {}
        if view.get("ladder_cards"):
            import workspace_ladders
            extra = workspace_ladders.board_keys(view, now)
        return (True, ChainMap(view.get("cards") or {}, extra, index or {}),
                (id(index), id(view), id(view.get("cards")), id(view.get("ladders")), len(extra)))
    return False, None, None


def bind(sport, snap, listing, base, now, grader):
    """Retain only card keys with the answer actually published. No payloads.

    The source and the finished board refresh independently. In particular the
    NFL inventory and its card map can both turn over before the next audit.
    Never issue proof for a failed, superseded, or unrecognized grade.
    """
    try:
        if os.getenv("SCOUT_MEMBER_COVERAGE") == "0" or sport not in SPORTS:
            return None
        built = grader._OUT.get((sport, None))
        if (not built or built.get("body") is not base or built.get("failures")
                or not built.get("src") or built.get("id") is None):
            return None
        aligned, index, _ = _origin(sport, built["src"], snap, now, listing)
        if not aligned or index is None or len(index) > MAX_ROWS:
            return None
        return (built["id"], id(built), tuple(index), tuple(snap.get("warming") or ()),
                snap.get("primary_parity"))
    except Exception:
        # Never put diagnostics on the critical path of serving a member.
        # A missing proof leaves this board subject to the normal blind timer.
        return None


@contextmanager
def preparing(sport, snap, listing, base, grader):
    """Lend the builder's exact input while it attaches prices to a completed grade.

    The builder already holds these references. No board copies, index walks
    or grading on the request path, and no surviving record after this step.
    """
    token = None
    if (sport in SPORTS and sport not in ("cs2", "lol", "dota")
            and os.getenv("SCOUT_MEMBER_COVERAGE") != "0"):
        built = _obj(_obj(getattr(grader, "_OUT", None)).get((sport, None)))
        if built and built.get("body") is base and built.get("id") is not None and not built.get("failures"):
            token = (built["id"], id(built), id(built.get("src")), id(base), snap, listing)
            _PREPARING[sport] = token
    try:
        yield
    finally:
        if token is not None and _PREPARING.get(sport) is token:
            _PREPARING.pop(sport, None)


def _preparing(sport, built, now, grader):
    """An unfinished attachment is not evidence of a published price or a served board."""
    grant = _PREPARING.get(sport)
    if not grant or grant[:4] != (built.get("id"), id(built), id(built.get("src")), id(built.get("body"))):
        return None
    snap, listing = grant[4:]
    at, made = _ts(_obj(snap).get("at")), _ts(built.get("at"))
    major = sport in ("nba", "nfl")
    owner = sys.modules.get("workspace_ready" if major else "league_ready")
    if not owner or not at or not made or not 0 <= now - made < 15:
        return None
    age = owner.BOARD_S if major else owner._limits(sport)[0]
    if not 0 <= now - at < age:
        return None
    if sport not in _MODULE:
        # A newer league has its own document clock and first price expiry.
        # Never confirm an empty slate, omitted source or expired input from
        # an unfinished publication. The normal ready path still checks it.
        module = sys.modules.get("workspace_newsports")
        created, end = _ts(snap.get("built_at")), snap.get("good_until")
        if (not created or not 0 <= now - created < getattr(module, "SNAPSHOT_MAX_AGE_S", 0)
                or not _number(end) or not now < end or not snap.get("index")
                or _obj(snap.get("primary_parity")).get("state") != "read"):
            return None
    if listing and (listing.get("gen") != snap.get("gen") or
                    not listing.get("at", math.inf) <= now < listing.get("stop", 0)):
        return None
    for field in ("price_due", "exchange_due"):
        if snap.get(field) is not None and not now < snap[field]:
            return None
    proof = bind(sport, snap, listing, built["body"], now, grader)
    if proof and proof[:2] == grant[:2] and _PREPARING.get(sport) is grant:
        return proof
    return None


def _served(sport, built, now):
    """Use saved keys only while the *same* grade is a current ready answer."""
    major = sport in ("nba", "nfl")
    owner = sys.modules.get("workspace_ready" if major else "league_ready")
    entry = _obj(getattr(owner, "_READY", {}).get(sport))
    proof = entry.get("coverage")
    if not proof:
        return None, "no_ready_index" if entry else "no_ready_board"
    if proof[:2] != (built.get("id"), id(built)):
        return None, "grade_changed"
    age = owner.BOARD_S if major else owner._limits(sport)[0]
    if entry["at"] > now:
        return None, "ready_in_future"
    if not now < min(entry["until"], entry.get("hard", math.inf), entry["snap_at"] + age):
        return None, "ready_expired"
    return proof, None


def _quotes(data, offset, end, *, compare=True):
    """Just the board attachment. Rows are emitted in order by supplemental_quotes._tail and grade_every._tail."""
    if not 0 <= end - offset <= 24 * 1024 * 1024:
        raise ValueError("oversized price attachment")
    lists, n = set(), 0
    while offset < end:
        match = _PRICE_LIST.match(data, offset)
        if not match or match[1] in lists:
            raise ValueError("malformed price attachment")
        field = match[1].decode("ascii")
        lists.add(match[1])
        items = _items(data, match.end())
        while True:
            try:
                row = next(items)
            except StopIteration as stop:
                offset = stop.value
                break
            n += 1
            if n > 7000:
                raise ValueError("too many prices")
            o = _obj(row.get("offer"))
            kind = o.get("price_kind")
            key, price_field = _key(row), _PRICE_FIELD.get(kind)
            valid = False
            if key and price_field:
                for side in (_obj(o.get("over")), _obj(o.get("under"))):
                    if side.get("offered") is not True:
                        continue
                    p = side.get(price_field)
                    valid = (_number(p) and 0 < p <= 1_000_000 and (kind != "decimal" or p > 1)
                             and (kind not in ("ask", "chance") or p < 1))
                    if not valid:
                        break
            signature = (key, kind, _signature(row)) if compare else None
            yield field, _tag(o.get("platform")), valid, signature
    if offset != end:
        raise ValueError("incomplete price attachment")


def _with_prices(sport, data, base, now, grader):
    """Compare the exact shown subset (slot 8), never the much larger card inventory (slot 7).
    Only the background observer streams these suffixes. Neither board copy is retained.
    """
    if os.getenv("SCOUT_PRICE_COMPARISON") == "0" or os.getenv("SCOUT_RESEARCH_1220") == "0":
        return dict(data, price_checked=True)
    cache = getattr(sys.modules.get("supplemental_quotes"), "CACHE", {}).get(sport)
    if not cache or len(cache) < 9:
        return data
    expected, attached = cache[8], cache[5]
    hit = _obj(grader._OUT.get((sport, "+"))) if grader else {}
    if cache[0] is not base or not cache[3] <= now < cache[6]:
        return dict(data, price_pending=True) if expected else data
    if not expected:
        return dict(data, price_checked=True)   # card-only is intentional
    if hit.get("src") is attached:
        if hit.get("failures"):
            return dict(data, price_pending=True)
        attached = hit.get("body")
    token = (id(base), id(expected), id(attached), cache[3], cache[6])
    # A new attachment can replace this one while we read. Do not pin the
    # larger card inventory or the pre-grade version of the attachment.
    del cache, hit
    old = _PRICE_CACHE.get(sport)
    if old and old[0] == token:
        _, totals, prices = old
    else:
        totals, prices = Counter(), defaultdict(Counter)
        try:
            _headroom(len(expected) + len(attached) + len(base))
            if not (isinstance(attached, bytes) and attached.endswith(b"}") and
                    attached.startswith(memoryview(base)[:-1])):
                raise ValueError("different price publication")
            # An unchanged suffix still needs validation, but only one decode. A regraded
            # suffix must reconcile every offer and side even when byte lengths match.
            start = len(base) - 1
            same = len(attached) == len(base) + len(expected) and attached.startswith(expected, start)
            src = () if same else _quotes(expected, 0, len(expected))
            shown = _quotes(attached, start, len(attached)-1, compare=not same)
            for wanted, actual in zip_longest(src, shown):
                if actual is None:
                    totals["missing_prices"] += 1
                    continue
                field, app, valid, _ = actual
                books = prices[field]
                books[app if app in books or len(books) < _MAX_SOURCES else "other"] += 1
                if not valid:
                    totals["invalid_prices"] += 1
                elif not same and actual != wanted:
                    totals["changed_prices"] += 1
        except (ValueError, TypeError, OverflowError):
            totals["invalid_prices"] += 1
        prices = {k: dict(v) for k, v in prices.items()}
        _PRICE_CACHE[sport] = (token, totals, prices)
    counts = Counter(data["counts"])
    counts.update(totals)
    return dict(data, counts=dict(counts), prices=prices, price_checked=True)


def _observe(sport, now, grader):
    # The collection clock predates parsing the preceding sports. Check both
    # ends of each lease at this read, within the watch's clock-skew limit.
    read_at = time.time()
    if now < read_at <= now + 90:
        now = read_at
    snap = _snap(sport)
    on = bool(grader and grader.enabled())
    built = _obj(grader._OUT.get((sport, None))) if on else {}
    raw = built.get("src") if on else snap.get("body")
    final = built.get("body") if on else raw
    if not raw or not final or built.get("failures"):
        return {"state": "waiting", "cause": "grade_failed" if built.get("failures") else "no_grade"}
    aligned, index, marker = _origin(sport, raw, snap, now)
    warming = snap.get("warming") or ()
    proof, reason = _served(sport, built, now) if on and not aligned else (None, None)
    source = "served" if proof else "current"
    if on and not aligned and not proof:
        proof = _preparing(sport, built, now, grader)
        source = "preparing"
    if proof:
        aligned, index, warming, marker = True, proof[2], proof[3], (source, id(proof))
    if not aligned or index is None:
        # No result of parsing these bytes could count as a verified read.
        return {"state": "waiting", "index_checked": False, "evidence": "unmatched",
                "cause": reason or "missing_index"}
    # A loan of card identities need not keep a superseded board's records,
    # price tables or research history alive during a scan.
    snap = {k: snap.get(k) for k in ("at", "gen", "primary_parity")}
    token = (on, built.get("id"), built.get("at"), snap.get("gen"), snap.get("at") if not on else None,
             id(final), id(raw), marker)
    temporary = proof and source == "preparing"
    cached = None if temporary else _CACHED.get(sport)
    if not cached or cached[0] != token:
        _headroom(len(raw) + (0 if raw is final else len(final)))
        index, warming = tuple(index), tuple(warming)
        meta = {}
        data = measure(sport, raw, final, empty=grader.empty if on else None, index=index,
                       warming=warming, envelope=meta, issued_at=_ts(built.get("at") if on else snap.get("at")))
        feeds = {k: {"at": _ts(f.get("at")), "state": _tag(f.get("state"))}
                 for k in PRIMARY if (f := _obj(_obj(meta.get("feeds")).get(k)))}
        if temporary:
            inventory = _obj(meta.get("coverage"))
            if inventory.get("quote_only") or inventory.get("refreshing_sources"):
                return {"state": "waiting", "index_checked": False, "evidence": "unmatched",
                        "cause": "refreshing"}
        else:
            _CACHED[sport] = (token, data, feeds)
    else:
        _, data, feeds = cached
    del index, warming
    # A new scrape is not proof of a regrade. Use only the clocks in the actual
    # member answer, never the latest clocks in an unrelated snapshot.
    at = built.get("at") if on else snap.get("at")
    if aligned and on and _number(built.get("seen")):
        at = max(at or 0, built["seen"])
    if aligned:
        data = (dict(data, price_pending=True) if source == "preparing" else
                _with_prices(sport, data, final, now, grader if on else None))
        report = (proof[4] if len(proof) > 4 else None) if proof else snap.get("primary_parity")
        if report is not None:
            # Never mutate the cached measurement. Keep the exact receipt with
            # its own generation, including when a newer snapshot has arrived.
            counts = Counter(data["counts"])
            evidence = _obj(report.get("counts"))
            for key in (*primary_offer_parity.LOSSES, "source_invalid"):
                if evidence.get(key):
                    counts[key] += evidence[key]
            if evidence.get("held") and counts["before_missing"]:
                counts["before_missing"] = max(0, counts["before_missing"] - evidence["held"])
            data = dict(data, counts=dict(counts), primary_parity=report)
    return {**data, "source_times": _fresh(feeds, now),
            "states": {k: _tag(_obj(feeds.get(k)).get("state")) for k in PRIMARY},
            "state": "read" if aligned else "waiting", "at": at,
            "index_checked": True, "build": built.get("id", snap.get("gen")),
            "evidence": source if aligned else "unmatched"}


def reader_ready():
    """Read-only. The startup check cannot initialize a board or one of its readers."""
    return callable(getattr(sys.modules.get("grade_every"), "enabled", None))


def _in_transition(sport, now, grader):
    """An ordering hint only. The observer rechecks every byte and clock."""
    if not grader or sport in _PREPARING:
        return False
    built = _obj(_obj(getattr(grader, "_OUT", None)).get((sport, None)))
    raw = built.get("src")
    if not raw or built.get("failures"):
        return False
    cached = getattr(sys.modules.get("self_audit"), "_CACHE", {}).get(("board", sport))
    if cached and cached[2] is raw:
        raw = cached[0]
    snap = _snap(sport)
    if raw is snap.get("body"):
        return False
    if sport in ("nba", "nfl"):
        listing = getattr(sys.modules.get("workspace_listings"), "LIVE", {}).get(sport)
        # LIVE retains the old list while the next one is built. Match _origin's generation and clock.
        if (raw is _obj(listing).get("body") and listing.get("gen") == snap.get("gen")
                and listing.get("at", math.inf) <= now < listing.get("stop", 0)):
            return False
    _, reason = _served(sport, built, now)
    return reason in ("grade_changed", "ready_expired", "no_ready_index", "no_ready_board")


def _scan_order(now, grader):
    # A refresh can finish while we check the other leagues. Delay unmatched
    # grades once instead of decoding them twice. Keep only the sport names.
    later = []
    for sport in SPORTS:
        try:
            if _in_transition(sport, now, grader):
                later.append(sport)
                continue
        except Exception:
            pass  # The ordinary read below reports its own errors per league.
        yield sport
    yield from later


def collect(now):
    global _LAST
    grader = sys.modules.get("grade_every")
    report = {}
    for sport in _scan_order(now, grader):
        try:
            try:
                report[sport] = _observe(sport, now, grader)
            except _Pressure:
                report[sport] = {"state": "waiting", "cause": "memory_pressure", "index_checked": False}
            signal = publication_watch.summary(_snap(sport))
            if signal:
                report[sport]["publication"] = signal
        except Exception as e:
            report[sport] = {"state": "unread", "cause": type(e).__name__}
    _LAST = {"at": now, "sports": report}
    return report


def status():
    """For the owner's record. The reasons line by line stay here: note_losses() has counted them by market."""
    return {**_LAST, "sports": {sport: {**d, "markets": {k: {x: v for x, v in m.items() if x not in ("why", "form_why")} for k, m in d["markets"].items()}}
                                if d.get("markets") else d for sport, d in _LAST["sports"].items()}} if _LAST.get("sports") else _LAST


HARD = (*primary_offer_parity.LOSSES, "before_missing", "missing", "unexpected", "mismatched", "bad_source",
        "duplicate_source", "duplicate",
        "missing_forecasts", "missing_prices", "changed_prices", "invalid_prices",
        "wrong_feed", "not_indexed", "malformed", "history_invalid", "invalid_estimate",
        "unsafe_units", "unsupported_stakes", "slip_without_evidence",
        "soccer_goblin", "unavailable_pick", "stake_conflict")


def _required(sport):
    if sport == "mlb" or (sport == "dota" and os.environ.get("SCOUT_DOTA_UD", "1") == "0"):
        return ("prizepicks",)
    return PRIMARY


def _regressed(evidence, recent):
    return any(t < evidence.get(k, 0) for k, t in recent.items())


def _advanced(evidence, recent):
    return all(t > evidence.get(k, 0) for k, t in recent.items())


def _breaks(item, mem, now):
    """Separate a provider withdrawal from a pipeline loss at equal feed revisions.

    Keep one bounded observation of future primary markets per sport, never IDs.
    An unverified disappearance needs investigation. It is not proof that a
    provider still offers a line, and cannot cause a line to reappear.
    """
    prior = _obj(mem.get("markets"))
    current = {key: (v.get("last_start"), v.get("history_ready", 0), v.get("listed", 0))
               for key, v in _obj(item.get("markets")).items() if isinstance(key, str) and
               key.split("|")[0] in PRIMARY and _number(_obj(v).get("last_start")) and v["last_start"] > now}
    missing, degraded, continuing = [], [], set()
    for key, values in prior.items():
        if not isinstance(values, (tuple, list)) or len(values) != 3 or not all(_number(n) for n in values):
            continue
        start, ready, listed = values
        if start <= now + 120:
            continue
        if key not in current:
            missing.append(key)
        elif start == current[key][0]:
            continuing.add(key)
            if ready and not current[key][1] and current[key][2] >= listed:
                degraded.append(key)
    # Do not transfer an old incident to a different set of upcoming games.
    if mem.get("lost_history"):
        mem["lost_history"] = [k for k in mem["lost_history"] if k in continuing]
    # Remember a vanished future market while the rest of that slate remains.
    # It may be a legitimate withdrawal, so this is always review-only.
    withdrawn = {k: t for k, t in _obj(mem.get("withdrawn")).items()
                 if _number(t) and t > now + 120 and k not in current}
    withdrawn.update((k, prior[k][0]) for k in missing)
    withdrawn = dict(list(withdrawn.items())[-MAX_GROUPS:]) if current else {}
    mem["withdrawn"] = withdrawn
    mem["markets"] = current
    return list(withdrawn), degraded


def _forecast_breaks(item, mem, now, named=None):
    """A historical sample can survive the loss of a forecast or payout. Keep no row identities."""
    prior, current, lost = _obj(mem.get("forecasts")), {}, Counter()
    for key, metrics in _obj(item.get("markets")).items():
        if not metrics.get("tracked") or metrics.get("last_start", 0) <= now + 120:
            continue
        previous = _obj(prior.get(key))
        checked = {"tracked": metrics["tracked"], "start": metrics["last_start"]}
        same_slate = previous.get("start") == checked["start"] and previous.get("tracked", 0) <= checked["tracked"]
        for signal in ("projected", "estimated", "forecast_dated", "payouts"):
            if metrics.get(signal):
                checked[signal] = True
            elif same_slate and previous.get(signal):
                # The previous boolean signal could have come entirely from
                # these still present display estimates. Migrate it once.
                if (not mem.get("projection_basis") and signal in ("projected", "estimated")
                        and metrics.get("payout_" + signal)):
                    continue
                checked[signal] = True
                lost[signal] += 1
                if named is not None:
                    named[key, signal, "the whole market"] += metrics["tracked"]
        current[key] = checked
    mem["forecasts"] = current
    return lost


_SIGNALS = (("history", "tracked"), ("projections", "eligible_projected"),
            ("decisions", "eligible_decisions"), ("letters", "eligible_letters"))


def _moved(before, group, market, same, payout_flags, named=None, market_key=""):
    """A gain on one future offer cannot cover a loss on another one."""
    high, watch = Counter(), Counter()
    prior = _obj(before.get("flags"))
    possible = _obj(before.get("review_flags"))
    current = group["flags"] = {}
    reclassified = 0
    for key, block in _obj(market.get("flags")).items():
        current[key] = block
        old = prior.get(key)
        size = len(block) - 8
        if (not isinstance(old, str) or len(old) != len(block) or old[:8] != block[:8]
                or size < (1 if same else 2) or size > MAX_ROWS):
            continue
        # Each hex digit represents one offer in stable sorted order. Four
        # independent bit counts avoid another walk over the member rows.
        now = int(block[8:], 16)
        past = int(old[8:], 16)
        carry = int(possible.get(key, "0"), 16)
        if key in payout_flags:
            # Only the projection bit for a matching numeric fallback changed
            # meaning. Preserve history, decisions and evidence on other rows.
            proxy = int(payout_flags[key], 16)
            reclassified += (past & proxy).bit_count()
            past &= ~proxy
            carry &= ~proxy
        confirmed = (past & ~now) if same else 0
        review = ((carry | past) & ~now) & ~confirmed
        if not (confirmed or review):
            continue
        if confirmed:
            current[key] = block[:8] + format(now | confirmed, f"0{size}x")
        if review:
            group.setdefault("review_flags", {})[key] = format(review, "x")
        one = int("1" * size, 16)
        for bit, (name, _) in enumerate(_SIGNALS):
            high[name] += (confirmed & (one << bit)).bit_count()
            _name(named, market_key, name, confirmed & (one << bit), size, _obj(market.get("why")).get(key))
            watch[name] += (review & (one << bit)).bit_count()
    return high, watch, reclassified


def _sample_losses(item, mem, now, named=None):
    """Count partial losses against a bounded high-water mark for each future market.

    Same names and offers in a different order are the same population. After
    a rotation, credit every departing offer before reporting a possible drop.
    A changed population can prompt review but cannot establish a regression.
    """
    previous, current = _obj(mem.get("samples")), {}
    lost, review, severe = Counter(), Counter(), False
    for key, market in _obj(item.get("markets")).items():
        n, start = market.get("eligible", 0), market.get("last_start", 0)
        if not n or start <= now + 120 or "membership" not in market:
            continue
        before = _obj(previous.get(key))
        if before.get("until", 0) <= now + 120:
            before = {}
        group = current[key] = dict(n=n, until=start, members=market["membership"])
        same = before.get("n") == n and before.get("members") == group["members"]
        departed = max(0, before.get("n", 0) - n)
        legacy = _obj(market.get("payout_flags")) if not mem.get("projection_basis") else {}
        moved, possible, adjusted = _moved(before, group, market, same, legacy, named, key)
        if legacy and (not same or not before.get("flags")):
            # A rotated population can support only an aggregate review.
            adjusted = sum(int(value, 16).bit_count() for value in legacy.values())
        for name, field in _SIGNALS:
            have = market.get(field, 0)
            discount = adjusted if name == "projections" else 0
            high = max(0, before.get(name, 0) - discount)
            group[name] = max(high, have) if same else have
            drop = max(group[name] - have, moved[name])
            if drop:
                lost[name] += drop
                if named is not None and drop > moved[name]:
                    named[key, name, "counted, line not known"] += drop - moved[name]
                # The watch separately requires confirmation five minutes later.
                # A letter can legitimately become a model Lean. It still has
                # a decision, so the letter change alone stays review-only.
                severe |= name != "letters" and drop >= 5 and 4 * drop >= high
            target = before.get("prior_" + name, before.get(name, 0)) - departed - discount
            # Replacement offers may carry a valid Lean where a departed
            # one had a letter. Only compare decisions on matched offers.
            if not same and name in ("decisions", "letters"):
                target = 0
            if target > group[name]:
                group["prior_" + name] = target
            change = max(target - group[name], possible[name])
            if change:
                review[name] += change
    mem["samples"] = current
    return lost, review, severe


def _provider_losses(item, mem, now, named=None):
    """Keep view-only losses visible even if the linked sample itself shrinks."""
    previous, current = _obj(mem.get("provider_forms")), {}
    lost, review, severe = 0, 0, False
    for key, market in _obj(item.get("markets")).items():
        forms = _obj(market.get("provider_forms"))
        end = market.get("last_start", 0)
        if not forms or end <= now + 120:
            continue
        prior = _obj(previous.get(key))
        if prior.get("until", 0) <= now + 120:
            prior = {}
        saved = {}
        current[key] = dict(forms, until=end, flags=saved)
        same = prior.get("n") == forms["n"] and prior.get("members") == forms["members"]
        ready, missing = 0, 0
        for part, block in forms["flags"].items():
            saved[part] = block
            old = _obj(prior.get("flags")).get(part)
            size = len(block) - 8
            if (not isinstance(old, str) or len(old) != len(block) or old[:8] != block[:8]
                    or size < (1 if same else 2) or size > MAX_ROWS):
                continue
            # Bits record prior history, an unlinked row and a possible
            # regression. A rotation permits review on stable sections only.
            one = int("1" * size, 16)
            past, present = int(old[8:], 16), int(block[8:], 16)
            gap = (present >> 1) & one
            ready += (past & one).bit_count()
            confirmed = past & gap if same else 0
            possible = (past | (past >> 2)) & gap & ~confirmed
            missing += confirmed.bit_count()
            _name(named, key, "linked history", confirmed, size, _obj(market.get("form_why")).get(part))
            review += possible.bit_count()
            if confirmed or possible:
                bits = present | confirmed | possible << 2
                saved[part] = block[:8] + format(bits, f"0{size}x")
        lost += missing
        severe |= missing >= 5 and 4 * missing >= ready
    if previous or current:
        mem["provider_forms"] = current
    return lost, review, severe


def _remember(mem, now, source, first, last, built, rows):
    """The day's record of named losses. One event is one entry for as long as it goes on: every line group it ever had, at its largest."""
    log = [e for e in mem.get("lost_lines") or () if isinstance(e, dict) and _number(e.get("last")) and 0 <= now - e["last"] < LOST_S]
    if rows:
        same = next((e for e in log if e.get("source") == source and
                     (e.get("first") == first if first else last - e["last"] <= SHIFT_S)), None)
        if same is None:
            same = {"source": source, "first": first or last, "board_at": built, "rows": []}
            log.append(same)
        largest = {tuple(r[:-1]): r[-1] for r in same["rows"]}
        for r in rows:
            largest[tuple(r[:-1])] = max(r[-1], largest.get(tuple(r[:-1]), 0))
        same.update(last=last, lines=max(sum(r[-1] for r in rows), same.get("lines", 0)), rows=[[*k, n] for k, n in sorted(largest.items(), key=lambda x: (-x[1], x[0]))][:LOST_ROWS])
    if log:
        mem["lost_lines"] = sorted(log, key=lambda e: e["last"])[-LOST_KEEP:]
    else:
        mem.pop("lost_lines", None)


def _named(item, named, degraded):
    """[app, market, period, what was lost, why, lines], the largest first."""
    markets = _obj(item.get("markets"))
    for key, market in markets.items():
        for k in HARD:
            if market.get(k):
                named[key, k, "checked line by line"] += market[k]
    for key in degraded:                                # every line of the market: only where the losses above did not name them
        if not any(k == key and "history" in what for k, what, _ in named):
            for reason, n in _obj(_obj(markets.get(key)).get("gaps")).items():
                named[key, "history", reason] += n
    order = sorted(named.items(), key=lambda x: (-x[1], x[0]))
    return [[*(key.split("|") + ["", ""])[:3], what.replace("_", " "), reason, n] for (key, what, reason), n in order]


def note_losses(item, mem, now):
    """The gaps publication_watch saw on its own, often shorter than one look, beside the ones assess() found."""
    if not names_on():
        mem.pop("lost_lines", None)
        return
    signal = _obj(_obj(item).get("publication"))
    for first, last, built, rows in signal.get("lost_lines") or ():
        _remember(mem, now, "publication", first, last, built, rows)


def assess(sport, data, mem, now, up):
    """One issue per sport. Never clear a real loss on an unread or obsolete snapshot."""
    item = _obj(data)
    recent = _obj(item.get("source_times"))
    required = _required(sport)
    at = _ts(item.get("at"))
    current = (at and -90 <= now - at <= SHIFT_S and
               all(_number(recent.get(k)) and -90 <= now - recent[k] <= SHIFT_S for k in required))
    clocks = {k: recent.get(k) for k in required}
    n = Counter(_obj(item.get("counts")))
    parity = _obj(item.get("primary_parity"))
    if "primary_parity" in item and parity.get("state") != "read":
        current = False
    if current and _MODULE.get(sport, "workspace_newsports") in ("workspace_newsports", "workspace_expansion"):
        # A price disappears from the published board at five minutes. A
        # twenty-minute-old source timestamp cannot prove this book is empty.
        books = _obj(parity.get("books"))
        for k in required:
            book = _obj(books.get(k))
            if (k == "prizepicks" and sport not in _MODULE and _obj(item.get("states")).get(k) == "empty"
                    and book.get("verified_empty_at") == int(recent[k]) and not book.get("received")
                    and not book.get("ladder_groups") and now - recent[k] <= 1200):
                continue  # The worker verified a scheduled empty response, never an expired quote.
            if (not n["listed"] or (k in books and not book.get("kept") and not book.get("ladder_groups"))):
                if round(now - recent[k], 6) >= 300:
                    current = False
    since = mem.setdefault("blind", now)
    if (item.get("state") != "read" or not current or item.get("index_checked") is not True or
            type(n.get("listed")) is not int or n["listed"] < 0 or
            _regressed(_obj(mem.get("observed")), clocks)):
        # The saved first failed check includes time before a restart. A fresh
        # process still gets the full grace period when no record exists.
        if now - since >= SHIFT_S:
            return "wrong", "Board or source verification overdue", True
        return "unknown", "Awaiting current board and feed evidence", True
    mem.pop("blind", None)
    mem["observed"] = clocks
    empty = not n["listed"]
    linked_lost = linked_review = 0
    named = Counter() if names_on() else None
    if empty:
        # A failed or unconfirmed empty publication is not a new population.
        # Preserve all comparison evidence until the empty check below succeeds.
        removed, degraded, missing, lost, review, severe = (), (), {}, {}, {}, False
    else:
        removed, degraded = _breaks(item, mem, now)
        missing = _forecast_breaks(item, mem, now, named)
        lost, review, severe = _sample_losses(item, mem, now, named)
        if sport in ("soccer", "tennis", "nba", "nfl", "nhl", "cfb"):
            linked_lost, linked_review, link_alarm = _provider_losses(item, mem, now, named)
            # A single expired athlete link can affect one or two future
            # offers in each of many different periods and stat markets.
            severe |= link_alarm or (sport in ("nba", "nfl") and linked_lost >= 5)
        # Both tables now contain only the new definition. Unverified reads
        # and unconfirmed empty boards never finish this migration.
        mem["projection_basis"] = "athlete"
        if named is not None:
            try:
                old = [k for k in mem.get("lost_history") or () if k in mem["markets"] and not mem["markets"][k][1]]
                _remember(mem, now, "board", None, now, at, _named(item, named, sorted({*degraded, *old})))
            except Exception:                           # the names only explain a loss, they never decide whether there is one
                mem.pop("lost_lines", None)
    text = f"{n['listed']:,} listed, {n['history_ready']:,} with history, {n['no_projection']:,} without a main projection"
    # These counters partition raw gaps only. They never repair forecast,
    # bookmaker, grade, wager or player-history alerts.
    if n["no_projection"] and not n["unverified_display"]:
        details = [(n["form_display"], "recent form"), (n["binary_display"], "binary rate"),
                   (n["paired_display"], "paired form"), (n["dota_display"], "Dota estimate"),
                   (n["no_secondary"], "without a separate estimate")]
        if sum(count for count, _ in details) == n["no_projection"]:
            text += " (" + ", ".join(f"{count:,} {label}" for count, label in details if count) + ")"
    losses = sum(n[k] for k in HARD)
    if losses:
        text += ". " + ", ".join(f"{k.replace('_',' ')} {n[k]}" for k in HARD if n[k])
    if n["history_absent"] or n["no_games"]:
        text += f". No history {n['history_absent']}, no games {n['no_games']}"
    if n["payout_only"]:
        text += f". Payout-based estimates only {n['payout_only']}"
    if n["units_without_evidence"]:
        text += f". {n['units_without_evidence']} with units but incomplete history or projection"
    if linked_lost:
        if sport in ("nhl", "cfb"):
            text += f". Unchanged PrizePicks ladder offers that lost history {linked_lost}"
        else:
            text += f". Unchanged app offers that lost history and became view-only {linked_lost}"
    if linked_review:
        text += f". Check view-only history on changed markets ({linked_review} affected)"
    for name, count in lost.items():
        text += f". Lost {name} {count} on unchanged offers"
    for name, count in review.items():
        text += f". Check {name} on changed offers ({count} affected)"
    if n["no_side"] or n["no_decision"] or n["no_estimate"] or n["no_quote_time"]:
        text += (f". No side {n['no_side']}, no decision {n['no_decision']}, "
                 f"no estimate {n['no_estimate']}, missing time {n['no_quote_time']}")
    if n["population_only"]:
        text += f". Population only {n['population_only']}"
    if n["unmatched_forecast"]:
        text += f". No matched sport forecast {n['unmatched_forecast']}"
    if missing:
        labels = dict(projected="projections", estimated="estimates", forecast_dated="saved forecasts", payouts="payouts")
        text += ". Markets losing " + ", ".join(f"{labels[k]} {v}" for k, v in missing.items())
    if item.get("price_pending"):
        text += ". Comparison prices awaiting a matched publication"
    if removed:
        text += f". Markets withdrawn {len(removed)} ({', '.join(removed[:3])})"
    if degraded:
        text += f". History disappeared for {len(degraded)} markets ({', '.join(degraded[:3])})"
    if n["view_only"]:
        text += f". {n['view_only']} view-only"
        if n["view_ladder"]:
            text += f", including {n['view_ladder']} ladder-only"
        if n["pending_history"] > n["view_only"]:
            text += f". {n['pending_history'] - n['view_only']} pending off board"
    elif n["pending_history"]:
        text += f". Awaiting history {n['pending_history']}"
    if n["source_invalid"]:
        text += f". Input rows needing review {n['source_invalid']}"
    if not empty:
        mem["nonempty"] = True
        mem.pop("empty", None)
    if losses or degraded or missing or severe:
        mem["loss"] = clocks
        if any(n[k] for k in ("missing_prices", "changed_prices", "invalid_prices")):
            mem["price_loss"] = now
        if degraded:
            mem["lost_history"] = sorted(set(mem.get("lost_history", ())).union(degraded))[:MAX_GROUPS]
        mem.pop("empty", None)
        return "wrong", text, True
    if not empty:
        still_missing = [k for k in mem.get("lost_history") or [] if k in mem["markets"] and not mem["markets"][k][1]]
        if still_missing:
            return "wrong", text + (f". Missing recent form for {len(still_missing)} previous markets "
                                    f"({', '.join(still_missing[:3])})"), True
        mem.pop("lost_history", None)
    if not _advanced(_obj(mem.get("loss")), clocks):
        return "unknown", "Waiting for fresh evidence of recovery", True
    if not empty and mem.get("price_loss") and not item.get("price_checked"):
        level = "wrong" if now - mem["price_loss"] >= SHIFT_S else "unknown"
        return level, "Waiting for a matching board to verify comparison prices", True
    # Empty after an outage is evidence only when both source clocks advance twice.
    if empty and (mem.get("nonempty") or mem.get("loss")):
        first = mem.setdefault("empty", clocks)
        if not _advanced(first, clocks):
            return "unknown", "Previously listed lines now empty, waiting for confirmation", True
        mem.pop("nonempty", None)
        mem.pop("empty", None)
    mem.pop("loss", None)
    mem.pop("price_loss", None)
    if empty:
        for key in ("markets", "samples", "forecasts", "withdrawn", "lost_history", "provider_forms"):
            mem.pop(key, None)
        return "off", "No listed lines on current source reads", False
    if linked_lost or linked_review or lost or review or item.get("price_pending") or removed or any(n[k] for k in ("overflow", "source_invalid", "pending_history", "history_absent", "no_games", "no_projection", "no_estimate",
                          "no_quote_time", "no_decision", "no_side", "population_only", "payout_only", "unmatched_forecast")):
        return "look", text, False
    return "good", text, False
