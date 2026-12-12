from sports.new_sports import member
from sports.tests.test_new_sports_shadow_1211 import NOW, build, iso, offer
from sports.tests.test_new_sports_member_1211 import source_ok
import workspace_newsports as web


def test_exact_research_card_with_no_estimate(tmp_path, monkeypatch):
    build(tmp_path, [offer(line=16)])
    source_ok(tmp_path, "wnba", NOW)
    row, = member.build(tmp_path, "wnba", now=iso(NOW))["rows"]
    r = web._record(row, "wnba")
    assert r["history"]["l10"] == {"n": 10, "over": 0, "under": 0, "push": 10}
    assert r["scout"]["grade"] is None and r["scout"]["p_side"] is None and not r["slip_ok"]
    rid = row["row_id"]
    monkeypatch.setitem(web._SNAP, "wnba", {"index": {("prizepicks", rid): {"row": row, "rec": r}}})
    monkeypatch.setattr(web.time, "time", lambda: NOW.timestamp())
    code, card = web.line_doc(None, "wnba", "prizepicks", rid)
    assert code == 200 and card["forecast"] is None
    assert card["history"]["avg"] == 16 and len(card["history"]["series"]) == 10
    assert card["history"]["series"][0]["opponent"] == "BBB"
    for bad in ({"scope": "map1"}, {"stat": "assists"}, {"player_id": "nhl:123"}):
        changed = dict(row, research_log=dict(row["research_log"], **bad))
        assert web._record(changed, "wnba")["history"]["l10"] is None
