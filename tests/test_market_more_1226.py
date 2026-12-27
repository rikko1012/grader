"""Extra markets go through the same membership and price controls as /board."""
from types import SimpleNamespace

import pytest
import workspace_api as api
import workspace_expansion
from tests.test_expansion_ladder_1226 import data  # noqa: F401


def get(**q):
    h = SimpleNamespace(send=lambda status, data: (status, data))
    return api.get_market_more(h, None, dict({"sport":"soccer"}, **q), 1, False, None)


@pytest.mark.parametrize("allow", [False, True])
def test_only_allowed_sports(data, monkeypatch, allow):
    monkeypatch.setattr(api,"access",lambda *a: {"soccer":allow})
    monkeypatch.setattr(workspace_expansion,"snapshot",lambda *a:pytest.fail("read before access check"))
    assert get(sport="dota")[0] == 404
    if not allow:
        assert get()[0] == 404
    else:
        for bad in (dict(limit="0"),dict(offset="-1"),dict(offset="18001"),dict(offset="nan"),
                    dict(limit="49"),dict(stat="x"*81),dict(player="x\t"),dict(limit=True)):
            assert get(**bad)[0]==400


def test_paged_index_respects_side_and_filters(data,monkeypatch):
    monkeypatch.setattr(api,"access",lambda *a: {"soccer":True})
    _, now, build = data
    snap,_ = build()
    code, res = get(stat="Shots On Target",limit="1")
    assert code==200 and res["total"]==2 and res["next_offset"]==1
    second=get(stat="shots_on_target",offset="1")[1]
    assert second["next_offset"] is None and second["records"]!=res["records"]
    person=get(player="eva")[1]
    assert person["total"]==1
    row, = person["records"]
    assert row["player"]["name"]=="Éva Key" and row["price_ladder_only"]
    assert not row["slip_ok"] and not row["scout"].get("units")
    # The lower, over-only Goblin is excluded from soccer. The remaining
    # 3.5 Demon in this feed has both sides and is comparison-only.
    assert row["market"]["line_type"] == "demon" and row["offer"]["line"] == 3.5
    assert row["offer"]["under"]["offered"] and row["offer"]["over"]["offered"]
    assert not set(row).intersection({"rungs","raw","token","facts"})
    assert not snap["index"].get(("prizepicks",row["offer"]["offer_id"]))
    monkeypatch.setattr(workspace_expansion.time,"time",lambda:now+100)
    assert not get(player="eva")[1]["records"]


def test_cannot_upgrade_a_comparison_with_a_stale_grade(data,monkeypatch):
    import gen_sports
    import every_track
    import slip_quality
    monkeypatch.setattr(api,"access",lambda *a: {"soccer":True})
    _,now,build=data
    build()
    row=get(player="eva")[1]["records"][0]
    row["scout"].update(grade="A+",side="over",p_side=.90,units=2,hold=None,ga="ga-1",sizing={"manual":True})
    row["offer"]["under"]["offered"]=True
    row["state"]={"kind":"ok"}
    assert not gen_sports.letter_ok(row)
    assert not every_track.member_record(None,"soccer",row)
    assert every_track.settle_of(row,{"x":None},"over")["kind"] is None
    assert slip_quality.exclusion(row,now,research_ok=True,relaxed=True)=="no_stake"
    got={"rec":row,"x":None,"snap":{}}
    monkeypatch.setattr(every_track,"_find",lambda *a:got)
    leg=dict(sport="soccer",book="prizepicks",row_id=row["offer"]["offer_id"],side="over")
    assert every_track.picked(None,leg,now)["ok"] is False
