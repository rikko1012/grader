"""Competition-scoped identity for comparison-only offers.

Never infer a team from a player's recent team, or an event from the name
alone. Only attach a quote when the same fixture, competitor, individual,
stat and period are already identified by the sport's own board.
"""
from __future__ import annotations

import marshal
import math
import os
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache

from scripts import novig_coverage as nv
from price_contracts.nhl_clubs import _NHL_CLUBS, _NHL_SHORT

SPORTS = ("cs2", "lol", "dota", "valorant", "cod", "nba", "nfl", "nhl", "wnba",
          "mlb", "cbb", "cfb", "soccer", "tennis")
ESPORTS = frozenset(("cs2", "lol", "dota", "valorant", "cod"))
SKEW = 300
_AUTHORITY = {"cbb": "espn", "cfb": "espn", "wnba": "espn", "nhl": "nhl", "mlb": "mlb",
              "valorant": "vlr", "cod": "breakingpoint"}
# A rule can only equate names within one sport. Never strip city names,
# abbreviate arbitrary words, expand initials, or drop a player's suffix.
ALIAS = {
    "nba": dict(nv.TEAMS["nba"]), "nfl": dict(nv.TEAMS["nfl"]),
    "nhl": {v[-1]: k for k, v in _NHL_CLUBS.items()},
    "soccer": {
        "Athletic Club Bilbao": "Athletic Club", "Athletic": "Athletic Club",
        "Real Betis Balompié": "Real Betis", "Real Betis Seville": "Real Betis", "Betis": "Real Betis",
        "Villa": "Aston Villa", "Spurs": "Tottenham Hotspur", "Tottenham": "Tottenham Hotspur",
        "Man City": "Manchester City", "Man United": "Manchester United", "Man Utd": "Manchester United",
        "Nottm Forest": "Nottingham Forest", "Nott'm Forest": "Nottingham Forest",
        "Newcastle": "Newcastle United", "Leeds": "Leeds United", "Brighton": "Brighton & Hove Albion",
        "Hull": "Hull City", "Coventry": "Coventry City", "Ipswich": "Ipswich Town",
        "AFC Bournemouth": "Bournemouth",
    },
    "wnba": {
        "Atlanta Dream": "ATL", "Chicago Sky": "CHI", "Connecticut Sun": "CON",
        "Dallas Wings": "DAL", "Golden State Valkyries": "GS", "Indiana Fever": "IND",
        "Las Vegas Aces": "LV", "Los Angeles Sparks": "LA", "Minnesota Lynx": "MIN",
        "New York Liberty": "NY", "Phoenix Mercury": "PHX", "Seattle Storm": "SEA",
        "Washington Mystics": "WSH", "Portland Fire": "POR", "Toronto Tempo": "TOR",
    },
    "mlb": {
        "Arizona Diamondbacks": "ARI", "Atlanta Braves": "ATL", "Baltimore Orioles": "BAL",
        "Boston Red Sox": "BOS", "Chicago Cubs": "CHC", "Chicago White Sox": "CWS",
        "Cincinnati Reds": "CIN", "Cleveland Guardians": "CLE", "Colorado Rockies": "COL",
        "Detroit Tigers": "DET", "Houston Astros": "HOU", "Kansas City Royals": "KC",
        "Los Angeles Angels": "LAA", "Los Angeles Dodgers": "LAD", "Miami Marlins": "MIA",
        "Milwaukee Brewers": "MIL", "Minnesota Twins": "MIN", "New York Mets": "NYM",
        "New York Yankees": "NYY", "Athletics": "ATH", "Philadelphia Phillies": "PHI",
        "Pittsburgh Pirates": "PIT", "San Diego Padres": "SD", "San Francisco Giants": "SF",
        "Seattle Mariners": "SEA", "St. Louis Cardinals": "STL", "Tampa Bay Rays": "TB",
        "Texas Rangers": "TEX", "Toronto Blue Jays": "TOR", "Washington Nationals": "WSH",
    },
}
ALIAS["nhl"].update({v: k for k, v in _NHL_SHORT.items()})
ALIAS["nhl"].update({"Utah Mammoth": "UTA", "Montreal Canadiens": "MTL", "St Louis Blues": "STL"})
# Only unambiguous codes from the corresponding league.
ALIAS["wnba"].update({"NYL": "NY", "LAS": "LA", "LVA": "LV", "GSV": "GS", "WAS": "WSH"})
ALIAS["mlb"].update({"CHW": "CWS", "SDP": "SD", "SFG": "SF", "TBR": "TB", "KCR": "KC", "WSN": "WSH"})


