"""Use the same bounded soccer history pass for the first visible PP alternates.

The ordinary offer capture and the member ladder have independent size limits.
A displayed group can be absent from offers altogether. Only the official
reader resolves the player and calculates the history. No phantom quote is
placed in the primary board, forecast log, pricing, or settlement.
"""
import hashlib
import json
import math
import os
import re

from offer_contracts import expansion_context
from . import expansion_ladder as ladder, expansion_offers as adapters
from .contracts import parse_utc

_BAD = (OSError, OverflowError, TypeError, KeyError, ValueError, IndexError, AttributeError)
MAX_BYTES = 512_000
MAX_AGE = 600  # Same as the player research cache. Quote expiry remains 300s.


def _offer(fields, rungs, stamp):
    """Match every rung to its original provider revision before scheduling any work."""
    if (fields.get("sport") != "soccer" or fields.get("platform") != "prizepicks"
            or fields.get("scope") != "full_game" or not expansion_context.binding(fields)
            or not fields.get("stat") or adapters.PP_MARKETS["soccer"].get(fields.get("label")) != fields["stat"]
            or not 1 <= len(rungs) <= 32):
        return
    first, ids, lines = None, set(), set()
    for kind, line, mask, native, revision in rungs:
        if (kind != "demon" or type(line) not in (float, int) or not math.isfinite(line)
                or line < 0 or line in lines or type(mask) is not int or mask not in (1, 2, 3)
                or not isinstance(native, str) or not native.isdigit() or native in ids):
            return
        sides = {side: {"multiplier": None} for side, bit in (("over", 1), ("under", 2)) if mask & bit}
        offer = dict(fields, variant=kind, line=line, offer_id=native, sides=sides,
                     identity_status="provider_only", forecast=None)
        raw = json.dumps(offer, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()
        if hashlib.sha256(raw).hexdigest() != revision:
            return
        if first is None:
            first = dict(offer, revision=revision, observed_at=stamp)
        ids.add(native)
        lines.add(line)
    return first


def candidates(directory, board, previous, bindings, instant):
    """Exact, same-capture markets only. The primary worker owns all its existing keys."""
    from .expansion_research import key
    try:
        if (not board.get("sources", {}).get("prizepicks", {}).get("ladder")
                or not ladder.enabled()):
            return {}
        # Match attach(): only research for current board markets affects the ordering.
        current = {k: previous[k] for k, b in bindings.items()
                   if k in previous and b and previous[k].get("fixture_binding") == b}
        page = ladder.selection(directory, "soccer", dict(board, research=current),
                                instant, front_only=True)
        if not page or page.get("state") != "read":
            return {}
        pending = {}
        for fields, rungs in page["extra"][:ladder.MAX_EXTRAS["soccer"]]:
            try:
                k = key(fields)
                if k in bindings:
                    continue
                o = _offer(fields, rungs, page["at"])
                if o:
                    pending[k] = o
            except _BAD:
                continue
        return pending
    except _BAD:
        return {}


def keeper_teams(directory, board, catalogs, now):
    """Roster hints for a scheduled keeper market absent from the ordinary slate."""
    from . import expansion_history as history
    from .expansion_research import key
    if os.getenv("SOCCER_KEEPER_ROSTERS_1228", "1") != "1" or board.get("sport") != "soccer":
        return {}
    try:
        primary = {key(o): None for o in board["offers"]}
        front = candidates(directory, board, {}, primary, now.timestamp())
        teams = {}
        for offer in front.values():
            comp = offer.get("competition_code")
            if (offer.get("stat") != "saves" or offer.get("role") != "Goalkeeper"
                    or comp not in expansion_context.REGULATION_LEAGUES):
                continue
            hits = []
            for match in (catalogs.get(comp) or {}).values():
                if (match.get("competition") != comp or not history._schedule_id(match)
                        or parse_utc(match["start"]) != parse_utc(offer["start"])):
                    continue
                owners = history.soccer_teams(offer, match)
                if (len(owners) == 1 and re.fullmatch(r"soccer:espn:" + re.escape(comp) + r":[0-9]+:[0-9]+", match["event_id"])
                        and all(re.fullmatch(r"soccer:team:espn:[0-9]+", p["id"]) for p in match["participants"])):
                    hits.append((match, owners[0]["id"]))
            if len(hits) != 1:
                continue
            match, team = hits[0]
            k = f"{comp}:{team}"
            teams.setdefault(k, dict(competition=comp, team=team, matches=[],
                                     keeper_at=offer["observed_at"]))["matches"].append(match)
        return teams
    except _BAD:
        return {}


def store(doc, records, limit):
    """Spend leftover publication bytes only. Main readers never see a partial stat sheet."""
    if not records:
        return {}
    try:
        available = limit - len(json.dumps(doc, separators=(",", ":"))) - len(',"ladder_players":{}')
        available = min(MAX_BYTES, available)
        kept = {}
        for k in sorted(records, key=lambda x: (not records[x].get("games"), x)):
            size = len(json.dumps({k: records[k]}, separators=(",", ":"), allow_nan=False)) - 2 + bool(kept)
            if size <= available:
                available -= size
                kept[k] = records[k]
        if kept:
            doc["ladder_players"] = kept
        return kept
    except _BAD:
        return {}


def append(extra, room, page, data, instant):
    """Attach only bounded, same-publication logs. Never evict a price to fit a log."""
    from . import expansion_research as research
    try:
        if not data.get("research_at") or not data.get("sources", {}).get("prizepicks", {}).get("ladder"):
            return extra
        native = {research.key(o) for o in data["offers"]}
        missing = [(research.key(f), f) for f, _ in page["extra"] if research.key(f) not in native]
        if not missing:
            return extra
        doc = research.saved("soccer")
        if doc.get("at") != data["research_at"]:
            return extra
        prefix = b',"alternate_history":{'
        remaining = min(MAX_BYTES, room - len(extra) - len(prefix) - 2)
        chunks = []
        for k, fields in missing[:ladder.MAX_EXTRAS["soccer"]]:
            try:
                q = doc.get("ladder_players", {}).get(k) or doc["players"].get(k)
                if (not q or q.get("error") or not q.get("identity") or q.get("scope") != "regulation"
                        or not 0 <= instant - parse_utc(q["checked_at"]).timestamp() < MAX_AGE
                        or not q.get("fixture_binding") or q["fixture_binding"] != expansion_context.binding(fields)
                        or not 0 < len(q["games"]) <= 20):
                    continue
                # Omit worker-only data. Preserve evidence and confirmed substitute holds.
                facts = {name: q[name] for name in ("identity", "event", "fixture_binding", "scope", "scope_rule",
                         "checked_at", "games", "point", "context_rows", "context", "component_model") if name in q}
                chunk = (json.dumps(k) + ":" + json.dumps(facts, separators=(",", ":"), allow_nan=False)).encode("ascii")
                if len(chunk) + 1 <= remaining:
                    chunks.append(chunk)
                    remaining -= len(chunk) + 1
            except _BAD:
                continue
        if chunks:
            return b"".join((memoryview(extra)[:-1], prefix, b",".join(chunks), b"}}"))
    except _BAD:
        pass
    return extra
