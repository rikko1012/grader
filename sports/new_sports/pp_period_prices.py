"""Optional, separately budgeted period tabs in the existing combined PP read."""
import os
import re
import zipfile
import zlib

from offer_contracts import new_sports_prices as wire


# Exact combination of tab, player league, fixture league, provider and duration.
TABS = {"nhl": ("227", "NHL1P", "NHL", "1P", "first_period"),
        "cfb": ("184", "CFB1H", "NCAAFB", "1st Half", "first_half")}
LABELS = {
    "nhl": {"Shots On Goal": ("SOG", ("F","D")), "Assists": ("Assists", ("F","D")),
            "Goals": ("Goals", ("F","D")), "Points": ("Points", ("F","D"))},
    "cfb": {"Pass Yards": ("Pass Yards", ("QB",)), "Rush Yards": ("Rush Yards", ("RB","QB")),
            "Receiving Yards": ("Rec Yards", ("WR","TE","RB"))},
}
REFS = ("game", "league", "duration", "stat_type", "projection_type", "new_player")
BAD = (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError)
MAX_ROWS = 4000
MAX_PART = 6_000_000
DURATION_IDS = {"nhl": "502", "cfb": "714"}
STAT_IDS = {"Shots On Goal": "30", "Goals": "29", "Points": "19", "Assists": "20",
            "Pass Yards": "16", "Rush Yards": "15", "Receiving Yards": "17"}


enabled = wire.periods_on


class Capture:
    """An incomplete optional partition never invalidates a primary league."""
    def __init__(self, factory):
        self.parts = {tab[0]:factory() for tab in TABS.values()}
        self.refs = {k:set() for k in self.parts}
        self.teams = set()
        self.bad = set()

    def offer(self, lid, row):
        if lid not in self.parts or lid in self.bad:
            return
        try:
            part = self.parts[lid]
            if part.count >= MAX_ROWS:
                raise ValueError
            for key in REFS:
                ref = row["relationships"][key]["data"]
                if ref["type"] != key or not ref["id"] or len(str(ref["id"])) > 32:
                    raise ValueError
                self.refs[lid].add((key, str(ref["id"])))
            part.add("data", row)
            if part.size > MAX_PART:
                raise ValueError
        except BAD:
            self.bad.add(lid)

    def included(self, ref, row):
        for lid, part in self.parts.items():
            if lid not in self.bad and ref in self.refs[lid]:
                try:
                    part.add("included", row)
                    if part.size > MAX_PART:
                        raise ValueError
                except BAD:
                    self.bad.add(lid)
                if ref[0] == "new_player" and len(self.teams) < 512:
                    try:
                        team = row["relationships"]["team_data"]["data"]
                        if team["type"] == "team":
                            self.teams.add(("team", str(team["id"])))
                    except BAD:
                        pass  # A missing team link only withholds the portrait.

    def team_labels(self, teams):
        return {key[1]: [teams[key].get(k) for k in ("abbreviation", "market", "name")]
                for key in sorted(self.teams) if teams.get(key)}

    def complete(self):
        return {k:v for k,v in self.parts.items() if v.count and k not in self.bad}


