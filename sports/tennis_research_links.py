"""Small index of previously confirmed tennis provider IDs, for game logs only.

The existing research worker sees the pre-match join. Retain just its identity
fields, then require two different completed draws in the canonical catalog
before reusing an athlete on a later, unlinked line. Never resolve a future
event or read a model, a quote price, or a member record via this index.
"""
import json
import os
import time
from collections import defaultdict

from offer_contracts import tennis_player_log as log

_LIMIT = 4_000_000
_MAX_ROWS = 10000
_FIELDS = ("provider", "athlete", "name", "rival", "rival_id", "event", "match", "seen", "listed", "start")
_VERSION = "tour-id-2"


def _same_match(link, m):
    """Both full names, both IDs, the competition, time and the opponent."""
    if not m:
        return False
    who = link["athlete"]
    tour = who[:3]
    people = m.get("participants") or []
    return (m.get("competition") == tour and link["match"] == m.get("event_id")
            and link["start"] == m.get("start") and len(people) == 2
            and not (m.get("is_double") or m.get("doubles") or m.get("canceled"))
            and {(p["id"], p["name"]) for p in people} ==
            {(who, link["name"]), (link["rival_id"], link["rival"])})


def _evidence(o, identity, match, now):
    if not log.singles(o) or not identity or not match:
        return
    pid, eid, tour = identity["player_id"], identity["event_id"], identity["competition"]
    if (not log.on_tour(o, tour)
            or not log._TOUR_PLAYER.fullmatch(pid) or not pid.startswith(tour + ":")
            or not log.tour_event(eid, tour)
            or not 0 <= now - log._stamp(o["observed_at"]) < 300):
        return
    here, there = log._stamp(o["start"]), log._stamp(match["start"])
    if not now < min(here, there) or abs(here - there) > 7200:
        return
    rivals = [p["id"] for p in match["participants"] if p["id"] != pid]
    if len(rivals) != 1:
        return
    link = dict(provider=o["player_id"], athlete=pid, name=o["player"], rival=o["opponent"], rival_id=rivals[0],
                event=o["event_id"], match=eid, seen=o["observed_at"], listed=o["start"], start=match["start"])
    if (match.get("status") == "scheduled" and match.get("source_status") in (None, "STATUS_SCHEDULED")
            and (not match.get("known_at") or log._stamp(match["known_at"]) <= now)
            and log.valid_link(link) and _same_match(link, match)):
        return link


