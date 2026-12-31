"""End-to-end in-memory checks for the published PP ladder and detail cards."""
import json
from copy import deepcopy

import pytest

from history_point import ladders
import grade_every as grade
import workspace_listings as w
import workspace_ladders as menu
from tests.test_fantasy_parts_view_1226 import source, NOW, PP, UD, clock  # noqa: F401


def slate(sport="nba", standard=True):
    src = source(lg=sport)
    book = src["books"][0]
    seed = book["rows"][0]
    offers = []
    for key, cut, kind, mask in (("easier-one", 10.5,"goblin",1), ("harder",30.5,"demon",3),
                                 ("highest",43.6,"demon",2)):
        row = seed[:]
        row[0], row[11:14] = key, [cut, True if mask & 1 else None, True if mask & 2 else None]
        offers.append((kind,row))
    if not standard:
        book["rows"] = []
    book["ladders"] = ladders.pack(offers,book["rows"])
    return src


def doc(view,id):
    status, wire = w.line(view,PP,id)
    assert status == 200
    assert b'"native"' not in wire and b'"easier-one"' not in wire
    return json.loads(wire)


@pytest.mark.parametrize("sport",["nba","nfl"])
@pytest.mark.parametrize("ordinary",[True,False])
def test_each_rung_opens_real_offer_recounts_at_price_and_retains_verified_fantasy(sport,ordinary):
    src = slate(sport,ordinary)
    view = w.build(sport,None,src,NOW)
    lead, = json.loads(view["body"])["records"]
    assert lead["market"]["line_type"] == ("standard" if ordinary else "demon")
    assert lead["offer"]["line"] == (19.5 if ordinary else 30.5)
    original = doc(view,lead["offer"]["offer_id"])
    assert len(original["price_ladder"]) == 3
    assert ("primary_offer_id" in original) == ordinary
    ids = set()
    revisions = set()
    for q in original["price_ladder"]:
        rid = q["offer_id"]
        card = doc(view,rid)
        rec = card["record"]
        assert rec.get("price_ladder_only") and rec["view_only"] and not rec["slip_ok"]
        assert rec["scout"]["units"] == 0.0 and not rec["scout"]["grade"]
        assert rec["offer"]["over"]["offered"] is q["over"]
        assert rec["offer"]["under"]["offered"] is q["under"]
        assert all(rec["offer"][s]["payout"] is None for s in ("over","under"))
        assert rec["offer"]["line"] == q["line"]
        assert q["line_type"] == rec["market"]["line_type"]
        assert card["price_ladder"] == original["price_ladder"]
        assert card["history"]["fantasy"] == original["history"]["fantasy"]
        assert card["history"]["series"] == original["history"]["series"]
        assert card["history"]["series"][0]["parts"]
        g = card["history"]["series"]
        assert card["history"]["tally"] == dict(n=len(g),push=sum(x["value"] == q["line"] for x in g),
            under=sum(x["value"] < q["line"] for x in g), over=sum(x["value"] > q["line"] for x in g))
        assert w.line(view,UD,rid) is None
        ids.add(rid)
        revisions.add(rec["offer"]["revision"])
    assert len(ids)==len(revisions)==3
    assert view["stats"][PP]["ladders"]["lines"] == 3


def test_unavailable_or_moved_rung_cannot_reopen_old_card_or_borrow_its_price(monkeypatch):
    src = slate()
    first = w.build("nba",None,src,NOW)
    q = doc(first,next(iter(first["cards"]))[1])["price_ladder"][0]
    assert doc(first,q["offer_id"])["record"]["offer"]["line"] == 10.5
    for i, change in ((2,11.5),(1,"demon"),(3,3)):
        newer = deepcopy(src)
        newer["books"][0]["ladders"][0][1][0][i]=change
        new = w.build("nba",None,newer,NOW)
        assert w.line(new,PP,q["offer_id"]) is None
    monkeypatch.setattr(w.time,"time",lambda: NOW-1+w.FRESH)
    assert w.line(first,PP,q["offer_id"]) is None
    # The ordinary offer still has its own independent lifetime.
    regular=w.build("nba",None,src,NOW-1+w.FRESH)
    assert len(regular["cards"])==1 and not regular["ladders"]


