"""Counts-1, private player-count challenger, Maps 1–2. Standard library only.
Build once per historical snapshot in a worker. Pass eligible prior rows in
ascending start order; import clocks and snapshot caps are checked. Calling
the reader never touches a DB or changes decisions. No members or prices.
"""

from collections import Counter, defaultdict, deque
import hashlib
import json
import time
from datetime import datetime, timezone
from itertools import groupby
from math import isfinite, log1p, sqrt
from pathlib import Path

RECEIPT = "counts-1"
MAX_POP = 60_000
MAX_PLAYERS = 512
MAX_PERSONAL = 800
MAX_OLDER = 24_000
MAX_AGE = 30 * 60
ARTIFACT_SHA = "75d8a2e2c49d561b6c21a1dcfc8f921dd08ab67eab86ca079792647c05bdb7ca"

MARKETS = {
    "cod": ("kills", "deaths", "assists"),
    "valorant": ("kills", "deaths", "assists", "first_kills", "first_deaths"),
}
DY = 86400
SND = "Search & Destroy"


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def sec(ts):
    d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("explicit timezone required")
    return d.timestamp()


def numeric(x):
    return type(x) in (int, float) and x >= 0 and isfinite(x)


def mean(seq):
    xs = [x for x in seq if x is not None]
    return sum(xs) / len(xs) if xs else None


def div(a, b):
    return a / b if a is not None and b else None


def values(r, sport):
    c, s = r["context"], r["stats"]
    mode = (c.get("title_id"), c.get("mode")) if sport == "cod" else (None, None)
    unit = "minutes" if sport == "cod" and mode[1] != SND else "rounds"
    if not numeric(s.get(unit)) or s[unit] <= 0:
        return
    if sport == "cod" and not all(mode):
        return
    fields = (
        "kills",
        "deaths",
        "assists",
        "damage",
        "hill_time",
        "first_blood_count",
        "first_death_count",
        "adr",
        "kast_pct",
        "first_kills",
        "first_deaths",
        "acs",
        "rating",
        "headshot_pct",
    )
    stats = {k: s[k] for k in fields if numeric(s.get(k))}
    agent = (c.get("agents") or [None])[0]
    return dict(
        pid=r["player_id"],
        event=r["event_id"],
        at=sec(r["start"]),
        scope=r["scope"],
        team=r.get("team"),
        opp=r.get("opponent"),
        mode=mode,
        unit=s[unit],
        stats=stats,
        agent=agent,
    )


class Pop:
    """League rates, role by historical agent, role excluding self, opponent quality."""

    def __init__(self, sport):
        self.sp = sport
        self.n = defaultdict(lambda: [0.0, 0.0, 0])
        self.players = defaultdict(set)
        self.seen = -1.0

    def store(self, r):
        mode, pid, agent, expo, s = r["mode"], r["pid"], r["agent"], r["unit"], r["stats"]
        self.seen = max(self.seen, r["at"])
        for k in MARKETS[self.sp]:
            if k not in s:
                continue
            tags = [("all",), ("person", pid)]
            if agent:
                tags.extend([("agent", agent), ("person_agent", pid, agent)])
            for tag in tags:
                item = self.n[mode, k, tag]
                item[0] += s[k]
                item[1] += expo
                item[2] += 1
            self.players[mode, k].add(pid)

    def avg(self, mode, k):
        y, e, n = self.n[mode, k, ("all",)]
        if n >= 50 and len(self.players[mode, k]) >= 10:
            return (y / e, e / n)

    def opponent(self, mode, pid):
        key = ("person", pid)
        k, _, n = self.n[mode, "kills", key]
        d, _, m = self.n[mode, "deaths", key]
        if not n or not m:
            return
        return (k - d) / (k + d + 90)

    def agent(self, pid, mode, k, agent, league):
        if not agent or not league:
            return
        a, e, n = self.n[mode, k, ("agent", agent)]
        b, f, m = self.n[mode, k, ("person_agent", pid, agent)]
        rate, pace = league
        if n - m < 10 or rate <= 0:
            return
        return ((a - b) / rate - (e - f)) / (e - f + 50 * pace)