def confirmed(sport, row, inc, conflicts):
    """Check each provider assertion before removing the exact duration suffix."""
    try:
        lid, league, provider, duration, scope = TABS[sport]
        a, links, ids = row["attributes"], {}, {}
        for name in REFS:
            obj = row["relationships"][name]["data"]
            k = name, str(obj["id"])
            if obj["type"] != name or not re.fullmatch(r"[1-9][0-9]{0,19}", k[1]) or k in conflicts:
                return
            links[name] = inc[k]["attributes"]
            ids[name] = k[1]
        game, p = links["game"], links["new_player"]
        m = game["metadata"]
        pair = [m["game_info"]["teams"][side]["abbreviation"] for side in ("away","home")]
        opp, = [t for t in pair if t != p["team"]]
        stat = a["stat_type"]
        label, roles = LABELS[sport][stat]
        if (row.get("type") == "projection" and re.fullmatch(r"[1-9][0-9]{0,19}", str(row["id"]))
                and ids["league"] == lid and ids["duration"] == DURATION_IDS[sport]
                and ids["stat_type"] == STAT_IDS[stat] and ids["projection_type"] == "2"
                and links["league"]["name"] == p["league"] == league and str(p["league_id"]) == lid
                and links["duration"]["name"] == duration and links["stat_type"]["name"] == stat
                and a["stat_display_name"] == label and p["position"] in roles and p["combo"] is False
                and a["projection_type"] == links["projection_type"]["name"] == "Single Stat"
                and game["status"] == m["status"] and game["status"] in ("scheduled", "created")
                and m["league_name"] == sport.upper() and a["league_ppid"] == provider
                and a["game_id"] == m["game_id"] == game["external_game_id"]
                and re.fullmatch(provider + r"_game_[A-Za-z0-9_-]{1,100}", a["game_id"])
                and wire.number(a["line_score"]) and a["line_score"] > 0 and not a.get("discount")
                and a["event_type"] == "team_with_duration" and opp and a["description"] == opp + " " + duration
                and a["is_live"] is game["is_live"] is False and a["in_game"] is a["is_promo"] is False
                and game.get("end_time") is a.get("end_time") is None
                and wire.ts(a["start_time"]) == wire.ts(game["start_time"])
                and a["odds_type"] in ("demon", "goblin") and a["allowed_wager_types"] == "over"):
            return scope, opp
    except BAD:
        return


def merge(parsed, sport, snap, standard, parser, *, art=None):
    """Keep main captures intact. No optional group can consume a primary slot."""
    if sport not in TABS or not enabled():
        return {}
    lid, name = TABS[sport][:2]
    listed = (getattr(snap,"header",{}).get("listed") or {}).get(lid)
    if (not isinstance(listed, (list,tuple)) or len(listed) != 2
            or type(listed[1]) is not int or not 0 < listed[1] <= 100000):
        return {}
    result = dict(received=listed[1], prices=0, groups=0, rejected=0, unavailable=listed[1], capacity=0)
    try:
        from .price_options import _encode
        if listed[0] != name or listed[1] > MAX_ROWS or snap.header["counts"].get(lid) != listed[1]:
            return result
        body = snap.league(lid)
        ids = {str(r["id"]) for r in body["data"]}
        if (len(ids) != len(body["data"]) or len(ids) != listed[1]
                or any(str(r["id"]) in ids for r in standard["data"])):
            return result
        labels = {}
        if sport == "cfb":
            from . import college_fixture
            try:
                labels = college_fixture.cfb_half_labels(parsed["offers"], standard, body, snap.observed)
            except BAD:
                pass  # Missing identity support must never remove a quote.
        separate = parser(body, sport, snap.observed, league=lid, period_tab=True,
                          **({"half_labels": labels} if labels else {}))
        block = separate.get("research_prices") or {}
        if separate["offers"] or block.get("main"):
            return result
        if not block.get("other"):
            if separate.get("period_capacity"):
                result.update(capacity=separate["period_capacity"], unavailable=0,
                              rejected=listed[1]-separate["period_capacity"])
            elif not separate["excluded"].get("alternate_line"):
                result.update(rejected=listed[1], unavailable=0)
            return result
        main = parsed.get("research_prices") or dict(block,other=[])
        if main["seen"] != block["seen"]:
            return result
        valid = sum(len(lines[1]) for _,lines,_ in block["other"]) + separate.get("period_capacity",0)
        free = min(wire.MAX_WIRE - len(_encode(main)) - 256,
                   16 * 1024 * 1024 - len(_encode(parsed)) - 1024)
        tail = []
        for item in block["other"][:wire.MAX_PERIOD_GROUPS]:
            free -= len(_encode(item)) + 1
            if free < 0:
                break
            tail.append(item)
        kept = sum(len(lines[1]) for _,lines,_ in tail)
        result.update(prices=kept, groups=len(tail), capacity=valid-kept,
                      rejected=listed[1]-valid, unavailable=0)
        if tail:
            parsed["research_prices"] = dict(main,other=main["other"]+tail,period=dict(result))
            if art is not None:
                try:
                    from . import player_images
                    if player_images.price_photos_on(os.environ):
                        art.extend(player_images.period_photos(sport, standard, body, snap.portrait_teams(),
                                                              tail, block["seen"]).items())
                except Exception:
                    pass  # Display-only evidence never changes price eligibility.
    except BAD + (OSError, zlib.error, zipfile.BadZipFile):
        pass
    return result