def text(s):
    if type(s) is not str or len(s) > 160:
        raise ValueError("identity")
    return _text(s)


# boards-1223: one college board asked for the same few hundred names 147,000 times per read of its prices. Pure functions of a short
# string, so each is worked out once; a refusal (an error) is never kept. Bounded: about 1.5 MB when all are full.
@lru_cache(maxsize=4096)
def _text(s):
    if any(ord(c) < 32 for c in s):
        raise ValueError("identity")
    normalized = " ".join(unicodedata.normalize("NFC", s).casefold().split())
    if not normalized:
        raise ValueError("empty")
    return normalized


def _token(s):
    if type(s) is not str or len(s) > 160:
        raise ValueError("identity")
    return _token_of(s)


@lru_cache(maxsize=4096)
def _token_of(s):
    return "".join(c for c in unicodedata.normalize("NFKD", text(s)) if c.isalnum())


_NICKS = {_token(v[2]): _token(k) for k, v in _NHL_CLUBS.items()}
_ALIASES = {s: {_token(k): _token(v) for k, v in a.items()} for s, a in ALIAS.items()}


def club(sport, s):
    if type(s) is not str or len(s) > 160:
        raise ValueError("identity")
    return _club(sport, s)


@lru_cache(maxsize=4096)
def _club(sport, s):
    n = text(s)
    if sport in ESPORTS:
        return n
    if sport == "tennis":
        if "&" in n:
            raise ValueError("doubles")
        return person(sport, n)
    if sport == "soccer":
        n = re.sub(r" (?:afc|fc)$", "", n)
    token = _token(n)
    if not token:
        raise ValueError("invalid team")
    if sport == "nhl" and token not in _ALIASES["nhl"]:
        # "SEA Kraken", "NY Islanders", "VGS Golden Knights": a short city code and the club's own name; no two clubs share a name
        code, _, nick = n.partition(" ")
        if 2 <= len(code) <= 3 and code.isalpha():
            token = _NICKS.get(_token(nick), token) if nick else token
    if sport in ("nba", "nfl") and token not in _ALIASES[sport]:
        # Kambi's "DET Lions", "GS Warriors": the one club of the league whose full name ends with those words
        code, _, nick = n.partition(" ")
        if 2 <= len(code) <= 3 and code.isalpha() and nick:
            hits = {v for k, v in ALIAS[sport].items() if text(k).endswith(" " + nick)}
            token = _token(hits.pop()) if len(hits) == 1 else token
    return _ALIASES.get(sport, {}).get(token, token)


def person(sport, name):
    s = text(name)
    if sport in ESPORTS:
        return s
    if not any(c.isalpha() for c in s) or any(c in s for c in "+|/"):
        raise ValueError("invalid name")
    # Keep token boundaries, generational suffixes, hyphens and initials.
    return "".join(c for c in unicodedata.normalize("NFKD", s.replace("’", "'"))
                   if not unicodedata.combining(c))


def numeric(x):
    return type(x) in (int, float) and math.isfinite(x)


