"""Current, card-only PrizePicks lines for soccer and tennis.

The member service accepts only the exact worker revision. Extra cards are
outside the actionable index. Verified regulation results can support a form
estimate, never a standalone price or a slip allocation.
"""
from collections import defaultdict
from datetime import datetime, timezone
import base64
import hashlib
import json
import math
import os
import time
import unicodedata
import zlib

from offer_contracts import expansion_context

APP = "prizepicks"
KINDS = ("goblin", "demon")
LIMIT = {"soccer":192, "tennis":64}
_BAD = (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError, OSError, zlib.error)


def enabled():
    return os.getenv("SCOUT_EXPANSION_PP_LADDER", "1") == "1"


def _ts(s):
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError
    return dt.timestamp()


def _utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def _id(native):
    return "e-" + hashlib.sha256(native.encode()).hexdigest()[:24]


def open_card(item, sport, now):
    try:
        o = item["offer"]
        return (enabled() and o["sport"] == sport and o["platform"] == APP and o["variant"] in KINDS
                and (sport != "soccer" or o["variant"] == "demon")
                and item["rec"].get("price_ladder_only") is True and item.get("ladder")
                and 0 <= now - _ts(o["observed_at"]) < 300
                and now < min(_ts(o["start"]), _ts(item["ladder"][0]["expires_at"])))
    except _BAD:
        return False


