"""NBA/NFL offers in the existing multi-league reads.

The official projection store only maps supported full-game stats. This file
does not extend that contract or register anything for grading. An optional
observer takes just the fields it needs as each array streams by. No HTTP,
separate sends, changes to the primary slate, or permanent history of pages.
"""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import json
import math
import os
import re
import time

from . import board_images, markets, pp_wager
from history_point import ladders


LEAGUES = ("nba", "nfl")
APPS = ("prizepicks", "underdog")
LIMIT = 16000
MAX_BYTES = 9_000_000
PP_NAMES = re.compile(r"^(NBA|NFL)(1Q|2Q|3Q|4Q|1H|2H)?$")
PARTS = {"1Q": "q1", "2Q": "q2", "3Q": "q3", "4Q": "q4", "1H": "first_half", "2H": "second_half"}
DURATIONS = {
    **PARTS,
    "Full": "full_game",
    "Full Game": "full_game",
    "1st Half": "first_half",
    "2nd Half": "second_half",
    "1st Quarter": "q1",
    "2nd Quarter": "q2",
    "3rd Quarter": "q3",
    "4th Quarter": "q4",
}
PP_EXTRA = {
    "Fantasy Score": "pp_fantasy",
    "Longest Reception": "longest_reception",
    "Longest Rush": "longest_rush",
    "Longest Completion": "longest_completion",
    "Kicking Points": "kicking_points",
    "PAT Made": "extra_points",
    "FG Made": "field_goals",
    "Passer Rating": "passer_rating",
    "Completion Percentage": "completion_pct",
    "Sacks Taken": "sacks_taken",
    "Punts": "punts",
    "Punts Inside 20": "punts_inside_20",
    "Tackles+Ast": "tackles",
    "Sacks": "sacks",
    "Rush TDs": "rush_td",
    "Receiving TDs": "rec_td",
    "Anytime TDs": "rush_rec_td",
    "Pass+Rush+Rec TDs": "pass_rush_rec_td",
    "Rush Yards Per Carry": "yards_per_carry",
    "Yards on First Reception": "first_reception_yds",
    "Rush Yards in First 5 Attempts": "first_5_rush",
    "Completions in First 10 Pass Attempts": "first_10_cmp",
    "Consecutive Pass Completions": "consecutive_cmp",
    "Quarters with 25+ Pass Yards": "q25_pass",
    "Quarters with 5+ Rush Yards": "q5_rush",
    "Quarters with 1+ Reception": "q1_reception",
    "Halves with 25+ Rush Yards": "h25_rush",
    "Halves with 25+ Receiving Yards": "h25_rec",
    "Halves with 100+ Pass Yards": "h100_pass",
}
UD_EXTRA = {
    "double_doubles": "double_double",
    "triple_doubles": "triple_double",
    "receiving_long": "longest_reception",
    "passing_long": "longest_completion",
    "rushing_long": "longest_rush",
    "rushing_tds": "rush_td",
    "receiving_tds": "rec_td",
    "rush_rec_tds": "rush_rec_td",
    "field_goals_made": "field_goals",
    "extra_points_made": "extra_points",
    "kicking_points": "kicking_points",
    "period_first_touchdown_scored": "first_td_scorer",
    "tackles_and_assists": "tackles",
    "tackles": "solo_tackles",
    "assists": "defensive_assists",
    "defensive_ints": "defensive_ints",
    "sacks": "sacks",
    "fumbles_lost": "fumbles_lost",
}


def enabled():
    return os.environ.get("SCOUT_PERIOD_LISTINGS", "1") != "0"


def timestamp(v):
    if not isinstance(v, str):
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return int(d.timestamp()) if d.tzinfo else None
    except (ValueError, OverflowError, OSError):
        return None


def iso(v):
    return datetime.fromtimestamp(v, timezone.utc).isoformat().replace("+00:00", "Z")


def num(v):
    if isinstance(v, bool):
        return None
    try:
        n = float(v)
        return n if math.isfinite(n) and abs(n) < 1000000 else None
    except (ValueError, TypeError, OverflowError):
        return None


def atom(v, limit=120):
    if not isinstance(v, str) or not v.strip() or len(v) > limit or any(c in v for c in "\n\r\0|"):
        raise ValueError("text")
    return v.strip()


def stat_key(lg, raw, label, pp, combo=False):
    fam = "football" if lg == "nfl" else "basketball"
    stat = (markets.PP if pp else markets.UD)[fam].get(raw)
    if not stat:
        if pp and lg == "nfl":
            stat = PP_EXTRA.get(raw)
        elif not pp and (lg == "nfl" or raw in ("double_doubles", "triple_doubles")):
            stat = UD_EXTRA.get(raw)
    if not stat or combo:
        # Provider-specific labels never become a matching graded market via a nickname.
        import hashlib

        prefix = ("pp_" if pp else "ud_") + ("combo_" if combo else "")
        stat = prefix + hashlib.sha256((raw + "|" + label).encode()).hexdigest()[:16]
    return stat


def make_row(
    key, start, game, player, who, team, opp, pos, stat, label, scope, line, over, under, combo=False
):
    if line is None or start is None or not over and not under:
        raise ValueError("invalid offer")
    if not game or not player or not key or "None" in (str(game), str(player), str(key)):
        raise ValueError("identity")
    return [
        atom(str(key), 90),
        start,
        atom(str(game), 90),
        atom(str(player), 90),
        atom(who, 160),
        atom(team, 48),
        atom(opp, 48),
        atom(pos, 50) if pos else "",
        stat,
        atom(label),
        scope,
        line,
        over,
        under,
        1 if combo else 0,
    ]


def end_at(row):
    expires = row.get("expires_at")
    return timestamp(expires) if expires else None


def _pregame_league(game):
    """Require the provider's independent fixture identity and matching status."""
    metadata = game.get("metadata") or {}
    code = metadata.get("league_name")
    gid = game.get("external_game_id")
    if (code in ("NBA", "NFL") and game.get("is_live") is False and game.get("end_time") is None
            and metadata.get("status") == game.get("status") and game.get("status") in ("created", "scheduled")
            and isinstance(gid, str)
            and gid == metadata.get("game_id") and gid.startswith(code + "_game_") and len(gid) > 9):
        return code
    return None


