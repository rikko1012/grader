"""New-sport (WNBA, CBB, CFB, MLB, NHL, Valorant, CoD) pick'em settlement. Shadow only: no member reads this.

settle(offer, identity, side, rows, settled_at=..., participation=None) is a pure function from one offered side and the
final rows of its event (history.db, latest revision available at settle time) to one outcome:
  win | loss | push | void | pending (with a reason). Nothing is ever guessed:
  - identity: the offer carries provider ids (sport:prizepicks:..., sport:underdog:...); history carries source ids. Only a
    resolved identity.resolve() proof (captured pregame) links them, and it must be bound to this exact offer
    (identity_problem). No proof -> pending 'identity_unresolved'; a proof for anything else -> 'identity_mismatch'.
  - missing is not zero: no final row for the player -> pending 'no_final_row' (a missing box row is NOT a DNP); a component
    of the stat absent from the row -> pending 'stat_not_recorded' (CFB stores only the box groups a player appears in;
    the NFL path's group-absence-means-zero contract is deliberately NOT applied here).
  - void needs explicit proof, never absence: the source's own ESPN WNBA / CBB DNP row (history.espn_box's didNotPlay
    contract: empty stats, context did_not_play / participation / participation_source), bound to the proof's event and
    player and known at settle time; or a proof passed explicitly: {'status': 'did_not_play'} or, for esports,
    {'status': 'map_not_played', 'positions': [...]}. A player or map with no rows is NOT proof of anything.
  - Underdog NHL only: goalie not started -> void, started -> graded, unknown -> pending; no ice time -> void, any ice
    time -> valid (official page text, underdog-nhl-rules.txt). MLB pitcher / PrizePicks goalie starts are recorded as
    participation_facts but no rule is documented, so those stay rule_unverified. A full listed team without the player (stand-in) stays pending 'player_absent_from_played_map'
    with Underdog's official void rule recorded, until that inference is approved.
  - a rule that is not documented in this repo for this platform / sport -> pending 'rule_unverified' with the rule name.
  - corrections: the caller reads finals as of settle time (event_rows); every receipt records the revisions it used, and
    record() appends a new receipt that names the one it supersedes. Receipts are never rewritten or deleted.

Rule sources (all already in this repo; nothing new was read for this module):
  PP_DNP / PP tie        gradecore/dota_settlement.py RULES['prizepicks'] (help-center page read 2026-12-03, official) and
                         sports/settlement.py SETTLE_RULES (help 2026-10-19)
  UD tie / DNP void      gradecore/dota_settlement.py RULES['underdog'] (UD_TIES, UD_VOIDS official) and
                         sports/settlement.py SETTLE_RULES (help 10982402)
  UD esports maps        gradecore/dota_settlement.py RULES['underdog'] (UD_ESPORTS official: a player must play every
                         stated map; maps outside the scope do not count; 'For LoL, Dota, and CoD, there is no overtime')
  UD NHL shots           underdog 10361760 pick-em-scoring-nhl (official; page text saved by Codex 2026-12-11 in
                         cs2_scout_ops/logs/retention_1211/source-gap-evidence/underdog-nhl-rules.txt): Shots = shots on
                         goal. Its goalie-start / time-on-ice / overtime clauses are not adopted (rules stay unverified).
  overtime included      gradecore/book_rules.py PICKEM (search-summary sourced 2026-11-12, NOT a page read): official
                         box-score totals already include overtime / extra innings; recorded with that basis.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import receipt_archive, source_archive
from .catalog import NEW_SPORTS
from .history import number
from .research import MARKETS

VERSION = "ns-settle-1"
PLATFORMS = ("prizepicks", "underdog")
ESPORTS = ("valorant", "cod")
TEAM_SIZE = {"valorant": 5, "cod": 4}
VALORANT_REGULATION_ROUNDS = 24          # 12-12 goes to overtime: a map with more than 24 rounds had overtime
START_TOLERANCE_S = 900                  # identity.resolve's start tolerance; a final further away was moved
DECIDED = ("win", "loss", "push", "void")

OFFICIAL, DERIVED, SEARCH, UNKNOWN = "official", "derived_official", "search_summary", "unknown"
GRADE, VOID, PUSH = "grade", "void", "push"


def _r(outcome, basis, ref):
    return {"outcome": outcome, "basis": basis, "ref": ref}


_PP_DNP = "prizepicks dnps-reboots-and-ties (gradecore/dota_settlement.PP_DNP, read 2026-12-03)"
_UD_TIES = "underdog 8974260 tied-or-voided-picks (gradecore/dota_settlement.UD_TIES)"
_UD_VOIDS = "underdog 10982402 (gradecore/dota_settlement.UD_VOIDS; sports/settlement.SETTLE_RULES)"
_UD_ESPORTS = "underdog 10905524 pick-em-scoring-esports (gradecore/dota_settlement.UD_ESPORTS)"
_UD_NHL = ("underdog 10361760 pick-em-scoring-nhl 'Shots: counts the number of shots on goal' (page text: cs2_scout_ops/logs/"
           "retention_1211/source-gap-evidence/underdog-nhl-rules.txt, verified by Codex 2026-12-11)")
_PICKEM = "gradecore/book_rules.PICKEM overtime 'included' (web search summary 2026-11-12, page not opened)"

RULES = {
    "prizepicks": {
        "tie_on_line": _r(PUSH, OFFICIAL, _PP_DNP),
        "did_not_play_proven": _r(VOID, OFFICIAL, _PP_DNP),
        "played": _r(GRADE, DERIVED, _PP_DNP + ": any participation is not a DNP"),
        "overtime_in_box_total": _r(GRADE, SEARCH, _PICKEM),
        # Everything below has no PrizePicks page in the repo (its DNP page defers to an in-app league chart).
        "pitcher_or_goalie_start_rule": _r(None, UNKNOWN, "league scoring chart not on file"),
        "zero_exposure_appearance": _r(None, UNKNOWN, "league scoring chart not on file"),
        "start_changed": _r(None, UNKNOWN, _PP_DNP + ": postponement rule is per league chart"),
        "scoped_map_not_played": _r(None, UNKNOWN, "no PrizePicks esports page"),
        "player_missed_a_scoped_map": _r(None, UNKNOWN, "no PrizePicks esports page"),
        "maps_beyond_scope_played": _r(None, UNKNOWN, "Dota-only registered assumption (A1); not registered for these sports"),
        "valorant_overtime": _r(None, UNKNOWN, "no PrizePicks esports page"),
        "esports_scope_exact": _r(GRADE, DERIVED, "the offer's own map scope; nothing outside it is read"),
    },
    "underdog": {
        "tie_on_line": _r(PUSH, OFFICIAL, _UD_TIES),
        "did_not_play_proven": _r(VOID, OFFICIAL, _UD_VOIDS),
        "played": _r(GRADE, DERIVED, _UD_VOIDS + ": only an inactive player is voided"),
        "overtime_in_box_total": _r(GRADE, SEARCH, _PICKEM),
        "pitcher_or_goalie_start_rule": _r(None, UNKNOWN, "no Underdog page on file"),
        "zero_exposure_appearance": _r(None, UNKNOWN, "no Underdog page on file"),
        "start_changed": _r(None, UNKNOWN, "Underdog's 36 h rule on file is esports-only (UD_DELAYS)"),
        # Official Underdog help (pick-em-scoring-nhl, article 10361760): "Shots: counts the number of shots on goal."
        # Page text saved 2026-12-11 by Codex: cs2_scout_ops/logs/retention_1211/source-gap-evidence/underdog-nhl-rules.txt.
        # The same page's goalie-start, time-on-ice (DNP) and overtime clauses are NOT adopted here: those stay on their
        # own unverified rules above (pitcher_or_goalie_start_rule, zero_exposure_appearance, overtime_in_box_total).
        "nhl_shots_definition": _r(GRADE, OFFICIAL, _UD_NHL),
        "nhl_goalie_not_started": _r(VOID, OFFICIAL, _UD_NHL + ": 'A goalie who does not start will be void.'"),
        "nhl_goalie_started": _r(GRADE, OFFICIAL, _UD_NHL + ": goalie start from NHL goalie/summary.gamesStarted"),
        "nhl_no_ice_time": _r(VOID, OFFICIAL, _UD_NHL + ": 'If a player does not receive any time on the ice ... void'"),
        "nhl_ice_time": _r(GRADE, OFFICIAL, _UD_NHL + ": 'Once the player has one second of ice time, all selections are valid'"),
        "scoped_map_not_played": _r(VOID, DERIVED, _UD_ESPORTS + ": a player must play every stated map"),
        "player_missed_a_scoped_map": _r(VOID, OFFICIAL, _UD_ESPORTS),
        "maps_beyond_scope_played": _r(GRADE, OFFICIAL, _UD_ESPORTS + ": 'Projections are only for the maps listed'"),
        "valorant_overtime": _r(None, UNKNOWN, _UD_ESPORTS + " covers LoL/Dota/CoD only"),
        "esports_scope_exact": _r(GRADE, OFFICIAL, _UD_ESPORTS),
    },
}

# Stats whose participation rule is a starter rule we have not read (MLB pitchers, NHL goalies).
STARTER_STATS = {"mlb": {"pitcher_strikeouts", "pitcher_outs", "earned_runs", "hits_allowed", "walks_allowed"},
                 "nhl": {"saves", "goals_allowed"}}
# The exposure field that proves a played row actually had playing time, per sport (CFB rows exist only with a stat).
EXPOSURE = {"wnba": "min", "cbb": "min", "nhl": "minutes"}


def instant(value):
    d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("timestamp requires a timezone")
    return d.astimezone(timezone.utc)


def positions(scope):
    """'full_game' -> None; 'map3' -> (3,); 'maps1_2' -> (1, 2). Anything else is not an exact period."""
    if scope == "full_game":
        return None
    m = re.fullmatch(r"map(\d)", scope or "")
    if m and int(m[1]) >= 1:
        return (int(m[1]),)
    m = re.fullmatch(r"maps(\d)_(\d)", scope or "")
    if m and 1 <= int(m[1]) < int(m[2]) <= 7:
        return tuple(range(int(m[1]), int(m[2]) + 1))
    raise ValueError("unsupported exact period")


# ---------------------------------------------------------------- finals reader (read only, as of settle time)

def event_rows(path, sport, event_id, at):
    """Latest revision per (player, scope) of one event that was AVAILABLE at `at`: observed <= at, and, for imported rows,
    imported_at <= at (the same restrictions as store.history's as-of read). Each row gets _revision, _observed and the
    effective known_at. A missing store -> []. Bounded (one event)."""
    if sport not in NEW_SPORTS or not str(event_id).startswith(sport + ":"):
        raise ValueError("wrong sport / event")
    path = Path(path)
    if not path.exists():
        return []
    cutoff = instant(at).isoformat()
    # Rank over the same verified live + archived union (ns-src-archive-1).
    with source_archive.view(path, "history", "sport=? AND event=?", (sport, event_id)) as con:
        # Some SQLite plans prefer the player index for the window order
        # and scan every player in the sport for a single requested event.
        # Only name the exact non-partial index when this store has it.
        indexed = any(r[1] == "event_history" and not r[4] for r in con.execute("PRAGMA index_list(observations)"))
        hint = ""
        if indexed and [r[2] for r in con.execute("PRAGMA index_info(event_history)")] == ["sport", "event"]:
            hint = " INDEXED BY event_history"
        imported = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'").fetchone()
        avail = ("(SELECT i.imported_at FROM import_availability i WHERE i.revision=observations.revision)"
                 if imported else "NULL")
        extra, params = "", [sport, event_id, cutoff]
        if imported:
            extra = (" AND NOT EXISTS (SELECT 1 FROM import_availability i WHERE i.revision=observations.revision"
                     " AND i.imported_at>?)")
            params.append(cutoff)
        rows = con.execute(
            "SELECT revision,observed,payload,imported_at,player,scope,start FROM ("
            "SELECT revision,observed,payload,player,scope,start," + avail + " AS imported_at,"
            " ROW_NUMBER() OVER (PARTITION BY player,scope ORDER BY observed DESC,rowid DESC) AS rn FROM observations"
            + hint + " WHERE sport=? AND event=? AND observed<=?" + extra + ") WHERE rn=1 LIMIT 2000", params).fetchall()
    out = []
    for revision, observed, payload, imported_at, player, scope, start in rows:
        r = json.loads(payload)
        if not isinstance(r, dict) or (r.get("sport"), r.get("event_id"), r.get("player_id"),
                r.get("scope"), r.get("start"), r.get("observed_at")) != (sport, event_id, player, scope, start, observed):
            raise ValueError("event observation differs from its indexed identity")
        r["_revision"], r["_observed"] = revision, observed
        if imported_at:
            r["source_known_at"], r["imported_at"] = r["known_at"], imported_at
            r["known_at"] = max(r["known_at"], imported_at, key=instant)
        out.append(r)
    return out


# ---------------------------------------------------------------- the pure settlement

IDENTITY_MAX_AGE_S = 21600              # identity.resolve's max_age_s: the facts behind a proof are at most 6 h old


def identity_problem(offer, identity, *, at=None, max_age_s=None):
    """None when `identity` is a resolve() proof for exactly this offer, else (reason, detail).
    Bound fields: resolved; the offer's sport (no default); source-namespaced event / player ids of that sport (and of the
    proof's source when it names one); the proof's provider event / player ids equal the offer's; source start within
    START_TOLERANCE_S of the offer's start; checked_at present, before the start (a pregame proof) and, given `at`, not after
    it (and not older than max_age_s); the proof's event / player observation times present and not after checked_at."""
    if not isinstance(identity, dict) or identity.get("resolved") is not True:
        return "identity_unresolved", "no resolved proof"
    sport = offer.get("sport")
    if identity.get("sport") != sport:
        return "identity_mismatch", "proof sport differs from the offer's"
    eid, pid, src = str(identity.get("event_id") or ""), str(identity.get("player_id") or ""), identity.get("source")
    if not eid.startswith(f"{sport}:") or not pid.startswith(f"{sport}:") or len(eid.split(":")) < 3 or len(pid.split(":")) < 3:
        return "identity_mismatch", "source ids are not of the offer's sport"
    if src and not eid.startswith(f"{sport}:{src}:"):
        return "identity_mismatch", "event id is not of the proof's source"
    proof = identity.get("proof")
    if not isinstance(proof, dict) or proof.get("provider_event_id") != offer.get("event_id") \
            or proof.get("provider_player_id") != offer.get("player_id") or not offer.get("event_id") \
            or not offer.get("player_id"):
        return "identity_mismatch", "proof is for a different provider event / player"
    try:
        start, source_start = instant(offer["start"]), instant(identity["source_start"])
        checked = instant(identity["checked_at"])
        seen = [instant(proof["event_observed_at"]), instant(proof["player_observed_at"])]
    except (KeyError, TypeError, ValueError):
        return "identity_mismatch", "proof times missing or without a timezone"
    delay = (start - source_start).total_seconds()
    from .cod_slots import reciprocal
    delayed = (sport == 'cod' and src == 'breakingpoint'
               and (reciprocal(offer,identity,delay) or (offer.get('platform') == 'prizepicks' and (
                    START_TOLERANCE_S < delay <= 1800 or (-3600 <= delay < -START_TOLERANCE_S and proof.get("draft")))))
               and checked < source_start
               and (at is None or instant(at) < min(start, source_start))
               and proof.get('delayed_slot') == [offer.get('team'), offer.get('opponent'), eid,
                                                  offer['start'], identity['source_start']])
    if abs(delay) > START_TOLERANCE_S and not delayed:
        return "identity_mismatch", "source start differs from the offer's start beyond the tolerance"
    if not checked < start or any(t > checked for t in seen):
        return "identity_mismatch", "proof not checked pregame or built from later observations"
    if at is not None:
        at = instant(at)
        if checked > at:
            return "identity_mismatch", "proof checked after the forecast time"
        if max_age_s is not None and (at - checked).total_seconds() > max_age_s:
            return "identity_mismatch", "proof older than its age limit"
    return None


def _rule(platform, name):
    return RULES[platform].get(name) or _r(None, UNKNOWN, "no rule recorded")


ESPN_DNP_SOURCE = "boxscore.players.statistics.athletes.didNotPlay"


def _dnp_row(sport, row):
    """The exact explicit-DNP contract of sports/new_sports/history.espn_box + store.validate (WNBA / CBB only)."""
    c = row.get("context") or {}
    return (sport in ("wnba", "cbb") and row.get("sport") == sport and row.get("source") == "espn"
            and row.get("scope") == "full_game" and row.get("stats") == {} and c.get("completed") is True
            and c.get("did_not_play") is True and c.get("participation") == "did_not_play"
            and c.get("participation_source") == ESPN_DNP_SOURCE)


def _facts(ctx):
    return {k: ctx.get(k) for k in ("pitcher_started", "pitcher_started_source", "goalie_started", "goalie_started_source")
            if k in ctx}


def _value(sport, stat, row):
    parts = MARKETS[sport][stat]
    vals = [number((row.get("stats") or {}).get(p)) for p in parts]
    return None if any(v is None for v in vals) else sum(vals)


def settle(offer, identity, side, rows, *, settled_at, participation=None, bound=False):
    """-> receipt dict (not yet stored). `rows`: event_rows(...) for the identity's event as of settled_at.
    `participation`: optional source proof, {'status': 'did_not_play', 'source', 'ref', 'observed_at'} (the player took no
    part) or, esports only, {'status': 'map_not_played', 'positions': [...], 'source', 'ref', 'observed_at'}. No history
    module records either yet; without one, nothing is voided."""
    sport, platform = offer.get("sport"), offer.get("platform")
    stat, scope, line = offer.get("stat"), offer.get("scope"), number(offer.get("line"))
    at = instant(settled_at)
    base = {"settle_version": VERSION, "sport": sport, "platform": platform, "offer_id": str(offer.get("offer_id")),
            "side": side, "line": line, "stat": stat, "scope": scope, "settled_at": at.isoformat(),
            "event_id": (identity or {}).get("event_id"), "player_id": (identity or {}).get("player_id"),
            "provider_event_id": offer.get("event_id"), "provider_player_id": offer.get("player_id"),
            "status": "pending", "outcome": None, "value": None, "reason": None, "rule": None, "rule_basis": None,
            "rule_ref": None, "rules_applied": [], "revisions": [], "participation": participation,
            "member_visible": False}

    def done(status, reason=None, rule=None, **kw):
        out = {**base, "status": status, "reason": reason, **kw}
        if rule:
            r = _rule(platform, rule)
            out.update(rule=rule, rule_basis=r["basis"], rule_ref=r["ref"])
        return out

    def by_rule(name, reason_if_unknown="rule_unverified", **kw):
        r = _rule(platform, name)
        if r["outcome"] is None:
            return done("pending", reason_if_unknown, name, **kw)
        if r["outcome"] == VOID:
            return done("void", name, name, **kw)
        return None

    if sport not in NEW_SPORTS or platform not in PLATFORMS or side not in ("over", "under") or line is None:
        return done("pending", "invalid_offer")
    if side not in (offer.get("sides") or {}):
        return done("pending", "side_not_offered")
    try:
        scoped = positions(scope)
    except ValueError:
        return done("pending", "invalid_offer")
    if (scoped is not None) != (sport in ESPORTS):
        return done("pending", "invalid_offer")
    if stat not in MARKETS.get(sport, {}):
        return done("pending", "stat_not_in_history")             # e.g. Valorant headshots: offered, never collected
    # bound (results_values): the ids were proved before the start by the research pass of this very offer and kept with the pick
    problem = None if bound else identity_problem(offer, identity)
    if problem:
        return done("pending", problem[0], identity_detail=problem[1])
    start = instant(offer["start"])
    if at <= start:
        return done("pending", "event_not_started")
    eid, pid = identity["event_id"], identity["player_id"]
    rows = [r for r in rows if r.get("sport") == sport and r.get("event_id") == eid and instant(r["known_at"]) <= at]
    mine = {r["scope"]: r for r in rows if r.get("player_id") == pid}
    if participation is not None:
        kind = participation.get("status")
        if kind not in ("did_not_play", "map_not_played") or not participation.get("source") \
                or not (start < instant(participation["observed_at"]) <= at):
            return done("pending", "invalid_participation_proof")
        if kind == "did_not_play":
            if any(not _dnp_row(sport, r) for r in mine.values()):
                return done("pending", "participation_conflict")
            return done("void", "did_not_play_proven", "did_not_play_proven")
        # A source states that scoped map(s) were never played (forfeit / series ended early).
        missing = participation.get("positions")
        if scoped is None or not isinstance(missing, (list, tuple)) or not missing or not set(missing) <= set(scoped):
            return done("pending", "invalid_participation_proof")
        if any(r.get("scope") == f"map{p}" for r in rows for p in missing):
            return done("pending", "participation_conflict")
        return by_rule("scoped_map_not_played") or done("pending", "rule_unverified", "scoped_map_not_played")
    if not rows:
        return done("pending", "no_final_for_event")
    ref_start = instant(identity.get("source_start") or offer["start"])
    if any(abs((instant(r["start"]) - ref_start).total_seconds()) > START_TOLERANCE_S for r in rows):
        return done("pending", "rule_unverified", "start_changed")

    def revs(used):
        return [{"revision": r.get("_revision"), "scope": r["scope"], "observed_at": r.get("_observed") or r.get("observed_at"),
                 "known_at": r["known_at"]} for r in used]

    applied = ["played"] + (["nhl_shots_definition"] if (sport, platform, stat) == ("nhl", "underdog", "shots_on_goal") else [])
    if scoped is None:
        row = mine.get("full_game")
        if row is None:
            return done("pending", "no_final_row")          # an absent player is never a DNP
        ctx = row.get("context") or {}
        if _dnp_row(sport, row):
            # The source's own explicit final DNP row for exactly this event and player (rows are filtered to the proof's
            # event / player and to what was known at settle time above).
            observed = row.get("_observed") or row.get("observed_at")
            proof = {"status": "did_not_play", "source": row.get("source"), "ref": ESPN_DNP_SOURCE,
                     "revision": row.get("_revision"), "observed_at": observed, "event_id": row.get("event_id"),
                     "player_id": row.get("player_id")}
            if not (start < instant(observed) <= at):
                return done("pending", "invalid_participation_proof", revisions=revs([row]))
            return done("void", "did_not_play_proven", "did_not_play_proven", revisions=revs([row]), participation=proof)
        if ctx.get("did_not_play") is True or ctx.get("participation") == "did_not_play":
            return done("pending", "participation_conflict", revisions=revs([row]))     # a DNP mark that is not the contract
        field = EXPOSURE.get(sport) or ("plate_appearances" if sport == "mlb" else None)
        if sport == "nhl" and platform == "underdog":
            # Underdog NHL clauses (official help 10361760, page text in cs2_scout_ops/logs/retention_1211/
            # source-gap-evidence/underdog-nhl-rules.txt): "A goalie who does not start will be void."; "If a player does
            # not receive any time on the ice, then all selections on that player will be void. Once the player has one
            # second of ice time, all selections are valid." Applied to Underdog NHL only; a missing start fact is pending.
            if stat in STARTER_STATS["nhl"]:
                started = ctx.get("goalie_started")
                if started is False:
                    return done("void", "nhl_goalie_not_started", "nhl_goalie_not_started", revisions=revs([row]),
                                participation_facts=_facts(ctx))
                if started is not True:
                    return done("pending", "starter_unknown", "nhl_goalie_started", revisions=revs([row]))
                applied.append("nhl_goalie_started")
            toi = number(row["stats"].get("minutes"))
            if toi is None:
                return done("pending", "stat_not_recorded", revisions=revs([row]))
            if toi <= 0:
                return done("void", "nhl_no_ice_time", "nhl_no_ice_time", revisions=revs([row]))
            applied.append("nhl_ice_time")
            field = None
        elif stat in STARTER_STATS.get(sport, ()):
            # MLB pitcher_started / NHL goalie_started facts exist, but no documented rule for this platform: recorded,
            # never applied.
            return done("pending", "rule_unverified", "pitcher_or_goalie_start_rule", revisions=revs([row]),
                        participation_facts=_facts(ctx))
        if field is not None:
            exposure = number(row["stats"].get(field))
            if exposure is None:
                return done("pending", "stat_not_recorded", revisions=revs([row]))
            if exposure <= 0:
                return done("pending", "rule_unverified", "zero_exposure_appearance", revisions=revs([row]))
        value = _value(sport, stat, row)
        if value is None:
            return done("pending", "stat_not_recorded", revisions=revs([row]))
        used = [row]
        applied.append("overtime_in_box_total")
    else:
        used = []
        team = None
        for p in scoped:
            key = f"map{p}"
            r = mine.get(key)
            others = [x for x in rows if x["scope"] == key and x.get("player_id") != pid]
            if r is None:
                if not others:
                    # The source has no row for this map. That is not proof the map was not played.
                    return done("pending", "scoped_map_absent_unproven", revisions=revs(used))
                teams = {x.get("team") for x in mine.values()} - {None}
                team = next(iter(teams)) if len(teams) == 1 else None
                mates = {x["player_id"] for x in others if team is not None and x.get("team") == team}
                if team is not None and len(mates) >= TEAM_SIZE[sport]:
                    # The source lists a full team without the player (a stand-in). Underdog's official rule would void
                    # this, but coordinator 2026-12-11: void only on an explicit source proof. Held with its own reason
                    # and the rule recorded, ready to enable once that inference is approved.
                    return done("pending", "player_absent_from_played_map", "player_missed_a_scoped_map",
                                revisions=revs(used))
                return done("pending", "no_final_row", revisions=revs(used))
            used.append(r)
        if len({(instant(r["start"]), r.get("team"), r.get("opponent")) for r in used}) != 1:
            return done("pending", "inconsistent_series_identity", revisions=revs(used))
        if sport == "valorant" and any((number(r["stats"].get("rounds")) or 0) > VALORANT_REGULATION_ROUNDS for r in used):
            hold = by_rule("valorant_overtime", revisions=revs(used))
            if hold:
                return hold
            applied.append("valorant_overtime")
        beyond = [x for x in rows if (number((x.get("context") or {}).get("map_position")) or 0) > scoped[-1]]
        if beyond:
            hold = by_rule("maps_beyond_scope_played", revisions=revs(used))
            if hold:
                return hold
            applied.append("maps_beyond_scope_played")
        applied.append("esports_scope_exact")
        vals = [_value(sport, stat, r) for r in used]
        if any(v is None for v in vals):
            return done("pending", "stat_not_recorded", revisions=revs(used))
        value = sum(vals)
    outcome = "over" if value > line else ("under" if value < line else "push")
    rules = [{"rule": n, **_rule(platform, n)} for n in applied]
    if outcome == "push":
        return done("push", "tie_on_line", "tie_on_line", outcome=outcome, value=value, revisions=revs(used),
                    rules_applied=rules)
    return done("win" if outcome == side else "loss", None, None, outcome=outcome, value=value, revisions=revs(used),
                rules_applied=rules)


def settle_from_history(root, offer, identity, side, *, settled_at, participation=None, event_reader=None):
    """settle() reading <root>/<sport>/history.db as of settled_at."""
    sport = offer.get("sport")
    rows = []
    if sport in NEW_SPORTS and identity and identity.get("resolved") and str(identity.get("event_id", "")).startswith(f"{sport}:"):
        rows = (event_reader or event_rows)(Path(root) / sport / "history.db", sport, identity["event_id"], settled_at)
    return settle(offer, identity, side, rows, settled_at=settled_at, participation=participation)


# ---------------------------------------------------------------- append-only receipts

DB_NAME = "settlement-receipts.db"


def _connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=5)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=5000")
    con.execute("CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, offer_key TEXT NOT NULL, seq INTEGER NOT NULL,"
                " supersedes TEXT, settled_at TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL)")
    con.execute("CREATE INDEX IF NOT EXISTS receipt_latest ON receipts(offer_key, seq DESC)")
    con.execute("CREATE TRIGGER IF NOT EXISTS receipts_no_update BEFORE UPDATE ON receipts"
                " BEGIN SELECT RAISE(ABORT, 'settlement receipts are append-only'); END")
    con.execute("CREATE TRIGGER IF NOT EXISTS receipts_no_delete BEFORE DELETE ON receipts"
                " BEGIN SELECT RAISE(ABORT, 'settlement receipts are append-only'); END")
    return con