def add_context(roster, pop):
    # Called only AFTER this event's target forecasts have been produced.
    # No target lineup, map, opponent, role or match result enters that forecast.
    size = 5 if pop.sp == "valorant" else 4
    teams = defaultdict(list)
    for r in roster:
        teams[r["scope"], r["team"]].append(r)
    for (scope, team), own in teams.items():
        if not team or len(own) != size or len({m["opp"] for m in own}) != 1:
            continue
        opp = own[0]["opp"]
        enemy = teams.get((scope, opp), [])
        if not opp or opp == team or len(enemy) != size or any(e["opp"] != team for e in enemy):
            continue
        if len({p["mode"] for p in own + enemy}) != 1 or len({p["pid"] for p in own + enemy}) != size * 2:
            continue
        mode = own[0]["mode"]
        common = set.intersection(*(set(p["stats"]) for p in own))
        if not {"kills", "deaths"}.issubset(common):
            continue
        totals = {k: sum(p["stats"][k] for p in own) for k in common}
        kills, deaths = totals["kills"], totals["deaths"]
        roster = frozenset(p["pid"] for p in own)
        opponent_level = mean(pop.opponent(mode, e["pid"]) for e in enemy)
        for r in own:
            s = r["stats"]
            r["mates"] = roster
            r["difficulty"] = opponent_level
            r["advantage"] = div(kills - deaths, kills + deaths)
            r["team_rate"] = div(kills, size * r["unit"])
            r["engagement_rate"] = div(kills + deaths, size * r["unit"])
            r["shares"] = {k: div(size * s[k], t) for k, t in totals.items()}
            if "assists" in s:
                r["kp"] = div(s["kills"] + s["assists"], kills)


def ratio(xs, k):
    valid = [r for r in xs if k in r["stats"]]
    return div(sum(r["stats"][k] for r in valid), sum(r["unit"] for r in valid))


def features_for_mode(pop, pid, h, mode, k):
    valid = [r for r in h if r["mode"] == mode and k in r["stats"]]
    league = pop.avg(mode, k)
    if len(valid) < 5 or not league:
        return
    rate, pace = league
    if rate <= 0:
        return
    # Independent anchor, with no book line, control forecast or outcome input.
    recent = valid[:35]
    s = sum(r["stats"][k] for r in recent)
    e = sum(r["unit"] for r in recent)
    base = pace * (s + 10 * pace * rate) / (e + 10 * pace)
    a = {"a_offset": base - pace * rate, "a_league": pace * rate, "a_log_n": log1p(len(valid))}
    for w in (6, 20, 60):
        z = valid[:w]
        rate_w = ratio(z, k)
        a["a_rate_" + str(w)] = (rate_w - rate) * pace
        a["a_exposure_" + str(w)] = mean(r["unit"] for r in z) / pace - 1
    last = valid[:20]
    a["a_volatility"] = sqrt(mean((r["stats"][k] - base) ** 2 for r in last)) / (1 + base)
    a["a_pair"] = mean(r["stats"][k] - base for r in last if r["scope"] in ("map1", "map2"))
    for name in ("kills", "deaths", "assists"):
        a["r_" + name] = ratio(last, name)
    for name in ("advantage", "difficulty", "team_rate", "engagement_rate", "kp"):
        a["r_" + name] = mean(r.get(name) for r in last)
    for name in ("kills", "deaths", "assists", "target"):
        a["r_share_" + name] = mean(r.get("shares", {}).get(name if name != "target" else k) for r in last)
    a["r_recent_share"] = mean(r.get("shares", {}).get(k) for r in valid[:6])
    a["r_stability"] = mean(float(r["team"] == h[0]["team"]) for r in last if r["team"] and h[0]["team"])
    mates = h[0].get("mates")
    a["r_continuity"] = mean(len(mates & r["mates"]) / len(mates) for r in last if mates and r.get("mates"))
    if pop.sp == "valorant":
        for name in ("adr", "kast_pct", "rating", "headshot_pct"):
            a["r_" + name] = mean(r["stats"].get(name) for r in last)
        for name in ("first_kills", "first_deaths"):
            a["r_" + name] = ratio(last, name)
        agents = Counter(r["agent"] for r in valid[:10] if r["agent"])
        mass = sum(agents.values())
        a["r_specialization"] = sum((v / mass) ** 2 for v in agents.values()) if mass else None
        a["r_agent_effect"] = mean(pop.agent(pid, mode, k, r["agent"], league) for r in valid[:8])
        a["r_amplitude"] = mean(r.get("shares", {}).get("adr") for r in last)
    else:
        a["r_damage"] = ratio(last, "damage")
        a["r_amplitude"] = mean(r.get("shares", {}).get("damage") for r in last)
        if mode[1] == SND:
            a["r_entry"] = ratio(last, "first_blood_count")
            a["r_entry_fail"] = ratio(last, "first_death_count")
        else:
            a["r_hill"] = ratio(last, "hill_time")
            a["r_hill_share"] = mean(r.get("shares", {}).get("hill_time") for r in last)
    return base, a


