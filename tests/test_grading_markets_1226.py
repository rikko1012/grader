"""A score belongs to one provider, event and period. A pair needs both players."""
import json

import pytest

import grade_every as g
from history_point.paired import TYPES


def offer(n, sport="nba", stat="fantasy", app="prizepicks", label="Fantasy Score", period="full_game",
          name="One", team="AAA", mean=None):
    return {
        "sport": sport, "market": {"stat": stat, "stat_label": label, "period": period, "line_type": "standard"},
        "offer": {"line": 18.5, "offer_id": str(n), "platform": app, "over": {"offered": True}, "under": {"offered": True}},
        "event": {"id": "e", "start_utc": "2027-01-08T23:30:00Z", "status": "scheduled"},
        "player": {"key": name, "name": name, "team": team},
        "history": {"avg": mean, "l20": {"n": 15}} if mean is not None else {},
        "state": {"kind": "ok"}, "scout": {},
    }


def replay(*rows):
    body = json.dumps({"records": rows}).encode()
    out = json.loads(g.build(rows[0]["sport"], body, now=1798000000)[0])["records"]
    assert len(out) == len(rows)
    return [r["scout"] for r in out]


@pytest.mark.parametrize("sport", ["nba", "nfl", "cfb", "soccer", "dota", "nhl", "tennis"])
def test_even_when_two_apps_use_the_same_stat_name_the_scores_are_separate(sport):
    pp = offer(1, sport, mean=23)
    ud = offer(2, sport, app="underdog", mean=12)
    assert g.prop_key(pp) != g.prop_key(ud) and g.person(pp) != g.person(ud)
    for rows in [(pp, ud), (ud, pp)]:
        assert replay(*rows) == [replay(r)[0] for r in rows]
    assert replay(pp, ud)[0]["side"] == "over" and replay(pp, ud)[1]["side"] == "under"


def test_no_converting_pp_to_ud_or_full_game_to_period_without_game_stats():
    full = offer(1, "nfl", "pp_fantasy", mean=24)
    ud = offer(2, "nfl", "ud_7540d786231be34e", "underdog", "Fantasy Points")
    half = offer(3, "nfl", "pp_fantasy", period="first_half")
    q1 = offer(4, "nfl", "pp_fantasy", period="q1", mean=5)
    projected = replay(full, ud, half, q1)
    assert projected[0]["projection"] == 24
    assert all(row.get("projection") is None for row in projected[1:3])
    assert projected[3]["projection"] == 5


@pytest.mark.parametrize("mode", ["share", "payout", "books"])
def test_a_price_or_share_alone_is_not_a_fantasy_projection(mode):
    row = offer(1, sport="dota", stat="MAPS 1-2 Fantasy Points", app="underdog", label="Fantasy Points")
    if mode == "books":
        row["market_chance"] = {"p_over": .6, "p_under": .4, "sources": 2}
    else:
        row["offer"]["under"]["offered"] = False
        if mode == "share":
            row["history"] = {"l10": {"over": 6, "under": 4, "n": 10}}
    got, = replay(row)
    assert got["ap"] == mode
    assert got.get("projection") is None


@pytest.mark.parametrize("stat,periods,label", [
    ("q25_pass", 4, "Qtrs w/25+ Pass Yds"),
    (g.offer_stats.PASS_20, 4, "Qtrs w/20+ Pass Yds"),
    (g.offer_stats.PASS_30, 4, "Qtrs w/ 30+ Pass Yds"),
    ("q5_rush", 4, "Qtrs w/5+ Rush Yards"),
    ("h25_rec", 2, "Halves with 25+ Rec Yards"),
])
def test_segment_counts_are_bounded_and_pushes_are_separate(stat, periods, label):
    assert not g._is_yards(stat, label)
    assert g._is_yards("pass_yds", "Pass Yards")
    over = lambda m, line: g._over(m, line, "nfl", stat, label)
    assert over(periods, periods - .5) == 1
    assert over(0, .5) == 0
    assert over(periods / 2, periods / 2) == pytest.approx(.5)
    assert over(periods / 2, .5) == pytest.approx(1 - .5**periods)
    assert over(periods / 2, periods - .5) == pytest.approx(.5**periods)
    for p in (.05, .5, .93):
        mu = g._centre(p, periods - .5, "nfl", stat, label)
        assert 0 < mu < periods
        assert over(mu, periods - .5) == pytest.approx(p, abs=1e-6)
    assert g.typical(periods * 2, .5, "nfl", stat, label) == periods


@pytest.mark.parametrize("sport,label", [("nba", "3PTM"), ("nfl", "Punts (Combo)"), ("nfl", "Kicking Points (Combo)"),
                                        ("nfl", "PAT Made (Combo)"), ("nfl", "INT (Combo)")])
def test_verified_pair_metadata_and_both_legs_required(sport, label):
    (slug, stat), = [(slug, stat) for (sp, slug, text), stat in TYPES.items() if sp == sport and text == label]
    a = offer(1, sport, stat, label=stat, mean=12)
    b = offer(2, sport, stat, label=stat, name="Two", team="BBB", mean=11)
    both = offer(3, sport, slug, label=label, name="One + Two", team="AAA/BBB")
    joined = replay(a, b, both)[-1]
    assert joined["projection"] == 23
    assert "two individual projections" in joined["validation"]["detail"]
    assert replay(a, both)[-1].get("projection") is None
    both["market"]["stat"] = "unrelated"
    assert replay(a, b, both)[-1].get("projection") is None
    both["market"]["stat"] = slug
    both["player"]["name"] = "One + One"
    assert replay(a, b, both)[-1].get("projection") is None


@pytest.mark.parametrize("stat,label",[("pass_yds","Pass Yards"), ("rush_yds","Rush Yards"), ("rec_yds","Receiving Yards")])
def test_cfb_pair_requires_both_verified_people_and_same_event(stat,label):
    a=offer(1,"cfb",stat,label=label,mean=21)
    b=offer(2,"cfb",stat,label=label,name="Two",team="BBB",mean=13)
    both=offer(3,"cfb","combo_"+stat,label=label+" (Combo)",name="One + Two",team="AAA/BBB")
    for r in [a,b,both]:
        r["event"]["id"]="cfb:espn:40501"
    a["player"]["key"]="cfb:espn:92"
    b["player"]["key"]="cfb:espn:95"
    assert replay(a,b,both)[-1].get("projection") is None
    both["pair_verified"]=["cfb:espn:92","cfb:espn:95"]
    assert replay(a,b,both)[-1]["projection"]==pytest.approx(34)
    assert replay(both,b,a)[0]["projection"]==pytest.approx(34)
    both["pair_verified"].reverse()
    assert replay(a,b,both)[-1].get("projection") is None
    both["pair_verified"].reverse()
    b["event"]["id"]="cfb:espn:40788"
    assert replay(a,b,both)[-1].get("projection") is None