def record_iter(sport, snap, body):
    """Prefer each adapter's canonical index with raw club names kept server side."""
    import json
    index = snap.get("index") or {}
    if sport == "lol" and not index:
        return  # the public player hash alone does not prove that the ID was found
    if sport in ("cs2", "dota") or not index:
        for row in json.loads(body)["records"]:
            yield row, {}
        return
    for item in index.values():
        try:
            r = item.get("rec")
            if isinstance(r, (bytes, str)):
                r = json.loads(r)
            if isinstance(r, dict):
                yield r, item if sport == "lol" else (item.get("offer") or {})
        except (ValueError, TypeError, AttributeError):
            continue


class Index(dict):
    """The rows of one published NBA / NFL board by (app, line id): an ordinary dict to everybody. facts-0102: what the price comparison
    reads from all of them (supplemental_quotes._facts) is worked out once and lies on this very object, so it ends with the board: no
    list of boards somewhere else that could keep an old one in memory."""
    __slots__ = ("facts",)


def published(index):
    """The index of a board that is published now. Nobody writes into it from here on.
    SCOUT_QUOTE_FACTS_0102=0: a plain dict, and every comparison reads the whole board again, as before."""
    on = os.environ.get("SCOUT_QUOTE_FACTS_0102", "1").strip().lower() not in ("0", "false", "off", "no")
    return Index(index) if on else index


_READ = ("sport", "key", "event", "player", "market", "state", "exchange_only", "inventory_only", "view_only")


def slim_records(sport, snap, body):
    """record_iter with only the parts Fixtures, sleeper_links.watch, prop_lines_all.People and a comparison row read. Equal parts are one
    object (a game and a player lie on dozens of lines): about 15 MB with its games and players for a 12,000-line NFL board, up to 4 of them kept, where the whole records took 134."""
    same, text = {}.setdefault, marshal.dumps
    for r, raw in record_iter(sport, snap, body):
        yield {k: same(text(v, 2), v) if v.__class__ is dict else v for k in _READ if (v := r.get(k, _READ)) is not _READ}, raw


def _timestamp(x):
    return nv.timestamp(x).timestamp()


def _anchor(sport, r, raw, now):
    e, p, m = r["event"], r["player"], r["market"]
    eid, pid = e["id"], p["id"]
    if (r["sport"] != sport or e.get("id_kind") != "canonical" or r.get("exchange_only")
            or r.get("inventory_only") or r.get("view_only") or e.get("status") != "scheduled"
            or r.get("state", {}).get("kind") != "ok" or e.get("locked") or e.get("started")
            or m["line_type"] not in {"standard", "alternate"}
            or type(eid) is not str or type(pid) not in (str, int) or not pid
            or not eid.strip() or not str(pid).strip() or not p["key"]
            or not m["stat"] or not m["period"] or not m["stat_label"]
            or not isinstance(e.get("teams"), list) or (sport != "tennis" and len(e["teams"]) != 2)):
        return
    if sport in ("nba", "nfl"):
        nv.board_identity(r, sport)
    elif sport == "lol":
        from workspace_lol import _hash
        if (not raw.get("sid") or not raw.get("raw_pid") or eid != "lol-" + _hash(raw["sid"])
                or pid != "p" + _hash(raw["raw_pid"]) or p["key"] != pid):
            return
    elif sport in _AUTHORITY:
        # A canonical game alone cannot verify an app's unbound player ID.
        prefix = sport + ":" + _AUTHORITY[sport] + ":"
        if not (eid.startswith(prefix) and eid[len(prefix):].strip()
                and isinstance(pid, str) and pid.startswith(prefix) and pid[len(prefix):].strip()
                and p["key"] == pid and text(e["competition"]) == sport):
            return
    elif sport == "tennis":
        # The expansion source uses tour-prefixed IDs. A server-verified
        # singles fixture may name only the opponent on an Underdog row.
        tour = {"atp": "atp", "wta": "wta", "atp_challenger": "atp", "wta125": "wta"}.get(e.get("competition"))
        if (not tour or not re.fullmatch(tour + ":espn:" + e["competition"] + r":[^:\s]+:[^:\s]+", eid)
                or not re.fullmatch(tour + r":player:espn:[^:\s]+", str(pid)) or p["key"] != pid):
            return
    elif sport == "soccer":
        if (not eid.startswith("soccer:espn:") or not str(pid).startswith("soccer:player:espn:")
                or p["key"] != pid):
            return
    start, end = _timestamp(e["start_utc"]), _timestamp(e["lock_utc"])
    if not now < end <= start:
        return
    opposite = club(sport, p["opponent"])
    sides = [club(sport, x) for x in e["teams"]]
    if sport == "tennis":
        team = club(sport, p["name"])
        if p.get("team"):
            if club(sport, p["team"]) != team:
                return
        elif sides == [opposite]:
            sides.append(team)
    else:
        team = club(sport, p["team"])
    pair = frozenset((team, opposite))
    if len(pair) != 2 or len(sides) != 2 or pair != frozenset(sides):
        return
    labels = {team: {team}, opposite: {opposite}}
    # The original provider conveys the link from full name to abbreviation
    # only inside the matched fixture. Never share it with another college.
    if isinstance(raw, dict):
        for key, canonical in (("team", team), ("opponent", opposite)):
            if raw.get(key+"_name") and raw.get(key) and club(sport, raw[key]) == canonical:
                full = club(sport, raw[key+"_name"])
                if full not in pair or full == canonical:
                    labels[canonical].add(full)
    return eid, pair, start, end, labels, team, str(pid), person(sport, p["name"])