class Observer:
    def __init__(self, app):
        self.app = app
        self.pictures = board_images.Inventory(app)
        self.failed = False
        self.buffer = []
        self.apps = {}
        self.games = {}
        self.players = {}
        self.refs = {}
        # A special price is never a standard offer. Give this optional
        # inventory its own bounds so it cannot evict a single ordinary row.
        self.ladder_refs = {}
        self.ladder_buffer = [] if app == "prizepicks" and ladders.enabled() else None
        self.leagues = {}
        self.nfl_clocks = {}
        self.nfl_quarters = {}
        self.nfl_kickers = {}
        self.nfl_q1_singles = {}
        self.nfl_q1_started = set()
        self.confirmed_quarters = set()
        self.nba_clocks = {}
        self.nba_period_clocks = {}
        self.nba_q1_terms = set()
        self.nba_early_proofs = None
        self.nba_early = os.getenv('SPORTS_PP_EARLY_NBA_1227', '1') == '1'
        self.nba_minute = os.getenv("SPORTS_PP_NBA_MINUTE_1228", "1") == "1"
        self.minute_quotes = {}
        self.nba_player_ids = {}
        self.nba_openers = set()
        self.nba_period_tips = set()
        self.nba_tip_markets = {}
        self.nba_tip_games = set()
        self.nba_market_keys = set()
        self.nba_market_labels = {}
        self.fixture_caps = {}
        self.closed_prices = {lg: {} for lg in LEAGUES}
        self.minute_repeats = None
        self.nba_single_ids = set()
        self.nba_flagged_ids = {}
        self.nba_stat_tips = set()
        self.nba_flagged_clocks = {}
        self.punter_refs = {}
        self.punter_slots = []
        self.drops = Counter()
        self.created = os.environ.get("SPORTS_PP_CREATED_1213", "1").strip().lower() in ("1", "on", "true", "yes")

    def accept(self, k, r):
        if self.failed:
            return
        try:
            if self.app == "prizepicks":
                self._pp(k, r)
            else:
                self._ud(k, r)
            if (
                len(self.buffer) > LIMIT * 2
                or len(self.refs) > 24000
                or len(self.apps) + len(self.players) + len(self.games) > 75000
            ):
                self.failed = True
        except (TypeError, ValueError, KeyError, IndexError, AttributeError):
            self.drops["shape"] += 1

    def _pp(self, k, r):
        if k == "data":
            a = r["attributes"]
            kind = a.get("odds_type")
            special = kind != "standard"
            if (
                (special and (self.ladder_buffer is None or kind not in ladders.TYPES))
                or a.get("is_live")
                or a.get("in_game")
                or a.get("status") != "pre_game"
                or a.get("is_promo")
                or a.get("flash_sale_line_score") is not None
            ):
                return
            # A research ladder names the actual side. The product name
            # alone cannot tell us which way this specific quote is open.
            if (special and a.get("allowed_wager_types") is None and a.get("league_ppid") == "NFL"
                    and a.get("is_promo") is False and a.get("is_live") is False and a.get("in_game") is False
                    and a.get("end_time") is None and a.get("event_type") == "team"
                    and a.get("stat_type") == a.get("stat_display_name") == "Punts"
                    and a.get("projection_type") == "Single Stat" and len(self.punter_slots) < 64):
                # No offered side. Preserve only native identity references
                # for pair history, outside both the inventory and ladders.
                refs = []
                for field in ("league", "new_player", "game", "duration"):
                    item = r["relationships"][field]["data"]
                    if item["type"] != field or not re.fullmatch(r"[1-9][0-9]{0,19}", str(item["id"])):
                        break
                    refs.append((field, str(item["id"])))
                if len(refs) == 4:
                    self.punter_slots.append((*refs, a.get("start_time"), a.get("game_id")))
                    self.punter_refs.update(dict.fromkeys(refs))
            if special and pp_wager.classify(a.get("allowed_wager_types"))[0] != "known":
                self.drops["ladder_wager"] += 1
                return
            if special and (len(self.ladder_buffer) >= 2 * ladders.LIMIT or len(self.ladder_refs) > 24000):
                self.drops["ladder_capacity"] += 1
                self.ladder_buffer = None
                self.ladder_refs = {}
                return
            sides = pp_wager.from_attributes(a, kind)
            if not sides:
                return
            rel = r["relationships"]

            def ref(key):
                obj = rel[key]["data"]
                pair = obj["type"], str(obj["id"])
                if pair[0] != key or not obj["id"]:
                    raise ValueError("role mismatch")
                (self.ladder_refs if special else self.refs)[pair] = None
                return pair

            offer = (
                str(r["id"]),
                ref("league"),
                ref("new_player"),
                ref("game"),
                ref("duration"),
                a.get("stat_type"),
                a.get("stat_display_name"),
                a.get("line_score"),
                a.get("start_time"),
                sides,
                a.get('is_live') is False and a.get('in_game') is False and a.get('end_time') is None,
            )
            # PHI/LAC carried a one-minute difference across every individual
            # market, including fantasy and first-half. Retain only identifiers
            # and the native opponent label, bounded like the other proof sets.
            if (self.nba_minute and a.get("league_ppid") == "NBA" and offer[-1]
                    and a.get("is_promo") is False and a.get("event_type") in ("team", "team_with_duration")
                    and (a.get("projection_type") == "Single Stat"
                         or a.get("projection_type") == offer[5] == offer[6] == "Fantasy Score")
                    and isinstance(a.get("description"), str) and 0 < len(a["description"]) <= 48
                    and isinstance(a.get("game_id"), str) and 9 < len(a["game_id"]) <= 90
                    and all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (offer[0], offer[2][1], offer[3][1]))
                    and len(self.minute_quotes) < 12000):
                self.minute_quotes[offer[0]] = (a["game_id"], a["event_type"], a["description"])
            # Only the individual, pregame NBA clock exception needs these
            # additional small proof fields. Standard full games use nba_clocks.
            if (self.nba_early and a.get("league_ppid") == "NBA" and offer[-1]
                    and a.get("is_promo") is False and a.get("projection_type") == "Single Stat"
                    and isinstance(a.get("description"), str) and 0 < len(a["description"]) <= 48
                    and ((special and a.get("event_type") == "team" and not a["description"].endswith(" 1Q"))
                         or (a.get("event_type") == "team_with_duration" and a["description"].endswith(" 1Q")))
                    and isinstance(a.get("game_id"), str) and len(a["game_id"]) <= 90
                    and all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (offer[0], offer[2][1], offer[3][1]))
                    and len(self.nba_period_clocks) < 12000):
                self.nba_period_clocks[offer[0]] = (a["game_id"], a["description"])
            # Cross-period corroboration is stricter than the standard
            # board's default side interpretation. Require explicit terms.
            if (self.nba_early and a.get("league_ppid") == "NBA"
                    and offer[5] == offer[6] and offer[5] in ("Points", "Assists", "Rebounds")
                    and len(self.nba_q1_terms) < 12000):
                mode, tokens = pp_wager.classify(a.get("allowed_wager_types"))
                if mode == "known" and (special or tokens == frozenset(pp_wager.KNOWN)):
                    self.nba_q1_terms.add(offer[0])
                # A delayed rebound Demon needs the provider's exact market,
                # independent of the display label or the ladder price.
                if (offer[5] in ("Points", "Rebounds") and a.get("discount") is None
                        and len(self.nba_tip_markets) < 4096
                        and ((kind == "demon" and offer[5] == "Rebounds" and a.get("allowed_wager_types") == "over")
                             or (not special and (offer[0] in self.nba_q1_terms or mode == "absent")))):
                    edge = rel.get("stat_type")
                    item = edge.get("data") if isinstance(edge, dict) else None
                    sid = item.get("id") if isinstance(item, dict) and item.get("type") == "stat_type" else None
                    if (isinstance(sid, str) and re.fullmatch(r"[1-9][0-9]{0,19}", sid)
                            and isinstance(a.get("game_id"), str) and len(a["game_id"]) <= 90
                            and a.get("group_key") == f"{offer[2][1]}-{sid}-{a['game_id']}-{offer[4][1]}-false"):
                        self.nba_tip_markets[offer[0]] = sid
            if special:
                self.ladder_buffer.append((kind, offer))
                if (kind == "goblin" and a.get("league_ppid") == "NFL"
                        and offer[5] == offer[6] == "FG Made (Combo)" and offer[-1]
                        and a.get("is_promo") is False and a.get("allowed_wager_types") == "over"
                        and a.get("event_type") == "team_with_duration" and a.get("projection_type") == "Single Stat"
                        and isinstance(a.get("game_id"), str) and len(a["game_id"]) <= 90
                        and isinstance(a.get("description"), str) and len(a["description"]) <= 48
                        and all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (offer[0], offer[2][1], offer[3][1]))
                        and len(self.nfl_quarters) < 64):
                    self.nfl_quarters[offer[0]] = (a["game_id"], a["description"])
            else:
                # Keep the native fixture link for kicker pairs. An individual
                # field goal can corroborate Q1 only, never a second-half lock.
                if (a.get("league_ppid") == "NFL" and offer[-1] and a.get("is_promo") is False
                        and a.get("projection_type") == "Single Stat" and offer[5] == offer[6]
                        and (a.get("event_type"), offer[5]) in (("combo", "FG Made (Combo)"), ("team", "Kicking Points"), ("team", "FG Made"))
                        and all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (offer[0], offer[2][1], offer[3][1]))):
                    if offer[5] != "FG Made":
                        self.nfl_clocks[offer[0]] = a.get("game_id")
                    if (a.get("event_type") == "team" and a.get("allowed_wager_types") == "under_or_over"
                            and a.get("discount") is None and isinstance(a.get("description"), str)
                            and re.fullmatch(r"[A-Z]{2,3}", a["description"])
                            and isinstance(a.get("game_id"), str) and len(a["game_id"]) <= 90
                            and len(self.nfl_q1_singles) < 256):
                        self.nfl_q1_singles[offer[0]] = (a["game_id"], a["description"])
                if (a.get("league_ppid") == "NBA" and offer[-1] and a.get("is_promo") is False
                        and a.get("event_type") in ("team", "combo") and a.get("projection_type") == "Single Stat"
                        and isinstance(a.get("description"), str) and len(a["description"]) <= 48
                        and isinstance(a.get("game_id"), str) and len(a["game_id"]) <= 90
                        and all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (offer[0], offer[2][1], offer[3][1]))):
                    clocks = self.nba_clocks if a["event_type"] == "team" else self.nba_flagged_clocks
                    clocks[offer[0]] = (a["game_id"], a["description"])
                    if clocks is self.nba_clocks and self.nba_early and len(self.nba_market_keys) < 4096:
                        from . import pp_stat_clock
                        if pp_stat_clock.typed_market(offer, a, rel):
                            self.nba_market_keys.add(offer[0])
                self.buffer.append(offer)
        elif k == "included":
            name = r["type"]
            if name == "new_player":
                self.pictures.accept(r)
            pair = name, str(r["id"])
            if name == "stat_type" and self.nba_market_keys:
                from . import pp_stat_clock
                if pair[1] in pp_stat_clock.MARKETS:
                    attrs = r.get("attributes")
                    self.nba_market_labels[pair[1]] = (
                        attrs.get("name") if isinstance(attrs, dict) and pair[1] not in self.nba_market_labels else None
                    )
                return
            targets = [d for d in (self.refs, self.ladder_refs, self.punter_refs) if pair in d]
            if not targets:
                return
            if any(d[pair] is not None for d in targets):
                for d in targets:
                    d[pair] = False
                return
            a = r["attributes"]
            if name in ("league", "duration"):
                value = a["name"]
            elif name == "new_player":
                if (a.get("combo") is False and a.get("league") in ("NBA", "NBA1Q", "NBA1H")
                        and re.fullmatch(r"NBA_player_[A-Za-z0-9]{6,64}", str(a.get("ppid", "")))
                        and len(self.nba_player_ids) < 4096):
                    self.nba_player_ids[pair] = (a["ppid"], a.get("name"))
                if (a.get("position") == "K" and a.get("league") in ("NFL", "NFL1Q")
                        and a.get("name") and (a.get("display_name") or a["name"]) == a["name"]
                        and re.fullmatch(r"(?:CMBO_group|NFL_player)_[A-Za-z0-9]{6,64}", str(a.get("ppid", "")))
                        and len(self.nfl_kickers) < 512):
                    self.nfl_kickers[pair] = a["ppid"]
                if (a.get("combo") is True and a.get("league") == "NBA"
                        and re.fullmatch(r"NBA_player_[A-Za-z0-9]{6,64}", str(a.get("ppid", "")))
                        and a.get("name") and (a.get("display_name") or a["name"]) == a["name"]):
                    self.nba_single_ids.add(pair)
                    self.nba_flagged_ids[pair] = a["ppid"]
                value = (
                    a.get("display_name") or a["name"],
                    a.get("team"),
                    a.get("position"),
                    a.get("combo"),
                    a.get("league"),
                )
            elif name == "game":
                teams = a["metadata"]["game_info"].get("teams") or {}
                value = (
                    a.get("start_time"),
                    a.get("status"),
                    (teams.get("away") or {}).get("abbreviation"),
                    (teams.get("home") or {}).get("abbreviation"),
                    str(a.get("external_game_id", "")).startswith("CMBO_combo_"),
                    _pregame_league(a),
                )
                if value[-1] == "NFL":
                    self.nfl_clocks[pair] = a["external_game_id"]
                    timing = a["metadata"].get("timing")
                    if timing is not None and (not isinstance(timing, dict) or timing.get("started_at") is not None):
                        self.nfl_q1_started.add(pair)
                if value[-1] == "NBA":
                    self.nba_clocks[pair] = a["external_game_id"]
                    timing = a["metadata"].get("timing")
                    if (value[1] == "scheduled" and len(self.nba_tip_games) < 512
                            and re.fullmatch(r"NBA_game_[A-Za-z0-9]{6,64}", a["external_game_id"])
                            and (timing is None or (isinstance(timing, dict) and timing.get("started_at") is None))):
                        self.nba_tip_games.add(pair)
            else:
                return
            for d in targets:
                d[pair] = value

    def _ud(self, k, r):
        if k == "appearances" and r.get("match_type") == "Game":
            self.apps[str(r["id"])] = (str(r["player_id"]), str(r["match_id"]), r.get("team_id"))
        elif k == "games" and r.get("sport_id") in ("NBA", "NFL"):
            self.games[str(r["id"])] = (
                r["sport_id"].lower(),
                r.get("scheduled_at"),
                r.get("status"),
                r.get("abbreviated_title") or r.get("title"),
                r.get("away_team_id"),
                r.get("home_team_id"),
                r.get("full_team_names_title"),
            )
        elif k == "players" and r.get("sport_id") in ("NBA", "NFL"):
            self.pictures.accept(r)
            self.players[str(r["id"])] = (
                r["sport_id"].lower(),
                " ".join(filter(None, [r.get("first_name"), r.get("last_name")])),
                r.get("position_name"),
                r.get("team_id"),
            )
        elif k == "over_under_lines":
            if (
                r.get("line_type") != "balanced"
                or r.get("status") != "active"
                or r.get("live_event")
                or r.get("non_discounted_stat_value") is not None
                or r["over_under"].get("category") != "player_prop"
            ):
                return
            st = r["over_under"]["appearance_stat"]
            game = str(st.get("match_id"))
            if st.get("match_type") != "Game" or game not in self.games:
                return
            prices = {}
            for o in r.get("options") or []:
                side = o.get("choice")
                if side not in ("higher", "lower") or o.get("status") != "active":
                    continue
                if side in prices or (o.get("over_under_line_id") and o["over_under_line_id"] != r["id"]):
                    raise ValueError("option")
                v = num(o.get("payout_multiplier"))
                prices[side] = v if v and v > 0 else True
            expiry = end_at(r)
            if (r.get("expires_at") and not expiry) or not prices:
                return
            self.buffer.append(
                (
                    str(r["id"]),
                    game,
                    str(st["appearance_id"]),
                    st["stat"],
                    st["display_stat"],
                    num(r.get("stat_value")),
                    prices.get("higher"),
                    prices.get("lower"),
                    expiry,
                )
            )

    def minute_tip(self, key, game, person, scope, opponent, begins, quote):
        """Only shorten the lock. Validate both game IDs and the precise period."""
        if not self.nba_minute or person not in self.nba_player_ids or not self.nba_clocks.get(game):
            return False
        suffix = {"full_game": "", "q1": " 1Q", "first_half": " 1st Half"}.get(scope)
        if suffix is None or not isinstance(opponent, str):
            return False
        event = "team_with_duration" if suffix else "team"
        if self.minute_quotes.get(key) != (self.nba_clocks[game], event, opponent + suffix):
            return False
        if self.minute_repeats is None:
            seen = Counter(q[0] for q in self.buffer)
            seen.update(q[0] for _, q in self.ladder_buffer or ())
            self.minute_repeats = {k for k, count in seen.items() if count > 1}
        if key in self.minute_repeats:
            return False
        start = datetime.fromisoformat(begins.replace("Z", "+00:00"))
        end = datetime.fromisoformat(quote.replace("Z", "+00:00"))
        return (start.tzinfo is not None and end.tzinfo is not None and not start.microsecond
                and not end.microsecond and (end - start).total_seconds() == 60)

    def _nba_quarter_pairs(self, points, seen, at):
        """Prove a Q1 player's tip when the Q1 board has no standard line.

        Require *both* an exact-clock full-game standard Points line and a
        separate exact-clock Points alternate for this very quarter. Neither
        supplies a price, a side, a stat or a later lock to the early quote.
        """
        full, verified = defaultdict(list), set()
        for q in points:
            key, league, person, game, dur = q[:5]
            if person not in self.nba_player_ids:
                continue
            ppid, name = self.nba_player_ids[person]
            who, team, pos, combo, sport = self.refs[person]
            if sport == "NBA" and combo is False and name == who and who and team and pos:
                full[game, ppid].append((who, team, pos))
        if not full:
            return verified
        refs = self.ladder_refs
        for kind, q in self.ladder_buffer or ():
            key, league, person, game, dur = q[:5]
            if (kind not in ("goblin", "demon") or q[5:7] != ("Points", "Points") or key not in self.nba_q1_terms
                    or seen[key] != 1 or key not in self.nba_period_clocks or not q[-1]
                    or person not in self.nba_player_ids or not 0 < (num(q[7]) or 0) < 5000):
                continue
            try:
                ppid, name = self.nba_player_ids[person]
                who, team, pos, combo, sport = refs[person]
                if (sport != "NBA1Q" or refs[league] != sport or refs[dur] != "1Q"
                        or combo is not False or name != who or full.get((game, ppid)) != [(who, team, pos)]
                        or refs[game] != self.refs[game] or not q[8] or q[8] != refs[game][0]):
                    continue
                # Exact raw times above preclude recursion into early-clock checks.
                _, row = self._pp_row(q, at, refs)
                if (not row[14] and row[8] == "points" and (row[12] or row[13])
                        and self.nba_period_clocks[key] == (self.nba_clocks[game], row[6] + " 1Q")):
                    verified.add(q[1:5])
            except (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError):
                continue
        return verified

    def _nba_early_ok(self, t, at, scope, opp, ladder, stat, label):
        """An NBA prop can close ten minutes BEFORE the delayed game clock.
        Require another current standard quote for this exact player, game,
        league and period at the fixture clock. Never move the prop forward.
        """
        if self.nba_early_proofs is None:
            # Build once, only on feeds which actually contain the discrepancy.
            seen = Counter(q[0] for q in self.buffer)
            seen.update(q[0] for _, q in self.ladder_buffer or ())
            anchors, points = {}, []
            for q in self.buffer:
                key, league, person, game, dur = q[:5]
                stamp = self.nba_clocks.get(key) or self.nba_period_clocks.get(key)
                if not stamp or seen[key] != 1 or not self.nba_clocks.get(game):
                    continue
                try:
                    # Exact clock only. No shifted offer can ever confirm another.
                    begins = self.refs[game][0]
                    if (self.refs[person][3] is not False or not q[-1] or not q[8]
                            or q[8] != begins or self.refs[game][1] != "created"):
                        continue
                    _, row = self._pp_row(q, at)
                    if (row[14] or row[10] not in ("full_game", "q1") or not row[8]
                            or row[11] <= 0 or not row[12] or not row[13]):
                        continue
                    suffix = " 1Q" if row[10] == "q1" else ""
                    if stamp == (self.nba_clocks[game], row[6] + suffix):
                        anchors.setdefault(q[1:5], set()).add(row[8])
                        if (key in self.nba_q1_terms and self.refs[league] == "NBA"
                                and row[10] == "full_game" and q[5] == "Points" and row[8] == "points"):
                            points.append(q)
                except (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError):
                    continue
            paired = (self._nba_quarter_pairs(points, seen, at)
                      if os.getenv("SPORTS_PP_PERIOD_PAIR_1229", "1") == "1" else set())
            self.nba_early_proofs = anchors, {k for k, n in seen.items() if n > 1}, paired
        anchors, repeats, paired = self.nba_early_proofs
        stamp = self.nba_clocks.get(t[0]) or self.nba_period_clocks.get(t[0])
        suffix = " 1Q" if scope == "q1" else ""
        if t[0] in repeats or not stamp or stamp != (self.nba_clocks.get(t[3]), opp + suffix):
            return False
        stats = anchors.get(t[1:5])
        if (ladder and scope == "q1" and t[1:5] in paired and t[0] in self.nba_q1_terms
                and 0 < (num(t[7]) or 0) < 5000
                and t[5] == t[6] == stat == label and stat in ("Rebounds", "Assists")):
            return True
        # An alternate needs a distinct standard quote. A standard must be
        # corroborated by a different stat, not just a changed line.
        return bool(stats and (ladder or stats - {stat_key("nba", stat, label, True, False)}))

    def _pp_row(self, t, at, refs=None, tips=None, halves=None, single_tips=None):
        refs = self.refs if refs is None else refs
        key, league, person, game, dur, stat, label, n, start, sides, upcoming = t
        match = PP_NAMES.fullmatch(refs[league] or "")
        if not match:
            return
        lg = match[1].lower()
        expected = PARTS.get(match[2], "full_game")
        scope = DURATIONS.get(refs[dur])
        if not scope or scope != expected:
            raise ValueError("duration")
        who, team, pos, combo, player_league = refs[person]
        begins, status, away, home, cross, fixture_league = refs[game]
        combo = cross or pp_wager.is_combo(combo, who, team, away, home, stat) if combo else combo
        if refs is self.ladder_refs and key in self.confirmed_quarters:
            combo = True
        created_ok = (
            status == "created" and self.created and upcoming and fixture_league == match[1]
            and player_league == refs[league] and not cross
        )
        stat = atom(stat)
        if stat[:2] in PARTS and stat[2:3] == " ":
            if scope != PARTS[stat[:2]]:
                raise ValueError("conflicting duration")
            stat = stat[3:]
        label = label or stat
        start = timestamp(start)
        # This is the exact JSON:API game id for this offer, not a fuzzy schedule join.
        # Some NBA props carry the tip clock instead of the fixture clock.
        # Lock at the earlier verified fixture time in this one observed case.
        scheduled = timestamp(begins)
        if key in self.nba_stat_tips:
            # Only the exact same-slate player and market passed pp_stat_clock.
            # Keep the earlier posted start even if the prop has a later tip.
            start = scheduled
        # Some scheduled NBA combo projections carry tipoff, ten minutes
        # after the fixture. Hold them until BOTH singles are verified below.
        if (tips is not None and status == "scheduled" and scheduled and start == scheduled + 600
                and upcoming and not cross and combo is True and scope == "full_game"
                and fixture_league == player_league == refs[league] == "NBA"
                and (datetime.fromisoformat(t[8].replace("Z", "+00:00"))
                     - datetime.fromisoformat(begins.replace("Z", "+00:00"))).total_seconds() == 600):
            tips.add(key)
            start = scheduled
        elif (single_tips is not None and status == "scheduled" and scheduled and start == scheduled + 600
              and upcoming and not cross and combo is False and scope == "full_game"
              and fixture_league == player_league == refs[league] == "NBA"
              and team in (away, home) and away and home and away != home
              and self.nba_clocks.get(game)
              and self.nba_clocks.get(key) == (self.nba_clocks[game], home if team == away else away)
              and (datetime.fromisoformat(t[8].replace("Z", "+00:00"))
                   - datetime.fromisoformat(begins.replace("Z", "+00:00"))).total_seconds() == 600):
            # Tip time on an individual market. Keep this line's terms,
            # lock at the earlier official start and require independent
            # confirmation on the same athlete below before publishing.
            single_tips.add(key)
            start = scheduled
        elif (halves is not None and scope == "second_half" and start and scheduled and start == scheduled + 6600
              and fixture_league == "NFL" and player_league == refs[league] == "NFL2H"
              and status == "scheduled" and upcoming and not cross and refs[person][3] is True and pos == "K"
              and team and stat == label == "FG Made (Combo)" and self.nfl_clocks.get(game)
              and self.nfl_clocks.get(key) == self.nfl_clocks[game] and 0 < (num(n) or 0) < 5000
              and (datetime.fromisoformat(t[8].replace("Z", "+00:00"))
                   - datetime.fromisoformat(begins.replace("Z", "+00:00"))).total_seconds() == 6600):
            # The period quote's clock is 110 minutes after kickoff. Keep
            # the original second-half scope, lock at kickoff, verify below.
            halves.add(key)
            start = scheduled
        elif created_ok and lg == "nba" and scheduled and start == scheduled + 600:
            start = scheduled
        elif refs is self.ladder_refs and key in self.nba_period_tips:
            # Only the clock was corroborated. The published alternate keeps
            # its own scope, player ID, side, line and provider offer ID.
            start = scheduled
        elif (created_ok and lg == "nba" and scheduled and start == scheduled + 60
              and combo is False and team in (away, home) and self.minute_tip(
                  key, game, person, scope, home if team == away else away, begins, t[8])):
            start = scheduled
        elif (self.nba_early and created_ok and lg == "nba" and scheduled and start == scheduled - 600
              and start > at and scope in ("full_game", "q1") and combo is False and team in (away, home)
              and away and home and away != home and self.nba_clocks.get(game)
              and (scope == "full_game" or key in self.nba_period_clocks)
              and (datetime.fromisoformat(begins.replace("Z", "+00:00"))
                   - datetime.fromisoformat(t[8].replace("Z", "+00:00"))).total_seconds() == 600
              and self._nba_early_ok(t, at, scope, home if team == away else away,
                                     refs is self.ladder_refs, stat, label)):
            # Fixture moved later. Only this quote's earlier lock is effective.
            scheduled = start
        if (
            not start
            or start <= at
            or (status not in ("pre-game", "scheduled") and not created_ok)
            or scheduled != start
            or ((not away or not home or away == home) and not (cross and combo and team and "/" in team))
        ):
            raise ValueError("game")
        if cross and combo:
            opp = "Cross-game combo"
        elif combo:
            opp = f"{away} @ {home}"
            team = team or f"{away}/{home}"
        else:
            if team not in (away, home):
                raise ValueError("team")
            opp = home if team == away else away
        return lg, make_row(
            key,
            start,
            game[1],
            person[1],
            who,
            team,
            opp,
            pos,
            stat_key(lg, stat, label, True, combo),
            label,
            scope,
            num(n),
            True if "over" in sides else None,
            True if "under" in sides else None,
            combo,
        )

    def _ud_row(self, t, at):
        from .adapters import _ud_scope

        key, game, aid, stat, label, v, o, u, exp = t
        lg, stamp, status, title, away, home, full = self.games[game]
        start = timestamp(stamp)
        if (
            not start
            or start <= at
            or status != "scheduled"
            or (exp and exp <= at)
            or not away
            or not home
            or away == home
        ):
            raise ValueError("game")
        pid, g, tid = self.apps[aid]
        league, who, pos, club = self.players[pid]
        if lg != league or game != g or tid not in (away, home):
            raise ValueError("team")
        a, b = atom(title).split(" @ ")
        if lg == "nba" and "LA" in (a, b) and full and " @ " in full:
            names = full.split(" @ ")
            clubs = {"Los Angeles Clippers": "LAC", "LA Clippers": "LAC", "Los Angeles Lakers": "LAL"}
            a = clubs.get(names[0], a) if a == "LA" else a
            b = clubs.get(names[1], b) if b == "LA" else b
        team, opp = (a, b) if tid == away else (b, a)
        scope, base = _ud_scope(atom(stat))
        if scope == "unknown" or a == b:
            raise ValueError("duration")
        if label[:2] in PARTS and label[2:3] == " ":
            if scope != PARTS[label[:2]]:
                raise ValueError("conflicting duration")
            label = label[3:]
        row = make_row(
            key,
            start,
            game,
            pid,
            who,
            team,
            opp,
            pos,
            stat_key(lg, base, label, False),
            label,
            scope,
            v,
            o,
            u,
        )
        # The lock can precede tipoff. It is not a new game or a new player.
        if exp and exp < start:
            row.append(exp)
        return lg, row

    def _verify_quarters(self, at):
        """An NFL1Q Goblin can carry combo=false despite its team-pair identity.
        Require the same full-game group and two unique standard kicker rows
        in this response. Only the native Q1 price joins the research ladder.
        """
        from history_point import paired
        # _pregame_league already requires matching game and metadata
        # states, an NFL external ID, and a non-live, unended fixture.
        states = ("scheduled", "created") if self.created else ("scheduled",)
        full, actors, goals = {}, {}, {}
        singles = self.nfl_q1_singles if os.getenv("SPORTS_PP_NFL_Q1_GOAL_SINGLE_1229", "1") == "1" else {}
        exact, repeated = set(), set()
        proof_ids = self.nfl_quarters.keys() | self.nfl_clocks.keys() | singles.keys()
        occurrences = Counter(t[0] for _, t in self.ladder_buffer if t[0] in proof_ids)
        occurrences.update(t[0] for t in self.buffer if t[0] in proof_ids)
        for t in self.buffer:
            key, league, person, game = t[:4]
            if key not in self.nfl_clocks and key not in singles:
                continue
            if occurrences[key] != 1:
                repeated.add(game)
                continue
            try:
                player, pid = self.refs[person], self.nfl_kickers.get(person, "")
                clock, opponent = singles.get(key, (self.nfl_clocks.get(key), None))
                if (self.refs[league] != "NFL" or player[4] != "NFL" or not self.nfl_clocks.get(game)
                        or self.nfl_clocks[game] != clock or self.refs[game][1] not in states
                        or t[8] != self.refs[game][0] or not player[1]):
                    continue
                _, row = self._pp_row(t, at)
                if row[10] != "full_game" or row[7] != "K":
                    continue
                if player[3] is False and not row[14] and pid.startswith("NFL_player_"):
                    actor = game, row[4], row[5]
                    if row[8] == "kicking_points":
                        actors.setdefault(actor, []).append((person, pid))
                    if opponent == row[6] and 0 < row[11] < 5000 and row[12] is True and row[13] is True:
                        if row[8] == "field_goals":
                            goals.setdefault(actor, []).append((person, pid))
                        elif row[8] == "kicking_points":
                            exact.add(actor)
                elif player[3] is True and row[14] and pid.startswith("CMBO_group_"):
                    pair = paired.parse("nfl", row, at)
                    if pair and pair[0] == "field_goals":
                        full.setdefault((game, row[4], row[5]), []).append((person, pid, pair[1]))
            except (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError):
                continue
        refs = self.ladder_refs
        for kind, t in self.ladder_buffer:
            key, league, person, game, duration = t[:5]
            if key not in self.nfl_quarters or occurrences[key] != 1 or kind != "goblin":
                continue
            try:
                name, team, pos, combo, lg = refs[person]
                start, state, away, home, cross, parent = refs[game]
                group = full.get((game, name, team), ())
                # The shared player group lists kickers in player order. Its
                # Q1 description must list exactly the same clubs in reverse.
                first, second = away, home
                if team == f"{home}/{away}" and os.getenv("SPORTS_PP_NFL_Q1_HOME_FIRST_1228", "1") == "1":
                    first, second = home, away
                if (lg != "NFL1Q" or refs[league] != lg or refs[duration] != "1Q" or parent != "NFL"
                        or combo is not False or pos != "K" or state not in states or cross or t[8] != start
                        or team != f"{first}/{second}" or not 0 < (num(t[7]) or 0) < 5000 or len(group) != 1
                        or self.nfl_quarters[key] != (self.nfl_clocks[game], f"{second}/{first} 1Q")):
                    continue
                sibling, pid, components = group[0]
                if sibling == person or pid != self.nfl_kickers.get(person):
                    continue
                ids = [actors.get((game, who, club), ()) for who, club in components]
                # A separate Kicking Points price may already be in-game.
                # Never read it. Permit one missing identity from a current
                # two-sided full-game FG single on the exact opposite team.
                if (len(ids) == 2 and bool(ids[0]) != bool(ids[1])
                        and game not in self.nfl_q1_started and game not in repeated):
                    i = 0 if not ids[0] else 1
                    other = game, *components[1-i]
                    if other in exact and goals.get(other, ids[1-i]) == ids[1-i]:
                        ids[i] = goals.get((game, *components[i]), ())
                if (len(ids) == 2 and all(len(a) == 1 for a in ids) and ids[0][0][1] != ids[1][0][1]
                        and len({sibling, person, ids[0][0][0], ids[1][0][0]}) == 4):
                    self.confirmed_quarters.add(key)
            except (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError):
                continue

    def extra_groups(self, at):
        result = {lg: [] for lg in LEAGUES}
        self.confirmed_quarters.clear()
        if (self.ladder_buffer and self.nfl_quarters and os.getenv("SPORTS_PP_NFL_Q1_PAIR_1226", "1") == "1"):
            self._verify_quarters(at)
        for kind, t in self.ladder_buffer or ():
            try:
                item = self._pp_row(t, at, self.ladder_refs)
                if item:
                    lg, row = item
                    result[lg].append((kind, row))
            except (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError):
                self.drops["ladder_unresolved"] += 1
        return result

    def _opening_tips(self, tips, occurrences):
        """The initial Points/PRA board can be entirely on the tip clock.

        Only consider scheduled singles already verified by _pp_row, including
        both game IDs, opponent, scope and exact +600s. Require the same pair
        of markets for distinct native players on opposing teams in this read.
        This proof also identifies closed offers, never a new time or price.
        """
        variants = {t[0] for _, t in self.ladder_buffer or () if t[0] in tips}
        games = {}
        for key, league, person, game, dur, stat, label, line, start, *_ in self.buffer:
            if (key not in tips or occurrences[key] != 1 or key in variants
                    or person not in self.nba_player_ids or not 0 < (num(line) or 0) < 5000
                    or (stat, label) not in (("Points", "Points"), ("Pts+Rebs+Asts", "PRA"))
                    or datetime.fromisoformat(start.replace("Z", "+00:00")).microsecond):
                continue
            # A tip is identified before make_row checks display fields and
            # before the lock check. Invalid metadata cannot prove a sibling.
            name, team, pos = self.refs[person][:3]
            try:
                if (name != self.nba_player_ids[person][1] or atom(name, 160) != name
                        or any(c in name for c in "+/&,") or len(name.split()) < 2
                        or not isinstance(team, str) or not re.fullmatch("[A-Z]{2,5}", team)
                        or (pos and atom(pos, 50) != pos)):
                    continue
            except ValueError:
                continue
            players = games.setdefault((league, game, dur), {})
            players.setdefault(person, []).append((stat, key))
        confirmed = set()
        for players in games.values():
            if len(players) != 2 or any(len(lines) != 2 or {s for s, _ in lines} != {"Points", "Pts+Rebs+Asts"}
                                        for lines in players.values()):
                continue
            a, b = players
            name, team = self.refs[a][:2]
            other, club = self.refs[b][:2]
            if (team != club and self.nba_player_ids[a][0] != self.nba_player_ids[b][0]
                    and name.casefold() != other.casefold()):
                confirmed.update(key for lines in players.values() for _, key in lines)
        return confirmed

    def _prove_alternate_tips(self, occurrences):
        """Verify scheduled alternates against the same feed's matched opening board.

        The NBA and NBA1Q resources use different player IDs. Require the provider's
        athlete ID, both game IDs, exact time, team, role and opposing club as well.
        A matching name or a second price on the same ladder is never evidence.
        """
        if not (self.nba_openers and self.ladder_buffer and self.nba_early
                and os.getenv("SPORTS_PP_NBA_ALT_TIP_1228", "1") == "1"):
            return
        anchors = {}
        for t in self.buffer:
            if t[0] not in self.nba_openers:
                continue
            who, team, pos = self.refs[t[2]][:3]
            ppid, name = self.nba_player_ids[t[2]]
            if name == who and pos:
                anchors.setdefault((t[3], ppid, t[5], t[6]), []).append(t)
        counts = Counter(t[0] for _, t in self.ladder_buffer)
        for _, t in self.ladder_buffer:
            key, league, person, game, duration, stat, label, line, raw, sides, upcoming = t
            if ((stat, label) not in (("Points", "Points"), ("Pts+Rebs+Asts", "PRA"))
                    or not upcoming or counts[key] != 1 or occurrences[key]
                    or not sides or not 0 < (num(line) or 0) < 5000 or key not in self.nba_period_clocks):
                continue
            try:
                refs = self.ladder_refs
                who, team, pos, combo, sport = refs[person]
                begins, status, away, home, cross, parent = refs[game]
                ppid, name = self.nba_player_ids[person]
                pairs = anchors.get((game, ppid, stat, label), ())
                if len(pairs) != 1:
                    continue
                full = pairs[0]
                if sport == "NBA1Q" and refs[duration] == "1Q" and stat == "Points" and full[2] != person:
                    suffix = " 1Q"
                elif sport == "NBA" and full[1:5] == t[1:5] and DURATIONS.get(refs[duration]) == "full_game":
                    suffix = ""
                else:
                    continue
                if (self.refs[full[2]][:3] != (who, team, pos) or timestamp(full[8]) != timestamp(raw)
                        or combo is not False or name != who or refs[league] != sport
                        or parent != "NBA" or status != "scheduled" or cross
                        or self.refs[game] != refs[game] or not self.nba_clocks.get(game)
                        or team not in (home, away) or not home or not away or home == away
                        or not all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (key, person[1], game[1]))
                        or self.nba_period_clocks[key] != (self.nba_clocks[game], (away if team == home else home) + suffix)
                        or (datetime.fromisoformat(raw.replace("Z", "+00:00"))
                            - datetime.fromisoformat(begins.replace("Z", "+00:00"))).total_seconds() != 600):
                    continue
                self.nba_period_tips.add(key)
            except (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError):
                continue

    def _check_single_tips(self, rows, tips):
        """Only ordinary full-game singles on this exact slate can confirm the clock."""
        occurrences = Counter(t[0] for t in self.buffer)
        if os.getenv("SPORTS_PP_NBA_OPENING_1228", "1") == "1":
            self.nba_openers = self._opening_tips(tips, occurrences)
            self._prove_alternate_tips(occurrences)
        anchors = {}
        for key, league, person, game, *rest in self.buffer:
            r = rows.get(key)
            if (not r or occurrences[key] != 1 or key in tips or key in self.nba_stat_tips
                    or r[14] or r[10] != "full_game" or not rest[-1]
                    or self.refs[league] != "NBA" or self.refs[person][3] is not False
                    or self.refs[person][4] != "NBA" or not self.nba_clocks.get(game)
                    or self.nba_clocks.get(key) != (self.nba_clocks[game], r[6])):
                continue
            anchors.setdefault(tuple(r[1:8]), set()).add(r[8])
        for key in tips:
            r = rows.get(key)
            if not r:
                continue
            if occurrences[key] == 1 and anchors.get(tuple(r[1:8]), set()) - {r[8]}:
                self.nba_openers.discard(key)
            elif key not in self.nba_openers:
                rows[key] = None
                self.drops["unconfirmed_tip"] += 1
        self._prove_rebound_demons(rows, tips, occurrences)

    def _prove_rebound_demons(self, rows, tips, occurrences):
        """MIA @ DAL: only extend a verified single's earlier lock to its exact market."""
        markets = self.nba_tip_markets
        if (not self.ladder_buffer or tips.isdisjoint(markets)
                or os.getenv("SPORTS_PP_NBA_ALT_TIP_1228", "1") != "1"):
            return
        # Require one regular and a different, independently scheduled Points
        # line on this same native player/game. Neither can come from a ladder.
        singles = {}
        for t in self.buffer:
            if t[5] in ("Points", "Rebounds") and t[3] in self.nba_tip_games:
                singles.setdefault(t[1:5] + (t[5],), []).append(t)
        counts = Counter(t[0] for _, t in self.ladder_buffer)
        clock = r"\d{4}-\d\d-\d\dT\d\d:\d\d:00(?:\.0{1,6})?(Z|[+-](?:0\d|1[0-4]):00)"
        for kind, t in self.ladder_buffer:
            key, league, person, game, duration, stat, label, line, raw, sides, upcoming = t
            if (kind != "demon" or stat != "Rebounds" or label != stat or not upcoming
                    or key not in markets or counts[key] != 1 or occurrences[key]
                    or not all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (league[1], duration[1]))
                    or key not in self.nba_period_clocks or game not in self.nba_tip_games):
                continue
            try:
                root, = singles[t[1:5] + ("Rebounds",)]
                anchor, = singles[t[1:5] + ("Points",)]
                rk, ak = root[0], anchor[0]
                r, p = rows.get(rk), rows.get(ak)
                if (not r or not p or rk not in tips or rk in self.nba_openers
                        or ak in tips or ak in self.nba_stat_tips or ak not in self.nba_q1_terms
                        or counts[rk] or counts[ak] or occurrences[rk] != 1 or occurrences[ak] != 1
                        or markets.get(rk) != markets[key] or ak not in markets or markets[ak] == markets[key]
                        or r[1:8] != p[1:8] or r[10] != "full_game" or r[14] or p[14]
                        or not 0 < r[11] < (num(line) or 0) < 5000 or not 0 < p[11] < 5000):
                    continue
                begins = self.refs[game][0]
                name = self.nba_player_ids[person][1]
                stamp = (self.nba_clocks[game], r[6])
                tip_time, fixture_time = re.fullmatch(clock, raw), re.fullmatch(clock, begins)
                if (name != r[4] or not r[7] or len(name.split()) < 2 or any(c in name for c in "+/&,")
                        or not all(re.fullmatch(r"[A-Z]{2,3}", team) for team in r[5:7])
                        or any(self.refs[x] != self.ladder_refs[x] for x in t[1:5])
                        or self.nba_period_clocks[key] != stamp or self.nba_clocks.get(ak) != stamp
                        or anchor[8] != begins or raw != root[8]
                        or not tip_time or not fixture_time or tip_time[1] != fixture_time[1]):
                    continue
                # _pp_row still validates the alternate and keeps its own ID,
                # side, line and player. Nothing here can enable a standard.
                self.nba_period_tips.add(key)
            except (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError):
                continue

    def _check_tips(self, rows, tips, at):
        """Same response, exact fixture, team and full player name. No player ID substitutions."""
        from history_point import paired

        singles, flagged = {}, {}
        for key, league, person, game, *rest in self.buffer:
            r = rows.get(key)
            player = self.refs.get(person)
            if (not r or key in self.nba_openers or key in self.nba_stat_tips or r[14]
                    or r[10] != "full_game" or not rest[-1] or not player
                    or player[4] != "NBA" or self.refs[league] != "NBA"):
                continue
            who = (r[2], r[1], r[4], r[5])
            if player[3] is False:
                singles.setdefault(who, set()).add(r[3])
            # A provider can flag a single player's entire full-game inventory
            # as combo. Only corroborate the already normalized individual if
            # the native player namespace, fixture, clock and opponent agree
            # independently for two distinct stats. Never use a pair as proof.
            elif (player[3] is True and person in self.nba_single_ids
                  and self.nba_clocks.get(game) and r[1] == timestamp(self.refs[game][0])
                  and self.nba_flagged_clocks.get(key) == (self.nba_clocks[game], r[6])
                  and os.getenv("SPORTS_PP_FLAGGED_ANCHOR_1226", "1") == "1"):
                flagged.setdefault((who, r[3]), set()).add(r[8])
        for (who, pid), stats in flagged.items():
            if len(stats) >= 2:
                singles.setdefault(who, set()).add(pid)
        for key in tips:
            r = rows.get(key)
            if not r:
                continue
            pair = paired.parse("nba", r, at)
            if pair:
                ids = [singles.get((r[2], r[1], name, team), set()) for name, team in pair[1]]
                if all(len(group) == 1 for group in ids) and ids[0].isdisjoint(ids[1]) and all(r[3] not in g for g in ids):
                    continue
            rows[key] = None
            self.drops["unresolved"] += 1

    def _check_halves(self, rows, halves, at):
        """Require the exact same-game FG pair and two unique kickers on this slate."""
        from history_point import paired

        singles, pairs = {}, {}
        for key, league, person, game, *_ in self.buffer:
            r = rows.get(key)
            player = self.refs.get(person)
            if (not r or r[10] != "full_game" or r[7] != "K" or not player or not player[1]
                    or not (player[4] == self.refs[league] == "NFL")
                    or not self.nfl_clocks.get(game) or self.nfl_clocks.get(key) != self.nfl_clocks[game]):
                continue
            if player[3] is False and not r[14] and r[8] == "kicking_points":
                singles.setdefault((r[2], r[1], r[4], r[5]), set()).add(r[3])
            elif player[3] is True and r[14]:
                pair = paired.parse("nfl", r, at)
                if pair and pair[0] == "field_goals":
                    pairs.setdefault((r[2], r[1], r[4], r[5], r[6]), []).append((r[3], pair[1]))
        for key in halves:
            r = rows.get(key)
            if not r:
                continue
            anchors = pairs.get((r[2], r[1], r[4], r[5], r[6]), [])
            if len(anchors) == 1:
                combo, components = anchors[0]
                ids = [singles.get((r[2], r[1], name, team), set()) for name, team in components]
                if (all(len(group) == 1 for group in ids) and ids[0].isdisjoint(ids[1])
                        and all(group.isdisjoint((combo, r[3])) for group in ids)):
                    continue
            rows[key] = None
            self.drops["unresolved"] += 1

    def punters(self, at):
        refs = self.punter_refs
        results = set()
        for league, person, game, duration, when, external in self.punter_slots:
            try:
                who, club, role, combo, sport = refs[person]
                start, status, away, home, cross, fixture = refs[game]
                kickoff = timestamp(start)
                if (sport == fixture == refs[league] == "NFL" and role == "P" and combo is False
                        and DURATIONS.get(refs[duration]) == "full_game" and status == "scheduled" and not cross
                        and kickoff and kickoff == timestamp(when) and kickoff > at and away and home and away != home
                        and club in (away, home) and external and external == self.nfl_clocks.get(game)):
                    results.add((kickoff, game[1], person[1], atom(who), club, home if club == away else away))
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
        return sorted(results)

    def records(self, at):
        pp = self.app == "prizepicks"
        self.nba_openers.clear()
        self.nba_period_tips.clear()
        tips = set() if pp and os.getenv("SPORTS_PP_NBA_COMBO_TIP", "1") == "1" else None
        single_tips = set() if pp and os.getenv("SPORTS_PP_NBA_SINGLE_TIP", "1") == "1" else None
        self.nba_stat_tips.clear()
        if single_tips is not None and self.nba_clocks:
            from . import pp_stat_clock
            self.nba_stat_tips = pp_stat_clock.confirmed(self)
        halves = set() if pp and os.getenv("SPORTS_PP_NFL_2H_COMBO", "1") == "1" else None
        groups = {k: {} for k in LEAGUES}
        for t in self.buffer:
            try:
                item = self._pp_row(t, at, tips=tips, halves=halves, single_tips=single_tips) if pp else self._ud_row(t, at)
                if not item:
                    continue
                lg, row = item
                d = groups[lg]
                if row[0] in d:
                    d[row[0]] = None
                    self.drops["ambiguous"] += 1
                else:
                    d[row[0]] = row
            except (KeyError, ValueError, TypeError, AttributeError, IndexError):
                self.drops["unresolved"] += 1
        if single_tips:
            self._check_single_tips(groups["nba"], single_tips)
        if tips:
            self._check_tips(groups["nba"], tips, at)
        if halves:
            self._check_halves(groups["nfl"], halves, at)
        for lg, rows in groups.items():
            if len(rows) <= LIMIT:
                yield lg, [r for r in rows.values() if r is not None]