def predict_inputs(pop, t, pid, h, k):
    if len(h) < 5:
        return
    if pop.seen > t - DY or any(r["at"] > t - DY or r["pid"] != pid for r in h):
        raise ValueError("history identity or timing")
    title = h[0]["mode"][0]
    if pop.sp == "cod":
        mode_list = [
            next((r["mode"] for r in h if r["scope"] == name and r["mode"][0] == title), None)
            for name in ("map1", "map2")
        ]
    else:
        mode_list = [(None, None)]
    if not all(mode_list):
        return
    anchor = 0.0
    x = {}
    for j, mode in enumerate(mode_list):
        result = features_for_mode(pop, pid, h, mode, k)
        if result is None:
            return
        location, features = result
        anchor += location
        for name, v in features.items():
            x[name + "_" + str(j)] = v
    if pop.sp == "valorant":
        anchor *= 2
    x["a_rest"] = log1p((t - h[0]["at"]) / DY)
    x["a_density"] = sum(v["at"] >= t - 14 * DY and v["mode"][0] == title for v in h)
    x["a_total"] = anchor
    return anchor, x, title


def predict(anchor, features, model):
    mu = anchor + model["intercept"]
    for name, (mean, sd, beta) in model["weights"].items():
        x = features.get(name)
        if x is not None:
            mu += beta * max(-4.0, min(4.0, (x - mean) / sd))
    return max(0.0, mu)


