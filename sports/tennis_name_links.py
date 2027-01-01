"""Past results for a tennis line whose match is not in the schedules we read (a team event, say), by the two names.

PrizePicks sends no tour and no country, and our copy of ESPN's schedule holds no country either. So the two names of
the listed match carry the proof, all of it from the ATP and WTA schedules together:
- the player's full name, letter for letter, belongs to one ESPN id, and that id carries no other name;
- the opponent's too, in the same tour, under another id;
- a name that fits two ids (accents, capitals and dots aside), or one id in each tour, links nobody;
- inside the app one player id has one name and one name one player id, and nothing we confirmed earlier says otherwise.
Anything else stays without results: doubles, ITF players, a name in another spelling.

For the check by hand every pair stands in name-links.json beside the tennis board, newest first, and those of the last
pass in the research job's summary (name_pairs). A wrong one goes into
offer_contracts/tennis_player_log.NAME_REFUSED. The log is results only (tennis_player_log explains).
"""
import json
import time

from offer_contracts import expansion_context, tennis_player_log as log

TOURS = ("atp", "wta")
FILE, LISTED = "name-links.json", 500
KEEP = 600          # seconds a log of the last pass is used again (the card takes it for 1200)


def _catalog(tour, checked, catalogs):
    if tour not in catalogs:
        path = checked(tour).parent / "matches.json"
        catalogs[tour] = (json.loads(path.read_text(encoding="utf-8"))
                          if path.exists() and path.stat().st_size <= 5_000_000 else {})
    return catalogs[tour]


class Names:
    """Who carries which name in both tours. Without one of the two schedules nobody is linked."""

    def __init__(self, catalogs, offers):
        from .expansion_history import normalized
        self.fold, self.ids, self.names = normalized, {}, {}
        self.good = all(catalogs.get(t) for t in TOURS)
        for tour in TOURS if self.good else ():
            for m in catalogs[tour].values():
                people = m.get("participants") or []
                if m.get("competition") != tour or len(people) != 2 or m.get("doubles") or m.get("is_double"):
                    continue
                for p in people:
                    who, name = p.get("id"), p.get("name")
                    if isinstance(who, str) and log._TOUR_PLAYER.fullmatch(who) and who[:3] == tour and isinstance(name, str):
                        self.ids.setdefault(normalized(name), set()).add(who)
                        self.names.setdefault(who, set()).add(name)
        self.said, self.owners = {}, {}
        for o in offers:
            app, pid, name = o.get("platform"), o.get("player_id"), o.get("player")
            self.said.setdefault(pid, set()).add(name)
            self.owners.setdefault((app, normalized(name)), set()).add(pid)

    def who(self, name):
        ids = self.ids.get(self.fold(name)) or ()
        if len(ids) == 1:
            (one,) = ids
            if self.names[one] == {name}:
                return one

    def link(self, o):
        if not self.good or not log.nameable(o):
            return None
        pid, name, rival = o["player_id"], o["player"], o["opponent"]
        if self.said.get(pid) != {name} or self.owners.get((o["platform"], self.fold(name))) != {pid}:
            return None
        me, other = self.who(name), self.who(rival)
        if not me or not other:
            return None
        found = dict(rule=log.NAME_RULE, provider=pid, event=o["event_id"], name=name, rival=rival, athlete=me, rival_id=other)
        return found if log.named(o, found) else None


def note(root, pairs, at):
    """[app id, name, ESPN id, opponent, opponent's ESPN id, first seen] of every pair ever used. Written only for a new one."""
    from .expansion_history import atomic_json
    path = root / FILE
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        old = old if isinstance(old, list) else []
    except (OSError, ValueError):
        old = []
    seen = {tuple(r[:3]) for r in old if isinstance(r, list)}
    new = [[*p, at] for p in pairs if p[:3] not in seen]
    if new:
        atomic_json(path, (new + old)[:LISTED])


def fill(current, offers, players, protected, registry, before, checked, catalogs, ramps, clock, until, read):
    """Adds athlete_log to lines that nothing else could link. -> ["app id | name | ESPN id", ...] of this pass."""
    from . import expansion_history as history, expansion_ingest as ingest
    if (not log.names_on() or not registry.good or time.monotonic() >= until
            or ramps is not None and any(ingest.incomplete(ramps, t) for t in TOURS)):
        return []
    names = Names({t: _catalog(t, checked, catalogs) for t in TOURS}, offers)
    pairs = {}
    for k, o in current.items():
        if time.monotonic() >= until:
            break
        entry = players.get(k)
        if (not entry or k in protected or any(entry.get(x) for x in (
                "identity", "error", "doubles", "draw_withdrawn", "schedule_history", "athlete_log", "games"))
                or entry.get("fixture_binding") != expansion_context.binding(o)):
            continue
        link = names.link(o)
        if (not link or o["player_id"] in registry.blocked
                or any(v["athlete"] != link["athlete"] for v in registry.links.get(o["player_id"], {}).values())):
            continue
        now = log._stamp(clock())
        old = before.get(k) or {}
        try:
            if not (old.get("name_link") == link and now - log._stamp(old["as_of"]) < KEEP and log.games(o, old, now)):
                old = read(o, link)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, history.sqlite3.Error):
            continue
        if old:
            players[k] = dict(entry, athlete_log=old)
            pairs[link["provider"]] = tuple(link[x] for x in ("provider", "name", "athlete", "rival", "rival_id"))
    try:
        note(registry.path.parent, sorted(pairs.values()), clock())
    except (OSError, ValueError, TypeError):
        pass  # the list is for reading only
    return [" | ".join(p[:3]) for p in sorted(pairs.values())]