def offer_key(receipt):
    return "|".join(str(receipt[k]) for k in ("sport", "platform", "offer_id", "side", "line"))


def _material(r):
    return (r["status"], r["outcome"], r["value"], r["reason"], r["rule"],
            tuple(sorted((x["scope"], x["revision"], x["observed_at"]) for x in r["revisions"])))


def record(path, receipt, *, _connection=None):
    """Append one receipt. -> 'inserted' | 'correction' | 'unchanged' | 'kept'.
    unchanged: same outcome from the same revisions. kept: a pending read after a decided receipt is never a correction
    (sports/settlement.record convention). correction: a new receipt naming the previous one in `supersedes`."""
    if receipt.get("settle_version") != VERSION:
        raise ValueError("not a new-sports settlement receipt")
    from contextlib import nullcontext
    key = offer_key(receipt)
    # A worker may lend its one path-bound handle. Each side still commits
    # separately, including every late correction and supersedes link.
    with (closing(_connect(path)) if _connection is None else nullcontext(_connection)) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            prev = con.execute("SELECT id,seq,status,payload FROM receipts WHERE offer_key=? ORDER BY seq DESC LIMIT 1",
                               (key,)).fetchone()
            # read-through (receipt_archive, ns-archive-1): the previous receipt may sit in a sealed segment
            archived = receipt_archive.latest_archived_receipt(con, path, key)
            if archived is not None and (prev is None or archived[1] > prev[1]):
                prev = archived
            if prev is not None:
                old = json.loads(prev[3])
                if instant(old["settled_at"]) > instant(receipt["settled_at"]):
                    raise ValueError("cannot append a backdated settlement receipt")
                if prev[2] in DECIDED and receipt["status"] == "pending":
                    con.rollback()
                    return "kept"
                if _material(old) == _material(receipt):
                    con.rollback()
                    return "unchanged"
            body = {**receipt, "offer_key": key, "supersedes": prev[0] if prev else None,
                    "seq": (prev[1] + 1) if prev else 1}
            payload = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
            rid = "nsr-" + hashlib.sha256(payload.encode()).hexdigest()[:32]
            con.execute("INSERT INTO receipts VALUES(?,?,?,?,?,?,?)",
                        (rid, key, body["seq"], body["supersedes"], receipt["settled_at"], receipt["status"], payload))
            con.commit()
            return "correction" if prev else "inserted"
        except Exception:
            con.rollback()
            raise


def history_of(path, receipt_or_key):
    """Every receipt of one offered side, oldest first (read only)."""
    key = receipt_or_key if isinstance(receipt_or_key, str) else offer_key(receipt_or_key)
    return receipt_archive.settlement_history(path, key)      # live + sealed segments, one live read snapshot


def default_path():
    from ..config import DATA_DIR
    return DATA_DIR / "new_sports" / DB_NAME
