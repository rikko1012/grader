"""Preserve exact first-half evidence already on the bounded research page."""
import json
import os

from offer_contracts import expansion_context, soccer_first_half as log
from . import store
from .contracts import StatObservation, parse_utc
from .expansion_final_stats import FIRST

FILE = "starter-halves-v1.json"
LIMIT = 128000
MAX_GAMES = 128
BAD = (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, RecursionError)


def read(folder):
    """One small display file per competition. No journal, forecast or network access."""
    if log.enabled():
        try:
            with (folder / FILE).open("rb") as f:
                raw = f.read(LIMIT + 1)
            if len(raw) <= LIMIT:
                doc = json.loads(raw)
                if isinstance(doc, dict) and len(doc) <= MAX_GAMES:
                    return doc
        except BAD + (OSError,):
            pass
    return {}


def capture(folder, summary, match, observed, records):
    """Called only for an inspected and committed ESPN final. Keep both
    scoring and scoreless starts, including players with no saved forecast.
    A later catalog stamp invalidates the earlier proof on any failed read.
    """
    if not log.enabled():
        return
    from .expansion_history import atomic_json
    from .soccer_period_results import first_half
    try:
        event = match["event_id"]
        checked = match["summary_checked_at"]
        if (folder.name != match["competition"] or match["summary_status"] != "final"
                or not parse_utc(match["start"]) < parse_utc(observed) <= parse_utc(checked)):
            return
        halves = first_half(summary, match)
        (game,) = summary["header"]["competitions"]
        scores = {"soccer:team:espn:" + str(t["id"]): int(t["score"]) for t in game["competitors"]}
        if len(halves) != 22 or scores != match["scores"]:
            return
        rows = {}
        for r in records:
            if not isinstance(r, StatObservation) or r.stat != "goals" or r.participant_id not in halves:
                continue
            pid = r.participant_id.split(":")[-1]
            if (pid in rows or r.event_id != event or r.league != "soccer"
                    or r.source != "espn" or r.source_ref != event.split(":")[-2]
                    or r.participant_type != "player" or r.scope != "regulation" or r.includes_overtime != "no"
                    or r.unit != "count" or r.final is not True or r.participation != "played"
                    or not r.known_at == r.observed_at == observed or r.validate()
                    or not log._count(r.value) or halves[r.participant_id] > r.value):
                return
            rows[pid] = [halves[r.participant_id], r.value]
        if len(rows) != 22:
            return
        doc = read(folder)
        doc[event] = [match["start"], observed, checked, rows]
        latest = sorted(doc, key=lambda k: parse_utc(doc[k][0]), reverse=True)[:MAX_GAMES]
        out = {k:doc[k] for k in latest}
        if len(json.dumps(out, separators=(",", ":"), allow_nan=False)) <= LIMIT:
            atomic_json(folder / FILE, out)
    except BAD:
        return


def _archived(game, player, past, archive, checked):
    """Exact identity, same catalog revision and same ESPN observation as the regulation row."""
    try:
        start, observed, stamp, players = archive[game["event_id"]]
        value, total = players[player.split(":")[-1]]
        if (game["source"] == "espn" and game["sources"] == "espn:goals" and game.get("opponent")
                and len(players) == 22 and start == game["date"] and stamp == past["summary_checked_at"]
                and past["summary_status"] == "final" and observed == game["known_at"]
                and parse_utc(start) < parse_utc(observed) <= parse_utc(stamp) <= parse_utc(checked)
                and log._count(value) and log._count(total) and value <= total == game["value"]):
            return value
    except BAD:
        pass


def collect(offer, entry, page, catalog, archive=None):
    """No additional query. A partial player page cannot supply proof."""
    if not page or not log.enabled() or (FIRST not in page and not archive):
        return
    try:
        identity = entry["identity"]
        player = identity["player_id"]
        evidence = {}
        for row in page.get(FIRST, ()):
            obs = store._rec(row)
            if obs.event_id in evidence:
                return
            evidence[obs.event_id] = obs
        rows = []
        for game in entry["model_games"]:
            eid = game["event_id"]
            observed = evidence.get(eid)
            past = catalog.get(eid)
            if not past or game.get("competition"):
                continue
            if (past.get("status") != "final" or past.get("event_id") != eid or past.get("start") != game["date"]
                    or past.get("competition") != identity["competition"]):
                continue
            value = _archived(game, player, past, archive, entry["checked_at"]) if archive else None
            if not observed:
                if value is not None:
                    rows.append([eid, game["known_at"], value])
                continue
            if ((value is not None and observed.value != value) or observed.source != "espn"
                    or observed.league != "soccer" or observed.source_ref != eid.split(":")[-2]
                    or observed.participant_type != "player" or observed.participant_id != player
                    or observed.scope != "first_half" or observed.includes_overtime != "no"
                    or observed.stat != FIRST or observed.unit != "count" or observed.final is not True
                    or observed.participation != "played" or observed.observed_at != observed.known_at
                    or observed.known_at != game["known_at"] or not game.get("opponent")):
                continue
            rows.append([eid, observed.known_at, observed.value])
        if rows:
            return dict(binding=expansion_context.binding(offer), identity=identity, at=entry["checked_at"],
                        stat=FIRST, scope="first_half", source="espn", rows=rows)
    except (KeyError, AttributeError, ValueError, TypeError, IndexError, OverflowError):
        return


