"""NBA full-game ladder evidence remains display-only across board, card and expiry."""
from copy import deepcopy
import json

import pytest

import grade_every as g
from tests.test_alternate_evidence_1228 import stamp
from tests.test_grade_every_1223 import NOW, body, on, read, row  # noqa: F401


def rung(stat="turnovers"):
    # Captured 12/28 Zion 2.5 TO and Barrett 9.5 RA. Use fixture IDs for the offer and rebase the clock.
    label, line, point, wins, pid, kind = (
        ("Turnovers", 2.5, 2.43, [2, 5, 8], "4395628", "demon") if stat == "turnovers" else
        ("Rebs+Asts", 9.5, 10.51, [3, 6, 11], "4395625", "goblin"))
    rec = row(app="prizepicks", line=line, stat=stat, lt=kind, under=None, slip_ok=False, view_only=True,
              inventory_only=True, research_only=True, price_ladder_only=True, inventory_until=NOW+120,
              scout={"read_rev": "line-only", "units": 0}, point_estimate=dict(
                  model="history-p1", through=stamp(NOW-86400)[:10], n=20, projection=point))
    rec["player"].update(id="nba:player:espn:"+pid, key="nbaplayerespn"+pid, team="NOP", opponent="TOR")
    if stat == "ra":
        rec["player"].update(team="TOR", opponent="NOP")
    rec["event"].update(id="nba:espn:401910207", id_kind="canonical", teams=["NOP", "TOR"])
    rec["key"] = f"nba:espn:401910207|nbaplayerespn{pid}|{stat}|full_game|{line}"
    rec["market"]["stat_label"] = label
    rec["offer"].update(seen_at=stamp(NOW-60), revision_kind="exact", revision="r1")
    rec["history"] = {"scope": "full_game"}
    for n, over in zip((5, 10, 20), wins):
        rec["history"][f"l{n}"] = dict(n=n, over=over, under=n-over, push=0)
    return rec


@pytest.mark.parametrize("stat,p", [("turnovers", 12/28), ("ra", 15/28)])
def test_form_on_the_offered_over_only_never_funds_slips(stat, p, monkeypatch):
    rec = rung(stat)
    raw, doc = body(rec), json.dumps(dict(record=rec)).encode()
    card = json.loads(g.card_body("nba", "prizepicks", "o1", doc))["record"]
    board = read(g.board_body("nba", raw))["o1"]
    for out in (card, board, g.member_row("nba", rec), g.view(board)):
        s = out["scout"]
        assert s["projection"] == rec["point_estimate"]["projection"]
        assert s["validation"]["kind"] == "alternate_history"
        assert s["p_side"] == s["p_over"] == round(p, 6) and s["p_under"] is None
        assert s["side"] == "over" and s["grade"] is None and s["hold"]["code"] == "std_line"
        assert s["units"] == s["units_model"] == 0 and out["view_only"] and not out["slip_ok"]
    assert not g.for_slips("nba", [board])[0]["slip_ok"]
    monkeypatch.setattr(g.time, "time", lambda: NOW+120)
    assert g.view(board)["scout"]["p_side"] is None
    assert json.loads(g.card_body("nba", "prizepicks", "o1", doc))["record"]["scout"]["p_side"] is None


def test_mismatched_period_terms_or_receipt_remain_held():
    rec = rung()
    for field, value in [("market.stat_label", "Rebs+Asts"), ("offer.over.offered", False),
                         ("offer.under.offered", True), ("history.l10.over", 11), ("price_pending", True),
                         ("event.status", "cancelled"), ("history_until", NOW), ("inventory_only", False),
                         ("offer.seen_at", stamp(NOW+1)), ("offer.expires_at", stamp(NOW)),
                         ("event.lock_utc", stamp(NOW)), ("scout.chance_withheld", True)]:
        bad = deepcopy(rec)
        *fields, last = field.split(".")
        node = bad
        for key in fields:
            node = node[key]
        node[last] = value
        assert not g.view(bad)["scout"].get("model_grade"), field
    rec["market"]["period"] = rec["history"]["scope"] = "q1"
    rec["key"] = rec["key"].replace("full_game", "q1")
    assert g.view(rec)["scout"].get("p_side") is None


def test_tie_retains_form_only():
    rec = rung()
    rec["history"]["l20"].update(over=10, under=10)
    s = g.view(rec)["scout"]
    assert s["projection"] == 2.43 and s["side"] is s.get("model_grade") is s["p_side"] is None
    assert s["units"] == 0
