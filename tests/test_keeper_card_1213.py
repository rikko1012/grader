import json
import workspace_expansion as w
from tests.test_board_coverage_1212 import boards, _Srv  # noqa: F401


def test_keeper_pair_uses_only_its_two_goalkeepers_and_exact_fixture(boards):  # noqa: F811
    doc = boards["soccer"]
    one = doc["offers"][0]
    facts = doc["research"][w._key(one)]
    one.update(player="Alfa", stat="saves", label="Goalie Saves")
    two = dict(one, offer_id="second", player_id="second", player="Beta")
    other = dict(two, offer_id="extra", player_id="other", event_id="other")
    duo = dict(
        one,
        offer_id="combo",
        player_id="group",
        player="Alfa + Beta",
        stat="goalie_saves_combo",
        label="Goalie Saves (Combo)",
        sides={"over": {"multiplier": None}},
    )
    doc["offers"] = [one, two, other, duo]
    doc["research"] = {
        w._key(o): dict(
            facts,
            identity=dict(facts["identity"], player_id=o["player_id"]),
            games=[dict(g, value=i) for g in facts["games"]],
        )
        for i, o in enumerate(doc["offers"], 3)
    }
    srv = _Srv()
    board = w.snapshot(srv, "soccer")
    rows = json.loads(board["body"])["records"]
    combo = next(r for r in rows if r["market"]["stat"] == "goalie_saves_combo")
    assert combo["view_only"] and not combo["slip_ok"]
    assert combo["offer"]["over"]["offered"] and not combo["offer"]["under"]["offered"]
    assert combo["history"]["l10"] is None and combo["scout"]["p_side"] is None
    status, d = w.line_doc(srv, "soccer", "prizepicks", combo["offer"]["offer_id"])
    assert status == 200
    assert "3.00 saves per match" in json.dumps(d) and "4.00 saves per match" in json.dumps(d)
    assert "5.00 saves per match" not in json.dumps(d)