class Registry:
    """An atomic, bounded cache. A failed or partial read cannot establish an ID."""

    def __init__(self, root, now, deadline):
        self.path = root / "tour-id-index.json"
        self.now, self.deadline = now, deadline
        self.links = defaultdict(dict)
        self.count = 0
        self.blocked = set()
        self.owners = {}
        self.dirty = self.good = False
        if os.getenv("SPORTS_TOUR_LOG_LINKS", "1") != "1" or time.monotonic() >= deadline:
            return
        try:
            if self.path.exists():
                if self.path.stat().st_size > _LIMIT:
                    return
                with self.path.open("rb") as f:
                    data = f.read(_LIMIT + 1)
                if len(data) > _LIMIT:
                    return
                raw = json.loads(data)
                if (raw.get("version") != _VERSION or not isinstance(raw.get("links"), list)
                        or len(raw["links"]) > _MAX_ROWS):
                    return
                for row in raw["links"]:
                    if (not isinstance(row, list) or len(row) != len(_FIELDS)
                            or any(not isinstance(v, str) or not v for v in row) or time.monotonic() >= deadline):
                        return
                    v = dict(zip(_FIELDS, row))
                    if not log.valid_link(v) or log._stamp(v["seen"]) > self.now:
                        return
                    if self.now - log._stamp(v["start"]) > log.MAX_AGE:
                        self.dirty = True  # research index only, no results or receipts here
                        continue
                    self._remember(v)
            self.good = time.monotonic() < deadline
        except (OSError, ValueError, AttributeError, TypeError, OverflowError, IndexError, RecursionError):
            return

    def _remember(self, v):
        # Different identities are retained as conflicts. A correction to a
        # scheduled start for the same pair only replaces that observation.
        key = tuple(v[k] for k in ("event", "match", "name", "rival", "rival_id", "athlete"))
        records = self.links[v["provider"]]
        owner = self.owners.setdefault((v["provider"].split(":")[1], v["athlete"]), v["provider"])
        if owner != v["provider"]:
            self.blocked.update((owner, v["provider"]))
        old = records.get(key)
        if old and (old["listed"] == v["listed"] and old["start"] == v["start"]
                    or log._stamp(old["seen"]) >= log._stamp(v["seen"])):
            return False
        if not old:
            if self.count >= _MAX_ROWS:
                self.good = False
                return False
            self.count += 1
        records[key] = v
        return True

    def observe(self, members, facts, matches, offers=()):
        if not self.good:
            return
        index, names, pairs = {}, {}, {}
        for m in matches:
            if time.monotonic() >= self.deadline:
                self.good = False
                return
            if isinstance(m, dict) and isinstance(m.get("event_id"), str):
                mid = m["event_id"]
                index[mid] = m if mid not in index else None
        for o in offers:
            if time.monotonic() >= self.deadline:
                self.good = False
                return
            provider = o.get("player_id")
            pair = (provider, o.get("event_id"))
            fixture = o.get("player"), o.get("opponent"), o.get("start"), o.get("tour")
            person = o.get("player"), o.get("tour")
            if names.setdefault(provider, person) != person or pairs.setdefault(pair, fixture) != fixture:
                self.blocked.add(provider)
        for k, o in members.items():
            if time.monotonic() >= self.deadline:
                self.good = False
                return
            f = facts.get(k) or {}
            identity = f.get("identity")
            if (not identity or o.get("player_id") in self.blocked
                    or f.get("doubles") or f.get("draw_withdrawn") or f.get("error")
                    or f.get("current_draw_link") or f.get("schedule_history") or f.get("ingest_ramp")
                    or f.get("scope") != o.get("scope") or f.get("stats_complete") is False):
                continue
            try:
                match = index.get(identity["event_id"])
                event = f.get("event") or {}
                if (not match or not 0 <= self.now - log._stamp(f["checked_at"]) < 300
                        or not f.get("fixture_binding") or f["fixture_binding"] != log.expansion_context.binding(o)
                        or any(event.get(i) != match.get(i) for i in ("event_id", "start", "status"))):
                    continue
                link = _evidence(o, identity, match, self.now)
                if not link:
                    continue
                if self._remember(link):
                    self.dirty = True
            except (OSError, ValueError, AttributeError, TypeError, KeyError, IndexError, OverflowError):
                continue

    def proofs(self, o):
        if (not self.good or time.monotonic() >= self.deadline or not log.singles(o)
                or o["player_id"] in self.blocked):
            return ()
        links = self.links.get(o["player_id"], {}).values()
        if (len(links) < 2 or len(links) > 256 or len({(v["name"], v["athlete"]) for v in links}) != 1
                or len({v["event"] for v in links}) != len(links)
                or len({v["match"] for v in links}) != len(links)):
            return ()
        if any(v["event"] == o["event_id"] for v in links):
            return ()
        return [v for v in links if v["name"] == o["player"] and log.on_tour(o, v["athlete"][:3])
                and 0 < self.now - log._stamp(v["start"]) <= log.MAX_AGE]

    def save(self):
        if not self.good or not self.dirty or time.monotonic() >= self.deadline:
            return
        from .expansion_history import atomic_json
        body = dict(version=_VERSION, links=[[v[k] for k in _FIELDS] for links in self.links.values() for v in links.values()])
        if len(json.dumps(body, separators=(",", ":")).encode()) > _LIMIT:
            self.good = False
            return
        if time.monotonic() < self.deadline:
            try:
                atomic_json(self.path, body)
                self.dirty = False
            except OSError:
                self.good = False


def confirmed(o, evidence, catalog, now, finals):
    if not evidence:
        return
    results = {g["event_id"]: g for g in finals}
    if len(results) != len(finals) or len({(v["provider"], v["athlete"], v["name"]) for v in evidence}) != 1:
        return
    good = []
    for v in sorted(evidence, key=lambda x: log._stamp(x["start"]), reverse=True):
        m = catalog.get(v["match"])
        g = results.get(v["match"])
        if (not g or not m or m.get("status") != "final" or m.get("source_status") not in (None, "STATUS_FINAL")
                or o.get("scope") == "set1" and not log.first_set_final(m)
                or not _same_match(v, m)):
            continue
        scores = m.get("set_scores") or {}
        if (g.get("date") != v["start"] or g.get("source") != "espn"
                or set(scores) != {v["athlete"], v["rival_id"]}
                or not log._stamp(v["start"]) < log._stamp(g["known_at"]) <= now
                or (m.get("known_at") and log._stamp(m["known_at"]) > now)):
            continue
        a, b = scores[v["athlete"]], scores[v["rival_id"]]
        if (not isinstance(a, list) or not isinstance(b, list) or not 2 <= len(a) == len(b) <= 5
                or any(type(n) not in (int, float) or n not in range(8) for n in a + b)
                or any(not (max(x, y) == 6 and min(x, y) <= 4 or max(x, y) == 7 and min(x, y) in (5, 6))
                       for x, y in zip(a, b)) or sum(a) != g.get("value")):
            continue
        wins = [x > y for x, y in zip(a, b)]
        target = 3 if len(wins) > 3 or len(set(wins)) == 1 and len(wins) == 3 else 2
        if wins.count(wins[-1]) != target or wins.count(not wins[-1]) >= target:
            continue
        v = dict(v, known_at=g["known_at"])
        # More than one prior market on a single date does not supply proof.
        for older in good:
            if log.athlete(o, [older, v], now):
                return [older, v]
        good.append(v)
        if len(good) >= 16:
            break