def _read(fields, rows, now, seen, lock, native_ids, selected=None):
    """Check the original projection revision on every number, including side restrictions."""
    if not isinstance(rows, list) or not 0 < len(rows) <= 32:
        return
    end = min(_ts(fields["start"]), _ts(seen) + 300, _ts(lock))
    if now >= end or fields.get("platform") != APP:
        return
    expiry = _utc(end)
    first, ladder, unique = None, [], set()
    for kind, line, bits, native, rev in rows:
        if (kind not in KINDS or type(line) not in (int, float) or not math.isfinite(line) or line < 0
                or type(bits) is not int or bits not in (1, 2, 3)
                or not isinstance(native, str) or not native.isdigit() or native in native_ids
                or (kind, line) in unique):
            return
        sides = {k:{"multiplier":None} for k,mask in (("over",1), ("under",2)) if bits & mask}
        quote = dict(fields, variant=kind, line=line, offer_id=native, sides=sides,
                     identity_status="provider_only", forecast=None)
        actual = hashlib.sha256(json.dumps(quote, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if actual != rev:
            return
        native_ids.add(native)
        unique.add((kind, line))
        # Old workers and in-flight snapshots can still send mixed groups.
        # Check the entire group but never create an ID, link or index entry
        # for a soccer Goblin, even on a direct request for its revision.
        if fields["sport"] == "soccer" and kind == "goblin":
            continue
        rid = _id(native)
        if first is None and (selected is None or rid == selected):
            first = dict(quote, observed_at=seen, revision=rev)
        ladder.append(dict(platform=APP, offer_id=rid, line_type=kind, line=line, over=bool(bits & 1), under=bool(bits & 2),
                           seen_at=seen, expires_at=expiry))
    if first:
        return first, ladder


def _fields(o):
    return {k:v for k,v in o.items() if k not in (
        "observed_at","source_updated_at","offer_id","revision","variant","line",
        "forecast","identity_status","sides")}


def _anchors(sport, seen, rows, index, now, native_ids):
    for native, revision, rungs in rows:
        try:
            item = index.get((APP, _id(native)))
            if item is None:
                continue
            o = item["offer"]
            if (o["revision"] != revision or o["variant"] != "standard" or o["sport"] != sport
                    or o["observed_at"] != seen or item["rec"].get("inventory_only")):
                continue
            fields = _fields(o)
            proof = _read(fields, rungs, now, seen, item["rec"]["event"]["lock_utc"], native_ids)
            if proof:
                item["ladder"] = proof[1]
                item["rungs"] = rungs
                item["primary"] = (_id(native), o["line"], "over" in o["sides"], "under" in o["sides"])
                item["rec"]["ladder_size"] = len(proof[1])
        except _BAD:
            continue


def _regulation_scope(o, facts, ident):
    # For verified league fixtures the worker omits scope_rule. Cups and
    # knockout fixtures still need the worker's actual stage evidence.
    if "scope_rule" not in facts:
        comp = ident["competition"]
        return (comp in expansion_context.REGULATION_LEAGUES and o.get("competition_code") == comp
                and ident["event_id"].startswith("soccer:espn:" + comp + ":"))
    rule = facts["scope_rule"]
    return (rule["version"] == "sg-scope-1" and rule["extra_time"] == "none"
            and rule["basis"] in ("stage_draws", "same_stage_earlier_seasons", "first_leg")
            and (rule["basis"] == "first_leg" or (type(rule["draws"]) is int
                 and type(rule["finals"]) is int and 2 <= rule["draws"] <= rule["finals"])))


def _regulation_point(o, facts, games, now, *, standard=False):
    """Bind a worker result to a regulation-only fixture and this exact quote.

    Do not apply cup extra-time rules to a ninety-minute average. Keep the
    original games available on a bad or incomplete optional receipt.
    """
    try:
        import history_point
        ident, event = facts["identity"], facts["event"]
        checked = _ts(facts["checked_at"])
        if (o["sport"] != "soccer" or o["platform"] != APP or o["variant"] != ("standard" if standard else "demon")
                or o["scope"] != "full_game" or facts["scope"] != "regulation"
                or facts["fixture_binding"] != expansion_context.binding(o)
                or event["event_id"] != ident["event_id"] or event["status"] != "scheduled"
                or _ts(event["start"]) != _ts(o["start"]) or not checked <= now < _ts(event["start"])
                or not _regulation_scope(o, facts, ident)
                or not (5 if standard else 3) <= len(games) == len(facts["games"]) <= 20):
            return
        # A contradictory or late bench report is not evidence of a start.
        if any(row.get("starter") == "no" and row.get("event_id") == ident["event_id"]
               and row.get("player_id") == ident["player_id"] for row in facts.get("context_rows", ())):
            return
        prefix = "soccer:espn:" + ident["competition"] + ":"
        samples = []
        last = checked
        for g in games:
            start = _ts(g["date"])
            if (not start < last or not start < _ts(g["known_at"]) <= checked
                    or not g["event_id"].startswith(prefix) or g.get("starter") in ("no", False)
                    or g["source"] not in ("espn", "fotmob")
                    or type(g["value"]) not in (int, float) or not math.isfinite(g["value"])
                    or (g["value"] < 0 and not (standard and o["stat"] in ("fantasy_outfield", "fantasy_goalie")))):
                return
            samples.append((g["event_id"], g["date"], g["value"]))
            last = start
        point = history_point.estimate(samples, event["event_id"], before=facts["checked_at"])
        # A filtered or mismatched log cannot borrow an old fitted point.
        if not point or point != facts.get("point"):
            return
        return point
    except _BAD:
        return


def _soccer_point(rec, o, facts, games, now):
    try:
        import workspace_points
        point = _regulation_point(o, facts, games, now)
        if not point:
            return
        workspace_points.attach(rec, point)
        if rec.get("point_estimate"):
            # Under five games is display-only recent form, never a side read.
            rec["history"]["verified_regulation"] = len(games) >= 5
            rec["history_until"] = min(rec["inventory_until"], _ts(rec["event"]["lock_utc"]),
                                       _ts(facts["event"]["start"]), _ts(o["observed_at"]) + 300)
    except _BAD:
        return


def _front_history(view, fields, doc, now):
    try:
        q = doc["pp_ladder"]["alternate_history"][view._key(fields)]
        checked = _ts(q["checked_at"])
        ident = q["identity"]
        if (q.get("error") or not q.get("fixture_binding")
                or q["fixture_binding"] != expansion_context.binding(fields)
                or not checked <= now < checked + 600 or q["scope"] != "regulation"
                or not ident["player_id"] or ident["event_id"] != q["event"]["event_id"]
                or (fields.get("competition_code") and ident["competition"] != fields["competition_code"])
                or not 0 < len(q["games"]) <= 20 or not view._history_ok(q)):
            return {}
        return q
    except _BAD:
        return {}


def _extra(view, fields, rungs, seen, doc, now, native_ids, selected=None):
    sport = doc["sport"]
    if fields.get("sport") != sport:
        return
    facts = (doc.get("research") or {}).get(view._key(fields)) or {}
    front = sport == "soccer" and not facts
    if front:
        facts = _front_history(view, fields, doc, now)
    if (facts.get("error") or facts.get("draw_withdrawn") or not view._history_ok(facts)
            or (facts and facts.get("fixture_binding") != expansion_context.binding(fields))):
        return
    fixture = view._fixture_clock(fields, facts, now)
    if not fixture:
        return
    proof = _read(fields, rungs, now, seen, fixture[1], native_ids, selected)
    if not proof:
        return
    o, ladder = proof
    if not view._price_ok(o):
        return
    research = facts if facts.get("identity") else view.provider_research(o, facts)
    rec = view._record(o, research, None)
    if not facts.get("identity"):
        rec["event"]["id_kind"] = APP
    rec["event"].update(start_utc=fixture[0], lock_utc=fixture[1])
    rec.update(price_ladder_only=True, view_only=True, research_only=True, slip_ok=False,
               ladder_size=len(ladder), inventory_until=_ts(ladder[0]["expires_at"]))
    reason = "The app lists this alternate. Its payout depends on the full entry."
    games = view.member_games(research)
    if ((rec["scout"].get("hold") or {}).get("code") == "av_not_starting"
            or expansion_context.substitute(o, research, now)):
        return
    rec["scout"].update(units=0.0, stake_reason=reason, hold=dict(short="Alternate line", reason=reason),
                        validation=dict(kind="research", label="Alternate line", detail=reason))
    if not games:
        rec["history"].update(l5=None, l10=None, l20=None, avg=None)
    elif sport == "soccer":
        _soccer_point(rec, o, research, games, now)
        if front and facts:
            rec["history_until"] = min(rec["inventory_until"], _ts(facts["checked_at"]) + 600,
                                       _ts(rec["event"]["lock_utc"]))
    item = dict(offer=o, research=research, rec=rec, forecast=None, events=[], ladder=ladder, rungs=rungs)
    return item


def add(doc, now, index, cards, records):
    """Fail closed for optional inventory. Primary records and coverage are independent."""
    import workspace_expansion as view
    sport = doc.get("sport")
    block = doc.get("pp_ladder")
    if not enabled() or not block or sport not in LIMIT:
        return [], None
    extra, pages = [], None
    try:
        src = (doc.get("sources") or {}).get(APP) or {}
        seen = block["at"]
        if (src.get("ok") is not True or src.get("combined") is not True or src.get("carried")
                or _ts(src["checked_at"]) != _ts(seen) or not 0 <= now - _ts(seen) < 300):
            return [], None
        standard = [o for o in doc["offers"] if isinstance(o, dict) and o.get("platform") == APP
                    and o.get("variant") == "standard"]
        native_ids = {o["offer_id"] for o in standard}
        deny = {view._key(o) for o in standard}
        _anchors(sport, seen, block.get("linked") or [], index, now, native_ids)
        if not view.view_only_on():
            return [], None
        for fields, rungs in (block.get("extra") or [])[:LIMIT[sport]]:
            try:
                k = view._key(fields)
                if k in deny:
                    continue
                item = _extra(view, fields, rungs, seen, doc, now, native_ids)
                if not item:
                    continue
                key = (APP, item["rec"]["offer"]["offer_id"])
                if key in index or key in cards:
                    continue
                # Keep approved front-page art private to this exact, already
                # verified offer. Never write it into the offer or member record.
                photos = block.get("portraits")
                actor = item["offer"].get("player_id")
                if (sport == "soccer" and isinstance(actor, str) and isinstance(photos, dict)
                        and len(photos) <= LIMIT[sport]):
                    url = photos.get(actor)
                    if isinstance(url, str) and len(url) <= 500:
                        item["portrait"] = url
                deny.add(k)
                cards[key] = item
                records.append(item["rec"])
                extra.append(item["offer"])
            except _BAD:
                continue
        if block.get("more"):
            pages = _index(view, block["more"], doc, seen, now, native_ids, deny)
    except _BAD:
        pass
    return extra, pages


def _fold(text):
    return "".join(ch for ch in unicodedata.normalize("NFKD", str(text).casefold()) if ch.isalnum())


def siblings(index, cards):
    """A compact pointer to the matching offer, never a second actionable row."""
    return {line["offer_id"]: row for group in (index, cards) for row in group.values()
            for line in row.get("ladder", ()) if line["offer_id"] != row["rec"]["offer"]["offer_id"]}


def _index(view, encoded, doc, seen, now, native_ids, deny):
    """One compact byte row per market. Keep neither the full offer tree nor the source board."""
    if not isinstance(encoded, str) or len(encoded) > 2_500_000:
        return
    decoder = zlib.decompressobj()
    data = decoder.decompress(base64.b64decode(encoded, validate=True), 8_000_001)
    if (len(data) > 8_000_000 or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail
            or data.count(b"\n") > 18000):
        return
    sport = doc["sport"]
    entries, stats, players, facts, siblings = {}, defaultdict(list), defaultdict(list), {}, {}
    markets = {}
    raw_groups = raw_prices = 0
    for line in data.splitlines():
        try:
            fields, rungs = json.loads(line)
            raw_groups += 1
            raw_prices += len(rungs)
            key = view._key(fields)
            if key in deny or fields["sport"] != sport:
                continue
            row = (doc.get("research") or {}).get(key) or {}
            if (row.get("error") or row.get("draw_withdrawn") or not view._history_ok(row)
                    or (row and row.get("fixture_binding") != expansion_context.binding(fields))):
                continue
            fixture = view._fixture_clock(fields, row, now)
            if not fixture:
                continue
            proof = _read(fields, rungs, now, seen, fixture[1], native_ids)
            if not proof or not view._price_ok(proof[0]):
                continue
            rid = _id(proof[0]["offer_id"])
            until = _ts(proof[1][0]["expires_at"])
            entries[rid] = line, until
            for rung in proof[1][1:]:
                siblings[rung["offer_id"]] = rid
            for tag in {_fold(fields["stat"]), _fold(fields["label"])}:
                stats[tag].append(rid)
            markets[fields["stat"]] = fields["label"]
            players[_fold(fields["player"])].append(rid)
            deny.add(key)
            if row:
                facts[key] = row
        except _BAD:
            continue
    if entries:
        return dict(all=list(entries), entries=entries, siblings=siblings, stats=dict(stats), players=dict(players),
                    source_groups=raw_groups, source_prices=raw_prices,
                    markets=[dict(stat=k, label=markets[k]) for k in sorted(markets, key=markets.get)],
                    at=seen, end=_ts(seen) + 300, doc=dict(sport=sport, research=facts))


def item(snap, book, rid, now):
    import workspace_expansion as view
    if not snap or book != APP or not enabled() or not view.view_only_on():
        return
    parent = (snap.get("ladder_links") or {}).get(rid)
    if parent:
        try:
            if not view._open_card(parent, parent["offer"]["sport"], now) or not current(parent, now):
                return
            fields = _fields(parent["offer"])
            facts = parent["research"]
            doc = dict(sport=fields["sport"])
            if facts.get("fixture_binding") == expansion_context.binding(fields):
                doc["research"] = {view._key(fields): facts}
            match = _extra(view, fields, parent["rungs"], parent["offer"]["observed_at"], doc, now, set(), rid)
            if match and parent.get("primary"):
                match["primary"] = parent["primary"]
            return match
        except _BAD:
            return
    pages = (snap or {}).get("ladder_pages")
    if not pages or not pages["end"] - 300 <= now < pages["end"]:
        return
    row = pages["entries"].get(pages["siblings"].get(rid, rid))
    if row and now < row[1]:
        try:
            fields, rungs = json.loads(row[0])
            return _extra(view, fields, rungs, pages["at"], pages["doc"], now, set(), rid)
        except _BAD:
            return


def page(snap, *, stat="", player="", offset=0, limit=48):
    """Page additional groups only. No provider calls, regrading, or full offer scans."""
    import workspace_expansion as view
    offset, limit = max(0, int(offset)), max(1, min(96, int(limit)))
    out = dict(records=[], markets=[], total=0, offset=offset, next_offset=None, expires_at=None)
    pages = (snap or {}).get("ladder_pages")
    now = time.time()
    if (not pages or not enabled() or not view.view_only_on()
            or not pages["end"] - 300 <= now < pages["end"]):
        return out
    out["markets"] = [m for m in pages["markets"] if any(
        now < pages["entries"][rid][1] for rid in pages["stats"][_fold(m["stat"])])]
    query = _fold(stat or "")
    candidates = pages["stats"].get(query, ()) if query else pages["all"]
    needle = _fold(player or "")
    names = {rid for name, ids in pages["players"].items() if needle in name for rid in ids} if needle else None
    keys = [key for key in candidates if (names is None or key in names) and now < pages["entries"][key][1]]
    chunk = keys[offset:offset + limit]
    end = min((pages["entries"][k][1] for k in chunk), default=pages["end"])
    out.update(total=len(keys), next_offset=offset + limit if offset + limit < len(keys) else None,
               expires_at=_utc(end))
    for rid in chunk:
        hit = item(snap, APP, rid, now)
        if hit is not None:
            out["records"].append(hit["rec"])
    return out


def current(item, now):
    if not enabled():
        return []
    try:
        soccer = (item.get("offer") or {}).get("sport") == "soccer"
        return [row for row in item["ladder"] if _ts(row["seen_at"]) <= now < _ts(row["expires_at"])
                and (not soccer or row.get("line_type") == "demon")]
    except _BAD:
        return []