def test_bad_scope_id_or_shape_cannot_take_another_athletes_result():
    for i,val in ((1,"different-game"),(2,"new-id"),(3,"Other Name"),(4,"BOS"),(9,"q1")):
        src=slate(standard=False)
        src["books"][0]["ladders"][0][0][i]=val
        view=w.build("nba",None,src,NOW)
        first=next(iter(view["ladders"]))
        card=doc(view,first)
        assert not card["history"]["series"] and "fantasy" not in card["history"]
        assert "point_estimate" not in card["record"]
        assert grade.view(card["record"])["scout"]["p_side"] is None


def test_original_grades_and_caches_unchanged_by_additional_lines(monkeypatch):
    src=slate()
    monkeypatch.setenv("SCOUT_GRADE_EVERY","1")
    without=deepcopy(src)
    without["books"][0].pop("ladders")
    old=w.build("nba",None,without,NOW)
    new=w.build("nba",None,src,NOW)
    assert new["body"]==old["body"]
    src["books"].append(source(app=UD)["books"][0])
    src["books"][0]["rows"]=[]
    ref=deepcopy(src)
    ref["books"][0].pop("ladders")
    expected=grade.build("nba",w.build("nba",None,ref,NOW)["body"],now=NOW)[0]
    actual=grade.build("nba",w.build("nba",None,src,NOW)["body"],now=NOW)[0]
    normal, = json.loads(expected)["records"]
    sibling,extra=json.loads(actual)["records"]
    assert normal==sibling and extra["scout"]["grade"] is None and extra["scout"]["units"]==0
    assert not extra["scout"].get("ap") and not extra["scout"]["p_side"] and not extra.get("manual_track")
    monkeypatch.setenv("SCOUT_PP_LADDERS","0")
    off=w.build("nba",None,src,NOW)
    assert not off["ladders"] and w.line(new,PP,next(k for k in new["ladders"] if menu.special(k))) is None


def test_oversize_optional_catalog_preserves_every_ordinary_row(monkeypatch):
    monkeypatch.setattr(menu,"MAX_CATALOG",10)
    src=slate()
    view=w.build("nba",None,src,NOW)
    assert not view["ladders"] and len(view["cards"])==1
    assert view["stats"][PP]["ladders"]["ignored"]=={"catalog_room":3}
    assert "price_ladder" not in doc(view,next(iter(view["cards"]))[1])


def test_native_card_validates_each_binding_before_showing_siblings():
    src=slate()
    v=w.build("nba",None,src,NOW)
    rid=next(iter(v["cards"]))[1]
    got=w._line(v,PP,rid)
    assert menu.attach(v,rid,got,NOW)!=got
    for key,field in (("event","id"),("player","id"),("market","stat"),("market","period"),("offer","offer_id")):
        stale=json.loads(got[1])
        stale["record"][key][field]="wrong"
        bad=200,w._dump(stale)
        assert menu.attach(v,rid,bad,NOW)==bad


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_a_report_finds_the_very_line_the_card_shows(monkeypatch, sport):
    """speed-03: the ordinary line and every rung of a list the real builder made; the report's record is the card's."""
    import workspace_api as api
    view = w.build(sport, None, slate(sport), NOW)
    monkeypatch.setattr(w, "LIVE", {sport: view})
    monkeypatch.setattr(api, "_sport_q", lambda h, srv, q: q["sport"])
    lead = next(iter(view["cards"]))[1]
    ids = {lead, *(q["offer_id"] for q in doc(view, lead)["price_ladder"])}
    assert len(ids) == 4
    for rid in ids:
        rec, shown = api._record_for(None, None, sport, PP, rid), doc(view, rid)["record"]
        assert (rec["offer"], rec["player"]["name"], rec["event"]["id"]) == (shown["offer"], shown["player"]["name"], shown["event"]["id"])
        assert api._record_for(None, None, sport, UD, rid) is None