# Provider spelling is allowed to vary *within* an already identical stat
# and period. Never use text as a stat identifier, or infer "made" from
# attempts. The original label survives into the view for exact matching.
_BASKETBALL_LABELS = {
    "pra": {"pra", "pts+rebs+asts", "pts + rebs + asts"},
    "pr": {"pts+rebs", "points + rebounds"},
    "pa": {"pts+asts", "points + assists"},
    "ra": {"rebs+asts", "rebounds + assists"},
    "threes": {"3-pt made", "3-pointers made", "3ptm"},
}
_STAT_LABELS = {
    "nba": _BASKETBALL_LABELS, "cbb": _BASKETBALL_LABELS, "wnba": _BASKETBALL_LABELS,
    "soccer": {"shots": {"shots", "shots attempted"}, "saves": {"goalie saves", "saves"}},
    "cfb": {"pass_cmp": {"completions", "pass completions"}, "pass_int": {"int", "ints thrown"}},
    "nfl": {"longest_reception": {"longest rec", "longest reception"},
            "tackles": {"tackles + assists", "tackles+ast"}},
    "valorant": {"kills": {"kills on maps 1+2", "maps 1-2 kills"}},
}


def _stat_label(sport, market):
    name = text(market["stat_label"])
    labels = _STAT_LABELS.get(sport, {}).get(market["stat"])
    return min(labels) if labels and name in labels else name


def _roster_aliases(sport, records, now):
    """Resolve two team spellings from a shared, verified roster in *one* game.

    Never expand initials globally. Each side must share at least two distinct,
    authoritative player IDs (and names) across both spellings. Any contradictory
    player, third pairing or disputed start leaves the event ambiguous.
    """
    grouped = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    for row, raw in records:
        try:
            item = _anchor(sport, row, raw, now)
            if item:
                eid, pair, start, _, _, team, pid, name = item
                grouped[eid, start][pair][team].add((pid, name))
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
            continue
    out = {}
    for key, pairs in grouped.items():
        if len(pairs) != 2:
            continue
        left, right = pairs.values()
        mapping = {}
        for label, roster in right.items():
            common = {team: players & roster for team, players in left.items() if players & roster}
            if len(common) != 1:
                break
            team, shared = next(iter(common.items()))
            if (len({pid for pid, _ in shared}) < 2 or len({name for _, name in shared}) < 2
                    or (label in left and label != team)):
                break
            mapping[label] = team
        if len(mapping) == 2 and set(mapping.values()) == set(left):
            out[key] = mapping
    return out