def restore(root, offers, players, active, catalogs, proofs, now):
    """Rejoin a checked regulation row to a subsequently verified start.

    The canonical store keeps the first sighting of identical goal totals.
    The starter archive records when the full two-half box was verified.
    Match both receipts on every pass, even if the player read was deferred.
    This is display evidence only. Never refresh a price, grade or model clock.
    """
    if not log.enabled() or os.getenv("SCOUT_SOCCER_STARTER_RECHECK", "1") != "1":
        return
    from .expansion import COMPETITIONS
    pages = {}
    for key in sorted(active & players.keys() & offers.keys()):
        if len(proofs) >= 128:
            break
        try:
            item, offer = players[key], offers[key]
            if (key in proofs or item.get("component_model") != "first_half_goals"
                    or item.get("stats_complete") is False or item.get("error") or item.get("games")
                    or not item.get("model_games") or len(item["model_games"]) > 20
                    or not expansion_context.matches(offer, item)
                    or not 0 <= now - parse_utc(item["checked_at"]).timestamp() < 86400):
                continue
            identity = item["identity"]
            comp = identity["competition"]
            if COMPETITIONS.get(comp, (None,))[0] != "soccer":
                continue
            if comp not in pages:
                if len(pages) >= 4:
                    continue
                pages[comp] = ({}, {})
                folder = root / comp
                archive = read(folder)
                if not archive:
                    continue
                catalog = catalogs.get(comp)
                if catalog is None:
                    # At most one additional bounded catalog read on a
                    # deadline pass. Do not query the player DB or any API.
                    if len(pages) != 1:
                        continue
                    with (folder / "matches.json").open("rb") as stream:
                        raw = stream.read(5_000_001)
                    if len(raw) > 5_000_000:
                        continue
                    catalog = json.loads(raw)
                pages[comp] = archive, catalog
            archive, catalog = pages[comp]
            if not archive:
                continue
            rows = []
            for game in item["model_games"]:
                event = game["event_id"]
                if event not in archive:
                    continue
                past = catalog.get(event) or {}
                if (past.get("status") != "final" or past.get("summary_status") != "final"
                        or past.get("event_id") != event or past.get("competition") != comp
                        or past.get("start") != game["date"]):
                    continue
                start, observed, checked, people = archive[event]
                pair = people.get(identity["player_id"].split(":")[-1])
                if not pair or len(people) != 22 or start != game["date"] or checked != past.get("summary_checked_at"):
                    continue
                value, total = pair
                if (log._count(value) and log._count(total) and value <= total == game["value"]
                        and parse_utc(game["known_at"]) <= parse_utc(observed) <= parse_utc(checked)
                        and parse_utc(checked).timestamp() <= now):
                    rows.append([event, game["known_at"], value, observed, checked, total])
            if rows:
                proof = dict(binding=item["fixture_binding"], identity=identity, at=item["checked_at"],
                             stat=FIRST, scope="first_half", source="espn", rows=rows)
                if log.games(offer, item, proof, now):
                    proofs[key] = proof
        except BAD + (OSError,):
            continue


def append(doc, players, offers, proofs, now, limit):
    """The normal publication, events and forecast inputs have priority."""
    if not proofs or not log.enabled():
        return
    available = min(128000, limit - 1024 - len(json.dumps(doc, separators=(",", ":"))))
    out = {}
    for k in sorted(proofs.keys() & offers.keys() & players.keys()):
        if not log.games(offers[k], players[k], proofs[k], now):
            continue
        size = len(json.dumps({k: proofs[k]}, separators=(",", ":")))
        if size > available:
            break
        available -= size
        out[k] = proofs[k]
    if out:
        doc["soccer_first_half"] = out