def watch(app):
    return Observer(app) if enabled() else None


def _path(root, lg, book):
    if lg not in LEAGUES or book not in APPS:
        raise ValueError("unknown source")
    return Path(root) / ("listed-" + lg + "-" + book + ".json")


def save(observer, root, at):
    """Only called AFTER the owning validator has accepted and committed its whole response."""
    if observer is None or observer.failed:
        return
    try:
        if observer.app == "prizepicks":
            from . import pp_fixture_locks
            observer.fixture_caps = pp_fixture_locks.observe(observer, root, at)
            observer.closed_prices = {lg: {} for lg in LEAGUES}
        # Validate the independent standard quotes before their optional siblings.
        groups = list(observer.records(at))
        extras = observer.extra_groups(at) if getattr(observer, "ladder_buffer", None) else {}
        for lg, rows in groups:
            doc = dict(v=1, league=lg, book=observer.app, at=at, rows=rows, skipped=dict(observer.drops))
            if lg == "nfl" and getattr(observer, "punter_slots", None):
                if people := observer.punters(at):
                    doc["nfl_punters"] = people
            if extras.get(lg):
                try:
                    doc["ladders"] = ladders.pack(extras[lg], rows)
                except (TypeError, ValueError, OverflowError):
                    doc.pop("ladders", None)
                    doc["skipped"]["ladder_capacity"] = len(extras[lg])
            if observer.app == "prizepicks" and lg in observer.fixture_caps:
                pp_fixture_locks.constrain(doc, observer.fixture_caps[lg], observer.closed_prices[lg])
            image_rows = doc["rows"]
            if doc.get("ladders"):
                image_rows = image_rows + list(ladders.additional(doc, at))
            images = observer.pictures.images(lg, image_rows)
            if images:
                doc["images"] = images
            if observer.app == "prizepicks":
                try:
                    owners = observer.pictures.period_owners(lg, image_rows)
                    if owners and len(owners) <= board_images.MAX_PLAYERS:
                        doc["portrait_owners"] = owners
                except (KeyError, TypeError, ValueError, IndexError, AttributeError):
                    pass  # Optional pictures never suppress a validated quote.
            try:
                write(root, lg, observer.app, doc)
            except (OSError, ValueError, TypeError) as exc:
                import logging

                logging.getLogger(__name__).warning(
                    "Optional listings %s %s: %s", lg, observer.app, type(exc).__name__
                )
    except Exception as exc:
        import logging

        logging.getLogger(__name__).warning("Optional listings %s: %s", observer.app, type(exc).__name__)


