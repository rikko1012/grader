"""Extra identity evidence for scheduled singles. Never move a lock.

Only a background research pass may build these links. Replay and settlement
retain the regular two-hour event check and 30-minute split-store guard.
No aliases based on first initial, surname, suffix, similarity or rankings.
"""
from collections import defaultdict
from datetime import timedelta
import os

from . import expansion_history as h
from .contracts import parse_utc

# Checked book id -> 365Scores id, complete listed name and source spelling.
# Both players, exact clock, level and event series must agree as well.
ATP = {
    "e2f6dab0-e8af-4602-a3fc-ee0ccd1fe77a": ("90142", "James van Herzeele", "James Van Herzeele"),
    "4a4c4212-edb6-4e0b-ab30-b01124fcfc99": ("80912", "Spencer Johnson", "Spencer Johnson"),
    "fd869b87-cb04-45b3-b0d5-932c24723487": ("74568", "M Rifqi Fitriadi", "M Rifki Fitriadi"),
    "267d886e-527c-44e0-98ab-eae0c719371e": ("76953", "Daniil Sarksian", "Sarksian D."),
    "7c8e35c4-d446-4e72-83c7-09258303fe9c": ("74152", "Gabriel Schenekenberg", "Schenekenberg G."),
    "b8fee9f3-09a8-4118-ae47-8a5e10518145": ("69420", "Ignacio Carou", "Ignacio Carou"),
    "832373e5-bfc2-4d41-872c-a97d26f5ce3f": ("74967", "Joao Goncalves", "Joao Vitor Goncalves Ceolin"),
}
DRAWS = {
    "7862": ("Nonthaburi", "ATP Challenger Nonthaburi 4",
             {"74568": ("76953", "Sarksian D.", "Daniil Sarksian"),
              "76953": ("74568", "M Rifki Fitriadi", "M Rifqi Fitriadi"),
              "90142": ("74568", "M Rifki Fitriadi", "M Rifqi Fitriadi"),
              "80912": ("25644", "Seong Chan Hong", "Seongchan Hong")}),
    "9183": ("Blumenau", "ATP Challenger Blumenau",
             {"74152": ("69420", "Ignacio Carou", "Ignacio Carou"),
              "69420": ("74152", "Schenekenberg G.", "Gabriel Schenekenberg"),
              "74967": ("93335", "Tsz Fu Wong", "Tsz Fu Wong")}),
}


# Verified Limoges singles identifiers. Match full names, both 365Scores
# participants and an active, explicitly labelled second app on the same
# start. Keep these spellings out of the historical and settlement resolver.
_LIMOGES = {
    "Vendula Valdmannova": ("297611", "229fb5ce-3126-4736-8b82-bbe7c43be038",
                            "77631", "Vendula Valdmannova"),
    "Tina Nadine Smith": ("234854", "67e4d2b6-b7ef-4118-bd72-e2e09435e629",
                           "75154", "Tina Smith"),
}


def enabled():
    return os.getenv("SCOUT_TENNIS_CURRENT_DRAW", "1") == "1"


def _tour_link(offer, event):
    if (not h.tennis_names_1213() or offer.get("tour") != "atp" or event.get("competition") != "atp_challenger"
            or not h.pinned(offer, "atp_challenger")):
        return
    uid = offer["player_id"].removeprefix("tennis:underdog:")
    if uid not in ATP:
        return
    pid, name, spelling = ATP[uid]
    parts = event["event_id"].split(":")
    if (parts[:3] != ["atp","365scores","atp_challenger"] or len(parts) != 5
            or not parts[4].isdigit() or parts[3] not in DRAWS):
        return
    site, group, opponents = DRAWS[parts[3]]
    if (event.get("name") != site or h.tour_label(offer.get("competition")) != group
            or pid not in opponents or offer.get("player") != name):
        return
    oid, other, rival = opponents[pid]
    prefix = "atp:player:365scores:"
    wanted = {(prefix+pid, spelling), (prefix+oid, other)}
    actual = {(v["id"], v["name"]) for v in event["participants"]}
    if len(event["participants"]) == 2 and actual == wanted and offer.get("opponent") == rival:
        return dict(player_id=prefix+pid, event_id=event["event_id"], competition="atp_challenger")


def context(o):
    return [o.get(k) for k in ("player", "opponent", "tour", "competition", "competition_code", "start")]


def conflicting(offer, fact):
    """Reject a previously selected alternate draw on a changed schedule or rollback."""
    if fact.get("draw_withdrawn"):
        return True
    if "current_draw_link" not in fact:
        return False
    event = fact.get("event") or {}
    return (not enabled() or fact["current_draw_link"] != context(offer)
            or event.get("status") != "scheduled" or event.get("start") != offer.get("start")
            or (not h.tennis_names_1213() and (offer.get("platform") == "underdog"
                or (offer.get("player") in _LIMOGES and offer.get("opponent") in _LIMOGES))))


def _recent(o, now):
    b = o["platform"]
    return (o["sport"] == "tennis" and (b, o["variant"]) in (("underdog","balanced"), ("prizepicks","standard"))
            and all(o[k].startswith("tennis:"+b+":") and o[k].count(":") == 2 and o[k].split(":")[-1] for k in ("event_id","player_id"))
            and o.get("opponent") and o["player"] != o["opponent"]
            and 0 <= (now-parse_utc(o["observed_at"])).total_seconds() <= 300
            and now < parse_utc(o["start"]))