def _artifact():
    raw = Path(__file__).with_name("counts_1.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != ARTIFACT_SHA:
        raise ValueError("counts-1 artifact changed")
    return json.loads(raw)


TRIALS = {"valorant": frozenset(("kills", "deaths")), "cod": frozenset(("deaths", "assists"))}
SOURCE = {"cod": "breakingpoint", "valorant": "vlr"}
MODULE_SHA = hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
TRIAL_ID = RECEIPT + "@" + hashlib.sha256((ARTIFACT_SHA + MODULE_SHA).encode()).hexdigest()[:24]


def _identity(sport, key):
    if not isinstance(key, str):
        return False
    prefix = sport + ":" + SOURCE[sport] + ":"
    return key.startswith(prefix) and key[len(prefix) :].isascii() and key[len(prefix) :].isdigit()


def _verified(r, sport, cut):
    scope = r["scope"]
    if (
        r["sport"] != sport
        or r["source"] != SOURCE[sport]
        or len(scope) != 4
        or not scope.startswith("map")
        or not scope[3].isdigit()
        or not r.get("_revision")
        or not _identity(sport, r["event_id"])
        or not _identity(sport, r["player_id"])
    ):
        raise ValueError("invalid source identity")
    start = sec(r["start"])
    seen = sec(r["observed_at"])
    known = sec(r["known_at"])
    imported = sec(r["imported_at"]) if r.get("imported_at") else seen
    if not (cut - 400 * DY <= start <= cut - DY and start <= seen <= known <= cut and imported <= known):
        raise ValueError("source timing outside frozen snapshot")
    c = r["context"]
    if not c.get("completed") or c.get("did_not_play") or c.get("participation") == "did_not_play":
        raise ValueError("not an eligible appearance")
    return known


def build_index(sport, as_of, rows, player_ids, *, older=(), budget_s=12.0, replay=False):
    """Return an ephemeral research index. No file writes, cached global state or thread.
    Rows: latest available revision per player/event/map, max 60k, ascending start.
    Older: optional earlier personal history from the same 400 day/24h window
    outside the league slice; no team or population terms use the older rows.
    A malformed, too large or incomplete call raises instead of scoring a partial slate.
    """
    start = time.monotonic()
    art = _artifact()
    pack = art["sports"][sport]
    cut = sec(as_of)
    if not replay and not sec(art["created_at"]) <= cut <= time.time():
        raise ValueError("not eligible before registration")
    players = set(player_ids)
    if not 0 < len(players) <= MAX_PLAYERS or any(not _identity(sport, pid) for pid in players):
        raise ValueError("player limit")
    pop = Pop(sport)
    queue = deque()
    histories = defaultdict(list)
    player_ids_seen = defaultdict(set)
    digest = hashlib.sha256()
    first = None
    latest = None
    used = 0
    through = 0
    events = set()

    def check_budget():
        if time.monotonic() - start > budget_s:
            raise TimeoutError("counts-1 input budget")

    def remember(r, item):
        pid = r["player_id"]
        if pid not in players:
            return
        key = (r["event_id"], r["scope"])
        if key in player_ids_seen[pid]:
            raise ValueError("duplicate subject revision")
        player_ids_seen[pid].add(key)
        if item is not None:
            histories[pid].append(item)
            if len(histories[pid]) > MAX_PERSONAL:
                raise ValueError("history size")

    queued = 0

    def bring(ts):
        nonlocal queued
        while queue and queue[0][0] <= ts:
            items = queue.popleft()[1]
            queued -= len(items)
            for item in items:
                pop.store(item)

    def stamp(r):
        digest.update(
            json.dumps(
                [
                    r["player_id"],
                    r["event_id"],
                    r["scope"],
                    r["_revision"],
                    r["start"],
                    r["observed_at"],
                    r.get("imported_at"),
                    r["known_at"],
                ],
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
            + b"\n"
        )

    for instant, group in groupby(rows, key=lambda r: r["start"]):
        check_budget()
        ts = sec(instant)
        if latest is not None and ts <= latest:
            raise ValueError("expected ascending grouped observations")
        first = ts if first is None else first
        latest = ts
        bring(ts - DY)
        matches = defaultdict(list)
        keys = set()
        for r in group:
            used += 1
            if used > MAX_POP:
                raise ValueError("population limit")
            through = max(through, _verified(r, sport, cut))
            if used % 256 == 0:
                check_budget()
            key = r["event_id"], r["player_id"], r["scope"]
            if len(keys) >= 4096:
                raise ValueError("excessive simultaneous maps")
            if key in keys or r["event_id"] in events:
                raise ValueError("ambiguous population")
            keys.add(key)
            item = values(r, sport)
            stamp(r)
            remember(r, item)
            if item is not None:
                matches[r["event_id"]].append(item)
        events.update(k[0] for k in keys)
        for team_maps in matches.values():
            queued += len(team_maps)
            if queued > 12000:
                raise ValueError("excessive daily map volume")
            add_context(team_maps, pop)
            queue.append((ts, team_maps))
    bring(cut - DY)
    nolder = 0
    for r in older:
        nolder += 1
        if nolder > MAX_OLDER or used != MAX_POP or sec(r["start"]) > first or r["player_id"] not in players:
            raise ValueError("invalid personal tail")
        through = max(through, _verified(r, sport, cut))
        if nolder % 128 == 0:
            check_budget()
        events.add(r["event_id"])
        stamp(r)
        remember(r, values(r, sport))
    profiles = {}
    for pid in sorted(players):
        check_budget()
        h = sorted(histories[pid], key=lambda v: (-v["at"], v["event"], v["scope"]))
        if not h:
            continue
        data = {}
        for k, model in pack["markets"].items():
            if not replay and k not in TRIALS[sport]:
                continue
            features = predict_inputs(pop, cut, pid, h, k)
            if features is None:
                continue
            anchor, x, title = features
            value = predict(anchor, x, model)
            if not isfinite(value):
                raise ValueError("nonfinite total")
            data[k] = value
        profiles[pid] = dict(n=len(h), latest=utc(h[0]["at"]), title=h[0]["mode"][0], means=data)
    check_budget()
    return dict(
        version=RECEIPT,
        artifact=ARTIFACT_SHA,
        as_of=as_of,
        sport=sport,
        replay=bool(replay),
        first_start=utc(first) if first else None,
        last_start=utc(latest) if latest else None,
        through=utc(through) if through else None,
        fit_source=pack["sha_checkpoint"],
        fit_end_exclusive=pack["training_end_exclusive"],
        rows=used,
        older=nolder,
        trial_id=TRIAL_ID,
        ready_at=utc(time.time()),
        source_sha=digest.hexdigest(),
        profiles=profiles,
        events=dict.fromkeys(sorted(events)),
        elapsed=time.monotonic() - start,
    )


def candidate(index, *, sport, player_id, event_id, market, period, at, start, title=None):
    """Read a pregame research point only. Use the true issue clock, never the earlier input cutoff."""
    if (
        not index
        or index["replay"]
        or index["artifact"] != ARTIFACT_SHA
        or index["sport"] != sport
        or index["trial_id"] != TRIAL_ID
        or market not in TRIALS.get(sport, ())
        or period != "maps1_2"
        or not _identity(sport, event_id)
        or event_id in index["events"]
    ):
        return None
    try:
        now = time.time()
        issued, lock, cut, ready = map(sec, (at, start, index["as_of"], index["ready_at"]))
        if not cut <= ready <= issued <= now < lock or now - cut > MAX_AGE or now - issued > 60:
            return None
    except (TypeError, ValueError, OverflowError, AttributeError):
        return None
    p = index["profiles"].get(player_id)
    if not p or market not in p["means"] or (sport == "cod" and (not title or title != p["title"])):
        return None
    return dict(
        version=TRIAL_ID,
        artifact=ARTIFACT_SHA,
        sport=sport,
        player=player_id,
        event=event_id,
        stat=market,
        period=period,
        issued_at=at,
        start=start,
        as_of=index["as_of"],
        known_through=index["through"],
        source_sha=index["source_sha"],
        source_rows=index["rows"],
        source_older=index["older"],
        history_through=p["latest"],
        index_ready=index["ready_at"],
        fit_end_exclusive=index["fit_end_exclusive"],
        fit_source=index["fit_source"],
        title=p["title"],
        history=p["n"],
        mean=p["means"][market],
        research_only=True,
    )