def write(root, lg, book, doc):
    path = _path(root, lg, book)
    raw = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_BYTES and "portrait_owners" in doc:
        doc = {k: v for k, v in doc.items() if k != "portrait_owners"}
        raw = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_BYTES and "nfl_punters" in doc:
        doc = {k: v for k, v in doc.items() if k != "nfl_punters"}
        raw = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_BYTES and "ladders" in doc:
        doc = {k: v for k, v in doc.items() if k != "ladders"}
        doc["skipped"] = dict(doc.get("skipped") or {}, ladder_bytes=1)
        raw = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_BYTES and "images" in doc:
        raw = json.dumps({k: v for k, v in doc.items() if k != "images"}, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("oversize inventory")
    tmp = path.with_suffix(".part")
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def response(root, lg, now=None):
    """Return the valid book(s) even if their sibling file is unavailable. No DB work here."""
    from . import api_board, pp_slate, ud_slate

    now = time.time() if now is None else now
    parts = []
    for app, source in zip(APPS, (pp_slate, ud_slate)):
        if not enabled() or not source.enabled():
            continue
        try:
            path = _path(root, lg, app)
            if path.stat().st_size > MAX_BYTES:
                continue
            raw = api_board._read(path)
            head = json.loads(raw[: raw.index(b',"rows":')] + b"}")
            if (
                head["v"] == 1
                and head["league"] == lg
                and head["book"] == app
                and 0 <= now - head["at"] < pp_slate.MAX_AGE
            ):
                if app == "prizepicks" and b',"prior_locks":' in raw:
                    # Responses can cross the earlier lock while the file
                    # remains current. Older web builds lack the new proof check.
                    doc = json.loads(raw)
                    doc["rows"] = [r for r in doc["rows"] if ladders.current_clock(doc, r, now)]
                    if doc.get("ladders"):
                        doc["ladders"] = [pair for pair in doc["ladders"]
                                          if ladders.current_clock(doc, pair[0], now, group=True)]
                    raw = json.dumps(doc, separators=(",", ":")).encode()
                parts.append(raw)
        except (OSError, api_board.NotReady, KeyError, ValueError, TypeError):
            continue
    extra = b""
    if parts:
        try:
            path = Path(root) / ("listed-" + lg + "-stats.json")
            if path.stat().st_size <= 6_500_000:
                data = api_board._read(path)
                head = json.loads(data[: data.index(b',"series":')] + b"}")
                if head["league"] == lg and head["v"] == 1 and 0 <= now - head["at"] < 2400:
                    extra = b',"research":' + data
        except (OSError, api_board.NotReady, KeyError, ValueError, TypeError):
            pass
    return 200, b'{"books":[' + b",".join(parts) + b"]" + extra + b"}", "application/json"