class Links:
    """Confirm the lower draw independently. A second book is for identity only."""

    def __init__(self, offers, matches, at):
        self.now = parse_utc(at)
        self.events = defaultdict(list)
        self.appearances = defaultdict(list)
        self.labels = defaultdict(dict)
        self.matches = matches
        for event in matches:
            try:
                if event.get("competition") in ("atp_challenger","wta125"):
                    when = parse_utc(event["start"])
                    self.events[when].append(event)
                    for p in event["participants"]:
                        self.appearances[p["id"]].append(when)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        for o in offers:
            try:
                if (o.get("platform") == "underdog" and o.get("tour") == "wta" and _recent(o,self.now)
                        and h.tour_label(o.get("competition")) == "WTA 125K Limoges"):
                    pair = o["player"], o["opponent"]
                    self.labels[pair][(o["event_id"], o["player_id"], o["start"])] = o
            except (AttributeError, KeyError, TypeError, ValueError):
                continue

    def _confirmed_names(self, o, other, m):
        if (not h.tennis_names_1213() or o.get("competition")
                or {o["player"], o["opponent"]} != set(_LIMOGES)
                or parse_utc(other["start"]) != parse_utc(o["start"])):
            return
        prize, ud, pid, _ = _LIMOGES[o["player"]]
        prefix = "wta:player:365scores:"
        if (o["player_id"] != "tennis:prizepicks:" + prize
                or other["player_id"] != "tennis:underdog:" + ud
                or len(m["participants"]) != 2
                or {(p["id"], p["name"]) for p in m["participants"]}
                != {(prefix + k, name) for _, _, k, name in _LIMOGES.values()}):
            return
        identity = dict(event_id=m["event_id"], player_id=prefix + pid, competition="wta125")
        if h.resolve(other, self.matches) != identity:
            return
        # An additional named draw inside the normal join window, even a
        # cancelled one, makes an unlabelled PrizePicks identity ambiguous.
        if any(h.resolve(o, [z]) for z in self.matches if z is not m):
            return
        return identity

    def _limoges(self, o, m):
        # The unlabelled PP offer has two candidates with different clocks.
        # Require the independently labelled draw, exact pair and matching time.
        if (o.get("tour") is not None or "tour" not in o or m.get("competition") != "wta125"
                or m.get("name") != "Limoges Challenger" or not h.pinned(o, "wta125")
                or not m["event_id"].startswith("wta:365scores:wta125:6192:")
                or not m["event_id"].split(":")[-1].isdigit()
                or len({p["id"] for p in m["participants"]}) != 2
                or not all(p["id"].startswith("wta:player:365scores:") and p["id"].split(":")[-1].isdigit()
                           for p in m["participants"])):
            return
        evidence = self.labels.get((o["player"], o["opponent"]), {})
        if len(evidence) != 1:
            return
        other = next(iter(evidence.values()))
        if {o["player"], o["opponent"]} == set(_LIMOGES):
            return self._confirmed_names(o, other, m)
        if (parse_utc(other["start"]) != parse_utc(o["start"]) or len(m["participants"]) != 2
                or {z["name"] for z in m["participants"]} != {o["player"], o["opponent"]}):
            return
        a = h.resolve(o, [m])
        if not a or h.resolve(other, self.matches) != a:
            return
        # Only this dual listing with the ESPN tournament can be disambiguated.
        # Never use a second book to revive a cancelled or already started listing.
        rivals = []
        for z in self.matches:
            if z is m or not z.get("start"):
                continue
            if abs(parse_utc(z["start"]) - parse_utc(m["start"])) > timedelta(hours=2):
                continue
            if h.resolve(o, [z]):
                rivals.append(z)
        if len(rivals) != 1:
            return
        alt = rivals[0]
        if (alt.get("competition") != "wta" or alt.get("name") != "Open BLS de Limoges"
                or not alt["event_id"].startswith("wta:espn:wta:504-2026:")
                or alt.get("status") != "scheduled" or parse_utc(alt["start"]) <= parse_utc(m["start"])
                or {p["name"] for p in alt["participants"]} != {o["player"], o["opponent"]}):
            return
        return a

    def resolve(self, o):
        try:
            if not _recent(o,self.now):
                return
            when = parse_utc(o["start"])
            select = self._limoges if o["platform"] == "prizepicks" else _tour_link
            candidates = [(r, e) for e in self.events.get(when, ()) if e.get("status") == "scheduled"
                          and (r := select(o,e))]
            if len(candidates) == 1:
                # Even an exact clock is insufficient if the source lists the
                # same entrant twice in the admissible time window.
                identity, event = candidates[0]
                if all(sum(abs(ts-when) <= timedelta(hours=2) for ts in self.appearances[p["id"]]) == 1
                       for p in event["participants"]):
                    return identity
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            return

    def lookup(self, offer, member):
        # Siblings can differ by price and variant only. Do not borrow about
        # a different athlete, event time or entrant under the same key.
        if not isinstance(member, dict) or any(
                offer.get(k) != member.get(k) for k in
                ("sport","platform","event_id","player_id","start","player","opponent","scope",
                 "stat","competition","competition_code","tour")):
            return
        return self.resolve(member)


def checked(offers, matches, at):
    if enabled() and matches:
        try:
            return Links(offers, matches, at)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            pass
    return None


def recheck(prior, unique, members, links):
    """An earlier lower-draw proof cannot keep itself alive after a feed changes."""
    return {k:v for k,v in prior.items() if not v.get("current_draw_link") or
            (links and k in unique and v.get("identity") and not conflicting(unique[k], v) and
             links.lookup(unique[k], members.get(k)) == v["identity"])}
