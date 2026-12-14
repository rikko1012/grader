"""Lower-tour tennis results when an app lists the draw at a different time.

Only a historical series. No candidate from this module can resolve an event
for forecasting, classification, re-pricing or settlement.
"""
import os
import re
from datetime import timedelta

from .contracts import parse_utc
from . import expansion_history as history

ATTEST = ("platform", "event_id", "player_id", "player", "opponent", "start", "stat", "scope")
SUPPORT = {"full_game": frozenset({"games_won", "sets_won", "games_played", "sets_played", "tie_breakers_played"}),
           "set1": frozenset({"games_won", "games_played", "tie_breakers_played"})}


def enabled():
    return os.getenv("SPORTS_TENNIS_SCHEDULE_HISTORY_1213", "1") == "1"


def time_changed(offer, facts):
    if (not enabled() or offer.get("sport") != "tennis" or facts.get("doubles")
            or (facts.get("identity") or {}).get("competition") not in ("atp_challenger", "wta125")):
        return False
    start = (facts.get("event") or {}).get("start")
    if not start:
        return False
    try:
        return abs(parse_utc(start) - parse_utc(offer["start"])) > timedelta(hours=2)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return True


def conflict(offer, facts):
    """Same exclusion before fitting, reusing or displaying a forecast.

    A history-only record cannot restore a saved grade, even if the
    display of that history is later disabled.
    """
    if offer.get("sport") == "tennis" and ("current_draw_link" in facts or facts.get("draw_withdrawn")):
        from .tennis_draw_links import conflicting
        if conflicting(offer, facts):
            return True
    return offer.get("sport") == "tennis" and (
        facts.get("schedule_history") is not None or time_changed(offer, facts)
    )


def _tour(o, m):
    group = history.tour_label(o.get("competition"))
    key = m["competition"]
    name = m.get("name") or ""
    if key == "atp_challenger":
        tour, part = "atp", "ATP Challenger "
    elif key == "wta125":
        tour, part = "wta", "WTA 125K "
        name = name.removesuffix(" Challenger")
    else:
        return False
    return bool(o.get("tour") == tour and group.startswith(part)
                and history.normalized(name)
                and history.normalized(name) == history.normalized(group[len(part):]))


def _pair(o):
    return [history.normalized(history.book_name(o.get(k))) for k in ("player", "opponent")]


def _id_matches(o, m):
    # Respect the same per-provider, per-athlete aliases as the strict resolver.
    # A time conflict cannot prove a fuzzy name, a particular draw or a matchup.
    tour = "atp" if m.get("competition") == "atp_challenger" else "wta"
    prefix = tour + ":365scores:" + m["competition"] + ":"
    if not re.fullmatch(re.escape(prefix) + r"[0-9]+:[0-9]+", m["event_id"]):
        return
    ps = m.get("participants") or []
    if len(ps) != 2 or ps[0]["id"] == ps[1]["id"] or not all(
            re.fullmatch(tour + r":player:365scores:[0-9]+", p["id"]) for p in ps):
        return
    me, rival = _pair(o)
    if not me or not rival or me == rival:
        return
    names = [history._pair_names_1213(o, m, p, me) for p in ps]
    ids = [i for i in range(2) if me in names[i] and rival in names[1-i]
           and me not in names[1-i] and rival not in names[i]]
    if len(ids) == 1:
        return ps[ids[0]]["id"]


class _Draw:
    def __init__(self, offers, matches, now):
        self.now = parse_utc(now)
        self.before = self.now.replace(second=0, microsecond=0).isoformat().replace("+00:00", "Z")
        self.matches = [m for m in matches if isinstance(m, dict) and m.get("competition") in ("atp_challenger", "wta125")]
        self.ready = len(self.matches) <= 600
        self.other = {}
        for o in offers:
            if (isinstance(o, dict) and o.get("sport") == "tennis" and o.get("platform") == "underdog"
                    and o.get("variant") == "balanced" and all(isinstance(o.get(k), str) and o[k] for k in ATTEST)):
                self.other.setdefault(tuple(_pair(o)), {})[tuple(o.get(k) for k in ATTEST)] = o
        self.memo = {}

    def candidate(self, o):
        if (not self.ready or not enabled() or o.get("sport") != "tennis" or o.get("stat") not in SUPPORT.get(o.get("scope"), ())
                or not o.get("opponent") or not o.get("player")
                or (o.get("platform"), o.get("variant")) not in {("underdog", "balanced"), ("prizepicks", "standard")}):
            return
        platform = o["platform"]
        if not all(isinstance(o.get(k), str) and o[k].startswith("tennis:" + platform + ":") for k in ("player_id", "event_id")):
            return
        when = parse_utc(o["start"])
        if when <= self.now:
            return
        memo_key = tuple(o.get(k) for k in (*ATTEST[:-2], "competition", "tour", "competition_code"))
        if memo_key not in self.memo:
            self.memo[memo_key] = self._find(o, when)
        return self.memo[memo_key]

    def _find(self, o, when):
        candidates = []
        for m in self.matches:
            if not m.get("start") or not history.pinned(o, m["competition"]):
                continue
            start = parse_utc(m["start"])
            if abs(when - start) > timedelta(hours=26):
                continue
            pid = _id_matches(o, m)
            if pid:
                candidates.append((m, pid, start))
        if len(candidates) != 1:
            return
        m, pid, start = candidates[0]
        if m.get("status") != "scheduled" or start <= self.now or abs(when - start) <= timedelta(hours=2):
            return
        if o["platform"] == "underdog":
            if not _tour(o, m):
                return
        else:
            # A PrizePicks line with no tour also requires another current app
            # matching the same athlete, rival, tournament and official time.
            if o.get("tour") or not any(
                _tour(u, m) and _id_matches(u, m) == pid
                and parse_utc(u["start"]) > self.now and abs(parse_utc(u["start"]) - start) <= timedelta(hours=2)
                and history.resolve(u, self.matches) == dict(event_id=m["event_id"], competition=m["competition"], player_id=pid)
                for u in self.other.get(tuple(_pair(o)), {}).values()
            ):
                return
        return dict(competition=m["competition"], player_id=pid, draw=m["event_id"], schedule=m["start"])

    def research(self, offer, target, path, catalog, old):
        sig = history._file_signature(path)
        bound = {k: offer[k] for k in ATTEST}
        source = [target["draw"], target["player_id"], target["schedule"], str(sig)]
        if isinstance(old, dict) and old.get("source") == source and old.get("bound") == bound:
            if 0 <= (self.now - parse_utc(old["as_of"])).total_seconds() < 600:
                return old
        games = history.history_games(str(path), sig, target["player_id"], offer["stat"], offer["scope"], self.before)
        verified = []
        for g in games:
            if (g["event_id"] == target["draw"] or parse_utc(g["date"]) >= parse_utc(self.before)
                    or parse_utc(g["known_at"]) > parse_utc(self.before)):
                continue
            p = catalog.get(g["event_id"], {}).get("participants") or []
            names = [v["name"] for v in p if v["id"] != target["player_id"]]
            verified.append(dict(g, opponent=names[0] if len(p) == 2 and len(names) == 1 else ""))
        if verified:
            return dict(bound=bound, source=source, as_of=self.before, schedule=target["schedule"], games=verified[:20])


def players(offers, matches, now):
    return _Draw(offers, matches, now)
