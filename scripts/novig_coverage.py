"""Count observed NBA/NFL Novig catalog coverage against a saved member board.

Three explicit local captures, no client, credentials, store or synchronization.
HTTP Date measures when a bid was OBSERVED. The public catalog provides no
per-bid update times. A matching strike does not prove equivalent void rules,
execution, a payment, or permission to publish. Never emit rows or identifiers.
"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import unicodedata

# Public league names -> canonical board codes. Same exact dictionary as
# book_providers.DABBLE_TEAM_CODES, kept local to avoid importing any clients.
TEAMS = {
    "nba": {
        "Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN",
        "Charlotte Hornets": "CHA", "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE",
        "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN", "Detroit Pistons": "DET",
        "Golden State Warriors": "GSW", "Houston Rockets": "HOU", "Indiana Pacers": "IND",
        "LA Clippers": "LAC", "Los Angeles Clippers": "LAC", "Los Angeles Lakers": "LAL",
        "Memphis Grizzlies": "MEM", "Miami Heat": "MIA", "Milwaukee Bucks": "MIL",
        "Minnesota Timberwolves": "MIN", "New Orleans Pelicans": "NOP", "New York Knicks": "NYK",
        "Oklahoma City Thunder": "OKC", "Orlando Magic": "ORL", "Philadelphia 76ers": "PHI",
        "Phoenix Suns": "PHX", "Portland Trail Blazers": "POR", "Sacramento Kings": "SAC",
        "San Antonio Spurs": "SAS", "Toronto Raptors": "TOR", "Utah Jazz": "UTA",
        "Washington Wizards": "WAS",
    },
    "nfl": {
        "Arizona Cardinals": "ARI", "Atlanta Falcons": "ATL", "Baltimore Ravens": "BAL",
        "Buffalo Bills": "BUF", "Carolina Panthers": "CAR", "Chicago Bears": "CHI",
        "Cincinnati Bengals": "CIN", "Cleveland Browns": "CLE", "Dallas Cowboys": "DAL",
        "Denver Broncos": "DEN", "Detroit Lions": "DET", "Green Bay Packers": "GB",
        "Houston Texans": "HOU", "Indianapolis Colts": "IND", "Jacksonville Jaguars": "JAX",
        "Kansas City Chiefs": "KC", "Las Vegas Raiders": "LV", "Los Angeles Chargers": "LAC",
        "Los Angeles Rams": "LAR", "Miami Dolphins": "MIA", "Minnesota Vikings": "MIN",
        "New England Patriots": "NE", "New Orleans Saints": "NO", "New York Giants": "NYG",
        "New York Jets": "NYJ", "Philadelphia Eagles": "PHI", "Pittsburgh Steelers": "PIT",
        "San Francisco 49ers": "SF", "Seattle Seahawks": "SEA", "Tampa Bay Buccaneers": "TB",
        "Tennessee Titans": "TEN", "Washington Commanders": "WAS",
    },
}
SPORTS = {"nba": "BASKETBALL", "nfl": "FOOTBALL"}
# Only audited full-game counting stats. A protected, partial-game, fantasy,
# team, proposition or other market cannot acquire a mapping by prefix.
STATS = {
    "nba": {
        "POINTS": ("points", "Points"), "REBOUNDS": ("rebounds", "Rebounds"),
        "ASSISTS": ("assists", "Assists"), "THREE_POINTERS_MADE": ("threes", "3-pointers made"),
        "POINTS_REBOUNDS_ASSISTS": ("pra", "Pts+Rebs+Asts"), "POINTS_REBOUNDS": ("pr", "Pts+Rebs"),
        "POINTS_ASSISTS": ("pa", "Pts+Asts"), "REBOUNDS_ASSISTS": ("ra", "Rebs+Asts"),
        "STEALS": ("steals", "Steals"), "BLOCKS": ("blocks", "Blocks"), "STEALS_BLOCKS": ("stocks", "Blks+Stls"),
    },
    "nfl": {
        "PASSING_YARDS": ("pass_yds", "Pass yards"), "PASSING_ATTEMPTS": ("pass_att", "Pass attempts"),
        "PASSING_COMPLETIONS": ("pass_cmp", "Pass completions"), "PASSING_TOUCHDOWNS": ("pass_td", "Pass TDs"),
        "INTERCEPTIONS_THROWN": ("pass_int", "Interceptions thrown"),
        "RUSHING_YARDS": ("rush_yds", "Rush yards"), "RUSHING_ATTEMPTS": ("rush_att", "Rush attempts"),
        "RECEPTIONS": ("rec", "Receptions"), "RECEIVING_YARDS": ("rec_yds", "Receiving yards"),
        "RUSHING_AND_RECEIVING_YARDS": ("rush_rec_yds", "Rush+Rec yards"),
        "PASSING_AND_RUSHING_YARDS": ("pass_rush_yds", "Pass+Rush yards"),
    },
}
MAX_BYTES = 32 * 1024 * 1024
MAX_AGE = MAX_SKEW = 300
SIDES = {"OVER": "Over", "UNDER": "Under"}
# Catalog extensions can change scope, settlement, or the meaning of a quote.
# Re-audit an unknown field before including that observation in coverage.
EVENT_FIELDS = {"eventId", "description", "sport", "league", "status", "startsTs", "ids"}
MARKET_FIELDS = {"marketId", "description", "eventId", "marketType", "strike", "status", "voids",
                 "startsTs", "fee", "outcomes", "volume", "openInterest"}
OUTCOME_FIELDS = {"bid", "last", "name", "outcomeId", "side", "status"}


class Reject(ValueError):
    """A fixed reason code, never derived from an input value."""


def require(condition, reason):
    if not condition:
        raise Reject(reason)


def timestamp(value):
    require(isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)", value), "invalid_time")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise Reject("invalid_time") from None


def kickoff(ms):
    require(type(ms) is int and 10**12 <= ms < 10**13, "invalid_start")
    return datetime.fromtimestamp(ms // 1000, timezone.utc).replace(microsecond=ms % 1000 * 1000)


def number(value, reason):
    require(type(value) in (int, float, Decimal, str) and
            re.fullmatch(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,10})?", str(value)), reason)
    return Decimal(str(value))


def ident(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9:_./-]{1,150}", value), "invalid_id")
    return value


def name_key(value):
    require(isinstance(value, str) and 0 < len(value) <= 160, "invalid_player")
    # Preserve accents, punctuation and suffixes. No initials expansion or aliases.
    name = " ".join(unicodedata.normalize("NFC", value).casefold().split())
    require(" " in name and any(c.isalpha() for c in name), "invalid_player")
    return name


def unique(rows, key):
    return Counter(row[key] for row in rows if isinstance(row, dict) and isinstance(row.get(key), str))


def event_index(events, sport, now):
    ids = unique(events, "eventId")
    fixtures, rejected = {}, {}
    reasons = Counter()
    for row in events:
        try:
            eid = ident(row["eventId"])
            require(ids[eid] == 1, "ambiguous_fixture")
            require(row.keys() <= EVENT_FIELDS, "unknown_fixture_terms")
            require(row["league"] == sport.upper() and row["sport"] == SPORTS[sport], "wrong_league")
            require(row["status"] == "OPEN_PREGAME", "not_pregame")
            start = kickoff(row["startsTs"])
            require(start > now, "started")
            teams = tuple(TEAMS[sport].get(t) for t in row["description"].split(" @ "))
            require(len(teams) == 2 and all(teams) and teams[0] != teams[1], "unknown_fixture")
            fixtures[eid] = (teams, start)
            continue
        except Reject as exc:
            reason = str(exc)
        except (KeyError, TypeError, AttributeError):
            reason = "invalid_fixture"
        reasons[reason] += 1
        if isinstance(row, dict) and isinstance(row.get("eventId"), str):
            rejected[row["eventId"]] = reason
    return fixtures, rejected, reasons


def board_identity(r, sport):
    e, p = r["event"], r["player"]
    require(r["sport"] == sport and e["competition"] == sport.upper(), "wrong_league")
    require(e["id_kind"] == "canonical" and re.fullmatch(sport + r":espn:\d+", e["id"]), "uncertain_event")
    require(isinstance(e["teams"], list), "invalid_teams")
    teams = tuple(e["teams"])
    require(len(teams) == 2 and len(set(teams)) == 2 and all(t in TEAMS[sport].values() for t in teams)
            and e["label"] == " at ".join(teams), "invalid_teams")
    require(p["team"] == p["team_abbr"] and {p["team"], p["opponent"]} == set(teams), "team_conflict")
    require(re.fullmatch(sport + r":player:espn:\d+", p["id"]) and p["key"] == p["id"].replace(":", ""),
            "uncertain_player")
    return (e["id"], teams, timestamp(e["start_utc"]), p["id"], name_key(p["name"]), p["team"])


def board_line(r, stats, captured, now, age):
    e, m, o = r["event"], r["market"], r["offer"]
    require(not r.get("inventory_only") and not r.get("view_only") and not r.get("research_only")
            and r["state"]["kind"] == "ok" and e["status"] == "scheduled", "not_active")
    require((m["stat"], m["stat_label"]) in stats and m["period"] == "full_game"
            and m["period_label"] == "Full game" and m.keys() <=
            {"stat", "stat_label", "period", "period_label", "line_type"}, "unsupported_stat_or_scope")
    require(m["line_type"] in ("standard", "alternate") and o["platform"].casefold() != "novig"
            and o.keys() <= {"platform", "platform_label", "offer_id", "revision", "revision_kind", "line",
                            "seen_at", "over", "under", "moved_from", "moved_at", "expires_at"}, "unsupported_variant")
    require(all(o[side]["offered"] is True and o[side].keys() <= {"offered", "payout", "price", "ask"}
                for side in ("over", "under")), "not_two_sided")
    require(now < timestamp(e["lock_utc"]) <= timestamp(e["start_utc"]), "started_or_locked")
    seen = timestamp(o["seen_at"])
    require(seen <= captured and 0 <= (now - seen).total_seconds() <= age, "stale_or_future_quote")
    if o.get("expires_at") is not None:
        require(timestamp(o["expires_at"]) > now, "expired_quote")
    require(type(o["line"]) in (int, float, Decimal), "invalid_line")
    return number(o["line"], "invalid_line")


def board_index(records, sport, captured, now, age):
    """Check all canonical identities before filtering offers or matching names."""
    stats = set(STATS[sport].values())
    games, players, names = defaultdict(set), defaultdict(set), defaultdict(set)
    ids, candidates, reasons = Counter(), [], Counter()
    for r in records:
        try:
            eid, teams, start, pid, name, team = board_identity(r, sport)
            games[eid].add((teams, start))
            players[eid, pid].add((name, team))
            names[eid, name].add(pid)
            o, m = r["offer"], r["market"]
            oid = (ident(o["platform"]), ident(o["offer_id"]))
            ids[oid] += 1
            ident(o["revision"])
            strike = board_line(r, stats, captured, now, age)
            candidates.append((eid, pid, name, oid, m["stat"], strike))
        except Reject as exc:
            reasons[str(exc)] += 1
        except (KeyError, TypeError, AttributeError):
            reasons["invalid_record"] += 1
    lines, accepted = defaultdict(set), 0
    for eid, pid, name, oid, stat, strike in candidates:
        if len(games[eid]) != 1 or len(players[eid, pid]) != 1 or len(names[eid, name]) != 1 or ids[oid] != 1:
            reasons["ambiguous_identity"] += 1
            continue
        lines[eid, name, stat].add(strike)
        accepted += 1
    return games, lines, {"rows": len(records), "accepted": accepted, "rejected": dict(reasons)}


def match_events(fixtures, games, rejected, skew):
    """Exact away/home, one unique fixture in both directions. Never take the nearest rematch."""
    by_teams = defaultdict(list)
    for eid, claims in games.items():
        for teams, start in claims:
            by_teams[teams].append((start, eid))
    for scheduled in by_teams.values():
        scheduled.sort()
    matches = {}
    tolerance = timedelta(seconds=skew)
    for fid, (teams, start) in fixtures.items():
        scheduled = by_teams[teams]
        left = bisect_left(scheduled, start - tolerance, key=lambda item: item[0])
        right = bisect_right(scheduled, start + tolerance, key=lambda item: item[0])
        if right - left == 1 and len(games[scheduled[left][1]]) == 1:
            matches[fid] = scheduled[left][1]
        else:
            rejected[fid] = "ambiguous_fixture" if right != left else "no_board_fixture"
    counts = Counter(matches.values())
    for fid, eid in list(matches.items()):
        if counts[eid] != 1:
            rejected[fid] = "ambiguous_fixture"
            del matches[fid]
    return matches


def market_key(m, sport, *, stats=None):
    table = STATS[sport] if stats is None else stats[sport]
    kind = m["marketType"]
    require(isinstance(kind, str) and "PROTECTED" not in kind and not m.get("protected"), "protected")
    require(kind in table, "unsupported_market")
    require(m["status"] == "OPEN" and m["voids"] == "FMV", "closed_or_unknown_terms")
    require(m.keys() <= MARKET_FIELDS, "unsupported_variant")
    name, mark, stat = m["description"].rsplit(" ", 2)
    line = number(m["strike"], "invalid_strike")
    require(stat == kind and number(mark, "invalid_strike") == line and line % 1 == Decimal(".5"),
            "invalid_strike")
    return ident(m["eventId"]), name_key(name), (table[kind][0] if stats is None else table[kind]), line


def check_bids(m, line, outcome_ids):
    outcomes = m["outcomes"]
    require(isinstance(outcomes, list) and len(outcomes) == 2, "invalid_outcomes")
    bids = {}
    for out in outcomes:
        side = out["side"]
        require(side in SIDES and side not in bids and out["status"] == "TBD" and
                outcome_ids[ident(out["outcomeId"])] == 1 and out.keys() <= OUTCOME_FIELDS, "invalid_outcomes")
        word, strike = out["name"].split(" ")
        require(word == SIDES[side] and number(strike, "invalid_outcomes") == line, "invalid_outcomes")
        b = out.get("bid")
        require(isinstance(b, dict) and set(b) == {"price", "qty"}, "missing_or_unknown_bid")
        # A contract pays one cent. Require at least a dollar of potential
        # payout on BOTH sides. A last trade is not a resting order.
        require(type(b["qty"]) is int and b["qty"] >= 100, "insufficient_size")
        bid = number(b["price"], "invalid_bid")
        require(0 < bid < 1, "invalid_bid")
        bids[side] = bid
    # Over's executable ask is 1 minus Under's bid (and vice versa).
    require(bids["OVER"] + bids["UNDER"] < 1, "crossed_or_locked")
    return bids


def analyze(sport, markets, events, board, *, markets_at, events_at, board_at, as_of,
            max_age_s=MAX_AGE, start_skew_s=MAX_SKEW):
    """Return aggregate observations only. All four instants are explicit UTC/offset timestamps."""
    require(sport in SPORTS and isinstance(board, dict) and board.get("sport") == sport, "wrong_league")
    require(type(max_age_s) is int and 1 <= max_age_s <= MAX_AGE and
            type(start_skew_s) is int and 0 <= start_skew_s <= MAX_SKEW, "invalid_limits")
    for doc, key in ((markets, "items"), (events, "items"), (board, "records")):
        require(isinstance(doc, dict) and isinstance(doc.get(key), list) and
                len(doc[key]) <= 100_000 and not any(doc.get(k) for k in
                ("hasMore", "next", "nextCursor", "nextPageToken")), "invalid_or_partial_input")
    now, mt, et, bt, generated = map(timestamp, (as_of, markets_at, events_at, board_at, board.get("board_at")))
    for at, reason in ((mt, "market_capture"), (et, "fixture_capture"), (bt, "board_capture"), (generated, "board")):
        require(0 <= (now - at).total_seconds() <= max_age_s, "stale_or_future_" + reason)
    require(generated <= bt, "board_clock_conflict")
    fixtures, blocked, event_reasons = event_index(events["items"], sport, now)
    games, lines, board_counts = board_index(board["records"], sport, bt, now, max_age_s)
    matches = match_events(fixtures, games, blocked, start_skew_s)

    items = markets["items"]
    market_ids = unique(items, "marketId")
    outcome_ids = unique((o for m in items if isinstance(m, dict) and isinstance(m.get("outcomes"), list)
                          for o in m["outcomes"]), "outcomeId")
    pending, reasons = defaultdict(list), Counter()
    for m in items:
        try:
            fid, name, stat, line = market_key(m, sport)
            require(market_ids[ident(m["marketId"])] == 1, "duplicate_market_id")
            require(fid in matches, blocked.get(fid, "missing_fixture"))
            require(kickoff(m["startsTs"]) == fixtures[fid][1], "market_fixture_clock_conflict")
            key = (matches[fid], name, stat)
            require(key in lines, "no_exact_player_stat")
            pending[key, line].append(m)
        except Reject as exc:
            reasons[str(exc)] += 1
        except (KeyError, TypeError, AttributeError, ValueError):
            reasons["invalid_market"] += 1

    same, other, by_stat = 0, 0, Counter()
    props = set()
    for (key, line), group in pending.items():
        if len(group) != 1:
            reasons["ambiguous_strike"] += len(group)
            continue
        try:
            check_bids(group[0], line, outcome_ids)
        except Reject as exc:
            reasons[str(exc)] += 1
            continue
        except (KeyError, TypeError, AttributeError, ValueError):
            reasons["invalid_outcomes"] += 1
            continue
        if line in lines[key]:
            same += 1
        else:
            other += 1
        by_stat[key[2]] += 1
        props.add(key)
    return {
        "sport": sport, "max_age_s": max_age_s, "start_skew_s": start_skew_s,
        "fixtures": {"rows": len(events["items"]), "linked": len(matches),
                     "unmatched": len(fixtures) - len(matches), "rejected": dict(event_reasons)},
        "board": board_counts,
        "markets": {"rows": len(items), "rejected": dict(reasons), "observed_two_sided": same + other,
                    "same_strike": same, "other_strike": other, "by_stat": dict(by_stat),
                    "unique_props": len(props), "unique_games": len({k[0] for k in props}),
                    "unique_player_games": len({k[:2] for k in props}),
                    "without_provider_bid_times": same + other, "provider_time_verified": 0},
    }


def _unique_object(pairs):
    doc = dict(pairs)
    require(len(doc) == len(pairs), "duplicate_json_key")
    return doc


def _invalid_constant(_):
    raise Reject("invalid_json_number")


def read_file(path):
    # No URLs, stdin, network shares, subprocess or import of any provider.
    require(not path.startswith(("//", "\\\\")) and "://" not in path, "local_file_required")
    source = Path(path)
    require(source.is_file() and source.stat().st_size <= MAX_BYTES, "invalid_file")
    with source.open("rb") as fp:
        content = fp.read(MAX_BYTES + 1)
    require(len(content) <= MAX_BYTES, "invalid_file")
    return json.loads(content, object_pairs_hook=_unique_object, parse_float=Decimal, parse_constant=_invalid_constant)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Reject("invalid_arguments")


def main(argv=None):
    parser = Parser(description="Offline Novig capture check. Outputs counts only. Supply ISO timestamps with UTC offsets.")
    parser.add_argument("--sport", choices=tuple(SPORTS), required=True)
    for kind in ("markets", "events", "board"):
        parser.add_argument("--" + kind, required=True, help="Local JSON capture")
        parser.add_argument("--" + kind + "-at", required=True, help="Capture HTTP Date, as an ISO timestamp")
    parser.add_argument("--as-of", required=True, help="Explicit comparison instant")
    parser.add_argument("--max-age-s", type=int, default=MAX_AGE, help="Maximum capture and quote age (1–300 seconds)")
    parser.add_argument("--start-skew-s", type=int, default=MAX_SKEW, help="Fixture start tolerance (0–300 seconds)")
    try:
        args = vars(parser.parse_args(argv))
        for key in ("markets", "events", "board"):
            args[key] = read_file(args[key])
        result = analyze(**args)
    except Reject as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    except (OSError, ValueError, OverflowError, RecursionError):
        print(json.dumps({"error": "unreadable_input"}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