class Fixtures:
    """Resolve source quotes against a unique fixture, player and stat."""
    def __init__(self, sport, records, now):
        self.sport = sport
        games = defaultdict(set)
        self.labels = defaultdict(lambda: defaultdict(set))
        self.players, self.names = defaultdict(set), defaultdict(set)
        self.rows = {}
        self.people = {}        # (event, player) -> (one of the player's own rows, the earliest lock)
        self.roles = defaultdict(set)
        self.end = {}
        self.ids = defaultdict(set)
        self.conflicts = set()
        aliases = {}
        if sport in ("valorant", "cod"):
            records = list(records)
            aliases = _roster_aliases(sport, records, now)
        for row, raw in records:
            try:
                data = _anchor(sport, row, raw, now)
                if not data:
                    continue
                eid, pair, start, lock, labels, team, pid, name = data
                mapping = aliases.get((eid, start))
                if mapping:
                    pair = frozenset(mapping.get(x, x) for x in pair)
                    labels = {mapping.get(k, k): names for k, names in labels.items()}
                    team = mapping.get(team, team)
                games[eid].add((pair, start))
                for code, names in labels.items():
                    for alias in names:
                        self.labels[eid][alias].add(code)
                self.names[eid, name].add(pid)
                self.players[eid, pid].add((name, team))
                m = row["market"]
                key = (eid, pid, m["stat"], m["period"])
                self.ids[key].add((row["player"]["key"], _stat_label(sport, m), text(m["period_label"])))
                self.end[key] = min(self.end.get(key, lock), lock)
                self.rows[key] = row
                self.people[eid, pid] = (row, min(self.people.get((eid, pid), (row, lock))[1], lock))
                # rows keeps one representative per market. Position checks
                # must see every eligible platform and line, in either order.
                if sport in ("nba", "nfl", "cfb", "cbb", "nhl"):
                    role = row["player"].get("role")
                    if isinstance(role, str) and role.strip():
                        self.roles[eid, pid].add(role.strip().upper())
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
                continue
        self.games = {eid: next(iter(g)) for eid, g in games.items() if len(g) == 1}
        self.resolved = {}

    def who(self, q, skew=SKEW):
        """The board's own (event id, player id, team) a quote is for, or None: one fixture, one player, never a guess. skew: how far
        the book's start may be from the board's (a book lists the puck drop, the league the broadcast: 10 minutes apart)."""
        pair = q["teams"]
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not numeric(q["start"]):
            return None
        a, b = [club(self.sport, x) for x in pair]
        key = a, b, q["start"], q.get("competition"), skew
        if key not in self.resolved:
            matches = []
            for eid, (teams, start) in self.games.items():
                if abs(start-q["start"]) > skew:
                    continue
                labels = self.labels[eid]
                ca, cb = labels.get(a, ()), labels.get(b, ())
                if len(ca) == len(cb) == 1 and (ca | cb) == teams:
                    matches.append(eid)
            self.resolved[key] = matches[0] if len(matches) == 1 else None
        eid = self.resolved[key]
        if eid is None:
            return None
        name = person(self.sport, q["player"])
        pids = self.names.get((eid, name), ())
        if len(pids) != 1:
            return None
        pid = next(iter(pids))
        identities = self.players[eid, pid]
        if len(identities) != 1:
            return None
        _, team = next(iter(identities))
        if q.get("team") is not None and self.labels[eid].get(club(self.sport, q["team"])) != {team}:
            return None
        return eid, pid, team

    def find(self, q):
        hit = self.who(q)
        if hit is None:
            return None
        eid, pid, _ = hit
        a, b = [club(self.sport, x) for x in q["teams"]]
        k = eid, pid, q["stat"], q["period"]
        if len(self.ids.get(k, ())) != 1:
            return None
        r = self.rows[k]
        if q.get("competition") and text(q["competition"]) != text(r["event"]["competition"]):
            return None
        if q.get("ordered") and tuple(club(self.sport, x) for x in r["event"]["teams"]) != (a, b):
            return None
        return r, min(q["start"], self.end[k])
