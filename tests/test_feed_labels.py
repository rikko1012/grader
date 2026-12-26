"""Exact stat labels and the sides each feed really offers (2026-10-14 owner items 4b / 6). The fixtures are CAPTURED
SAMPLES of the live Underdog and PrizePicks feeds (2026-10-14 ~17:00 UTC), trimmed; synthetic variants are labelled."""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import prizepicks as PP
import underdog as UD

FX = Path(__file__).parent / "fixtures"
PP_BODY = json.loads((FX / "prizepicks_cs2_2026-10-14.json").read_text(encoding="utf-8"))
UD_BODY = json.loads((FX / "underdog_cs2_2026-10-14.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 10, 14, 17, 0, tzinfo=timezone.utc)


def test_underdog_live_codes_are_graded_exactly():
    rows = UD.parse(copy.deepcopy(UD_BODY))
    assert rows and {r["scope"] for r in rows} == {"12"}
    assert {r["prop"] for r in rows} <= {"kills", "hs"} and "hs" in {r["prop"] for r in rows}


def test_underdog_unsupported_labels_stay_unsupported():
    body = copy.deepcopy(UD_BODY)
    base = body["over_under_lines"][0]
    variants = [("kills", "Kills"),                                   # no map set: not assumed Maps 1-2 any more
                ("awp_kills_on_maps_1_2", "AWP Kills on Maps 1+2"),
                ("kills_plus_assists_on_maps_1_2", "Kills + Assists on Maps 1+2"),
                ("kills_on_map_2", "Kills on Map 2"),
                ("kills_on_maps_1_2_3_4", "Kills on Maps 1+2+3+4"),
                ("kills_on_maps_1_2", "Kills on Maps 1+2+3"),
                ("kills_on_maps_1_2_3", "Kills on Map 1")]
    for code, label in variants:                                     # SYNTHETIC label variants of a captured line
        ln = copy.deepcopy(base)
        ln["over_under"]["appearance_stat"].update(stat=code, display_stat=label)
        body["over_under_lines"] = [ln]
        assert UD.parse(copy.deepcopy(body)) == [], (code, label)
    ln = copy.deepcopy(base)
    ln["over_under"]["appearance_stat"].update(stat="kills_on_maps_1_2_3", display_stat="Kills on Maps 1+2+3")
    body["over_under_lines"] = [ln]
    assert [r["scope"] for r in UD.parse(copy.deepcopy(body))] == ["123"]     # its own scope, never Maps 1-2


def test_cs2_never_admits_the_same_kill_code_from_another_esport():
    assert UD.parse(json.loads((FX / "underdog_dota_2026-12-03.json").read_text(encoding="utf-8"))) == []
    for change in (dict(sport_id="LOL"), dict(sport_id="VAL"), dict(sport_id="ESPORTS"),
                   dict(match_type="SoloGame"), dict(match_id="unrelated")):
        body = copy.deepcopy(UD_BODY)
        for item in body["over_under_lines"]:
            item["over_under"]["appearance_stat"].update(change)
        assert not UD.parse(body)
    body = copy.deepcopy(UD_BODY)
    for player in body["players"]:
        player["team_id"] = "stale-profile"
    assert UD.parse(body) == UD.parse(UD_BODY)


def _pp_rows():
    return PP.rows_from(PP.parse_direct(copy.deepcopy(PP_BODY), NOW))


def test_prizepicks_live_labels_map_exactly_and_map3_stays_unsupported():
    recs = PP.parse_direct(copy.deepcopy(PP_BODY), NOW)
    stats = {r["stat"]: (r["market"], r["maps"]) for r in recs}
    assert stats["MAPS 1-2 Kills"] == ("kills", "1-2") and stats["MAP 1 Headshots"] == ("headshots", "1")
    assert stats["MAP 3 Kills"] == ("kills", "3")
    rows = _pp_rows()
    assert rows and all(r["scope"] in ("12", "1", "123") for r in rows)
    assert not any(r["stat_label"].startswith("MAP 3") for r in rows)          # Map 3-only lines are not graded


def test_prizepicks_sides_come_from_the_feed():
    recs = PP.parse_direct(copy.deepcopy(PP_BODY), NOW)
    std = [r for r in recs if r["odds_type"] == "standard"]
    marked_over = [r for r in std if "allowed_wager_types: over)" in r["direction_basis"]]
    adj = [r for r in recs if r["odds_type"] in ("goblin", "demon")]
    # owner 2026-10-18 / 2026-12-01: the app takes Less on standard lines the feed marks 'over' - both sides offered
    assert marked_over and std and all(r["higher"] == 1.0 and r["lower"] == 1.0 for r in std)
    assert adj and all(r["lower"] is None and "Less not confirmed" in r["direction_basis"] for r in adj)
    rows = {r["market_id"]: r for r in PP.rows_from(recs)}
    for r in recs:
        if r["line_id"] in rows:
            assert rows[r["line_id"]]["under_available"] is (r["lower"] is not None)


def test_backup_copy_is_re_read_from_its_raw_label():
    """The scraper's copy (prop_lines) keeps its own market / maps fields; they must agree with the raw stat label read by
    the same exact rule, else the line is not graded (SYNTHETIC records modelled on the copy's columns)."""
    good = {"line_id": "1", "player": "p", "team": "t", "opponent": "o", "start_time": NOW, "market": "kills", "maps": "1-2",
            "line": 30.5, "odds_type": "standard", "higher": 1.0, "lower": None, "stat": "MAPS 1-2 Kills"}
    assert len(PP.rows_from([good])) == 1 and PP.rows_from([good])[0]["under_available"] is False
    for bad in (dict(good, stat="MAPS 1-2 AWP Kills"), dict(good, stat="MAP 3 Kills", maps="3"),
                dict(good, maps="1"), dict(good, market="headshots"), dict(good, stat=None)):
        assert PP.rows_from([bad]) == [], bad



def test_prizepicks_verified_side_applies_to_that_exact_fresh_offer_only():
    from datetime import datetime, timedelta, timezone
    import prizepicks
    feed = prizepicks.directions({"over"}, "goblin")                    # a standard line now offers both sides anyway
    at = datetime(2026, 10, 18, 3, 30, tzinfo=timezone.utc)
    start = datetime(2026, 10, 18, 11, 30, tzinfo=timezone.utc)
    assert feed["lower"] is None                                         # the feed's rule stands everywhere else
    ok = prizepicks.verified_sides("15870993", 16, feed, start=start, now=at)
    assert ok["lower"] == 1.0 and "this offer only" in ok["direction_basis"] and "opened this offer" in ok["direction_basis"]
    stated = prizepicks.verified_sides("15870992", 16, feed, start=start, now=at + timedelta(hours=1))
    assert "not individually opened" in stated["direction_basis"]
    assert prizepicks.verified_sides("15870993", 16.5, feed, start=start, now=at)["lower"] is None        # moved line
    assert prizepicks.verified_sides("99999999", 16, feed, start=start, now=at)["lower"] is None          # other id
    assert prizepicks.verified_sides("15870993", 16, feed, status="suspended", start=start, now=at)["lower"] is None
    assert prizepicks.verified_sides("15870993", 16, feed, start=start, now=at, live=True)["lower"] is None
    assert prizepicks.verified_sides("15870993", 16, feed, start=start, now=at + timedelta(hours=7))["lower"] is None  # stale
    assert prizepicks.verified_sides("15870993", 16, feed, start=at, now=at + timedelta(minutes=1))["lower"] is None   # started


def test_prizepicks_standard_line_offers_both_sides_whatever_the_feed_marks():
    import prizepicks
    for w in ("over", ["over"], {"over"}, "under_or_over", None):
        d = prizepicks.directions(w, "standard")
        assert d["higher"] == 1.0 and d["lower"] == 1.0, w
        assert prizepicks.directions(w, "promo")["lower"] == 1.0
    assert prizepicks.directions("under_or_over", "demon")["lower"] == 1.0          # adjusted line: feed sides when sent
    assert prizepicks.directions("over", "goblin")["lower"] is None
    assert prizepicks.directions(None, "demon")["lower"] is None
    assert prizepicks.directions("over", "standard", adjusted=True)["lower"] is None
