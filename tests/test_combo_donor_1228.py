"""A two-player projection is an estimate borrowed from both players."""
import json
from datetime import timedelta

import pytest

import grade_every as ge
from tests.test_grade_donor_clock_1228 import clock
from tests.test_grade_every_1223 import body, hist, read, row


@pytest.mark.parametrize("first", [0, 1])
def test_two_player_form_keeps_earlier_source_deadline(clock, first):
    def yards(n, player, team, line, avg):
        r = row(n, sport="nfl", app="prizepicks", stat="rush_yds", line=line, player=player, history=hist(10, 10, avg))
        r["player"]["team"] = team
        return r

    sources = [yards(1, "p1", "T", 60.5, 62.), yards(2, "p2", "T2", 40.5, 41.)]
    duo = row(3, sport="nfl", app="prizepicks", stat="pp_combo_x", line=99.5, player="duo")
    duo["player"].update(name="p1 + p2", team="T/T2")
    duo["market"]["stat_label"] = "Rush Yards (Combo)"
    for n, r in enumerate([*sources, duo]):
        r["event"]["start_utc"] = r["event"]["lock_utc"] = (clock.at+timedelta(hours=5)).isoformat()
        r["offer"].update(seen_at=clock.at.isoformat(), expires_at=(clock.at+timedelta(seconds=7 if n == first else 80)).isoformat())
    raw = body(*sources, duo, sport="nfl")
    full = ge.board_body("nfl", raw)
    prior = read(full)["o3"]
    assert prior["scout"]["projection"] == 103 and prior["scout"]["ap"] == "form"
    expected = clock.at.timestamp()+7
    assert ge.cache_limits("nfl", full)[0] == expected
    assert prior["scout"].get("donor_until") == expected
    card = json.dumps(dict(record=duo)).encode()
    assert json.loads(ge.card_body("nfl", "prizepicks", "o3", card))["record"]["scout"]["p_side"]
    clock.at += timedelta(seconds=7)
    for r in (ge.member_row("nfl", duo), ge.member_row("nfl", prior),
              json.loads(ge.card_body("nfl", "prizepicks", "o3", card))["record"],
              read(ge.board_body("nfl", raw))["o3"]):
        assert r["scout"].get("projection") is None and r["scout"].get("p_side") is None
