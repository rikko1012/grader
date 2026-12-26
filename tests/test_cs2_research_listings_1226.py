"""A current listing and its previous scores are not a model forecast."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

import cs2_research_listings as listing
import grade_display
import grade_every
import member_coverage
import workspace_api as api

NOW = 1_798_315_200
BOOK, ID = "underdog", "real-item"


def fake(monkeypatch):
    monkeypatch.setattr(listing, "time", SimpleNamespace(time=lambda: NOW))
    r = dict(id=ID, ud_match_id=299455, ud_player_id="native", start="2026-12-27T05:00:00Z",
             player="test", team="Home", opponent="Away Club", scope="12", prop="hs", line=15.5,
             higher=1., lower=1., price_higher=1.9, price_lower=1.9, alt=False, over_available=True,
             under_available=True, seen_at="2026-12-26T20:00:00Z")
    peer = dict(r, id="other", ud_player_id="peer", player="peer", nick="peer", team_name="Home",
                opp_name="Away", settle_slug="hltv-2401268", side="More", player_id=99,
                match_start=r["start"], p=.6, grade="A", units=1.)
    facts = dict(peer, nick=r["player"], player_id=21, proj=55.55, grade="A+", side="Less", units=5.)
    pb = dict(data_source="hltv",player=dict(id=21,nick="test"),
              recent_form={"series":[dict(source="HLTV",date="2026-12-25",opponent="Previous",
                maps=["Ancient","Inferno"],values=[11,4],total=15,private="never expose")]})
    shadow = grade_display.shadow_board_row(r, dict(projection_source="perf-2-bo3",lambda_final=55.55),
                dict(side="Less", p=.99, grade="A+", units=5.),NOW-50, r["seen_at"])
    listing.bind(shadow, r, facts, pb)
    feed = dict(at=NOW, rows=[r,peer], error=None)
    srv = SimpleNamespace(BOARD={ID:shadow}, BOARD_EVERY=900, underdog=SimpleNamespace(_BOARD=feed))
    index = {(BOOK,"other"):peer}
    return srv,feed,r,facts,pb,index


def read(srv,index):
    return listing.cards(srv, {"updated": NOW}, index, api.record_of)


def check(rec):
    assert rec["research_only"] and rec["view_only"] and rec["slip_ok"] is False
    assert rec["state"]["kind"]=="held" and rec["scout"]["hold"]["code"]=="cs2_history"
    assert not rec["scout"]["units"] and not rec["scout"]["units_model"]
    for name in ("side","p_side","p_over","p_under","grade","projection","forecast_at","model_version"):
        assert rec["scout"][name] is None
    text=json.dumps(rec)
    assert all(x not in text for x in ("55.55","A+","shadow_grade","perf-2-bo3","never expose"))


def test_board_card_monitor_and_repeat_pass_preserve_real_quote_only(monkeypatch):
    srv,feed,r,facts,pb,index = fake(monkeypatch)
    protected=deepcopy(srv.BOARD)
    proof = read(srv,index)
    assert list(proof) == [(BOOK,ID)]
    entry = proof[BOOK,ID]
    record=entry[0]
    check(record)
    assert record["event"]["id"] == "hltv:2401268" and record["offer"]["line"]==15.5
    assert record["offer"]["over"]["offered"] is True
    assert not record["history"]["l10"]
    card=listing.card(srv,entry)
    assert not card["forecast"] and card["history"]["series"][0]["value"]==15
    assert "never expose" not in json.dumps(card)
    body = json.dumps({"records":[record]},separators=(",",":")).encode()
    snap = dict(index=index, body=body, research_cards=proof, at=NOW)
    monkeypatch.setattr(api,"snapshot",lambda _:snap)
    status, stored = api._line_for(srv,"cs2",BOOK,ID)
    assert status==200 and json.loads(stored)==card
    assert (BOOK,ID) not in snap["index"]
    aligned, all_cards, _ = member_coverage._origin("cs2",body,snap,NOW)
    assert aligned and (BOOK,ID) in all_cards
    assert not member_coverage.measure("cs2",body,body,index=all_cards)["counts"].get("not_indexed")
    for _ in range(2):
        body,reads,grades = grade_every.build("cs2",body,now=NOW)
        assert not reads and not grades
        record=json.loads(body)["records"][0]
        check(record)
        check(grade_every.member_row("cs2",record))
        check(grade_every.for_slips("cs2",[record])[0])
        check(json.loads(grade_every.card_body("cs2",BOOK,ID,stored))["record"])
    check(grade_every.view(dict(record, scout={"side":"over","p_side":.99,"grade":"A+","units":5})))
    assert srv.BOARD==protected and (BOOK,ID) not in index


@pytest.mark.parametrize("change",["expired","held","duplicate","locked","no_peer","bad_start","no_player",
    "other_roster","bad_model","changed","price","inactive","withdrawn","error","retired","wrong_game",
    "other_team","late","alternate","clock","no_scope","conflicting_person","real_grade"])
def test_no_reviving_removed_or_unconfirmed_quotes(monkeypatch,change):
    srv,feed,r,facts,pb,index=fake(monkeypatch)
    receipt=srv.BOARD[ID]
    entry=read(srv,index)[BOOK,ID]
    if change=="expired": feed["at"]=NOW-601
    if change=="held": feed["held"]=True
    if change=="duplicate": feed["rows"].append(dict(r))
    if change=="locked": monkeypatch.setattr(listing,"time",SimpleNamespace(time=lambda: NOW+36000))
    if change=="no_peer": index.clear()
    if change=="bad_start": facts.update(match_start="2026-12-27T05:00:01Z")
    if change=="no_player": pb["player"]["id"]=None
    if change=="other_roster": facts["team_name"]="Home Jr"
    if change=="bad_model": pb["data_source"]="bo3"
    if change=="changed": r["line"]=16.5
    if change=="price": r["lower"]=.95
    if change=="inactive": r["under_available"]=False
    if change=="withdrawn": feed["rows"].pop(0)
    if change=="error": feed["error"]="paused"
    if change=="retired": receipt["at"]=NOW-2000
    if change=="wrong_game": r["ud_match_id"]+=1
    if change=="other_team": r["team"]="Home Jr"
    if change=="late": feed["tried"]=NOW+1
    if change=="alternate": r["alt"]=True
    if change=="clock": r["seen_at"]="2026-12-26T09:00:00Z"
    if change=="no_scope": r["scope"]="1"
    if change=="conflicting_person": r["ud_player_id"]="other"
    if change=="real_grade": receipt["side"]="More"
    if change in ("bad_start","no_player","other_roster","bad_model"):
        receipt.pop("research")
        listing.bind(receipt,r,facts,pb)
    assert not read(srv,index)
    if change != "no_peer":
        assert listing.card(srv,entry) is None


def test_existing_member_gate_and_revalidated_card(monkeypatch):
    srv, feed, _, _, _, index = fake(monkeypatch)
    cards = read(srv, index)
    snap = dict(index=index, research_cards=cards, at=NOW)
    monkeypatch.setattr(api, "snapshot", lambda _: snap)
    monkeypatch.setattr(api, "std_ready", lambda *a: None)
    monkeypatch.setitem(api._ST, "srv", srv)
    srv.WORKSPACE_API = "/api/upgrade/"
    h = SimpleNamespace(headers={}, authed=lambda token: False, load_test=lambda: False,
                        studio_member=lambda: None, member=lambda: None, send=lambda st, body: (st, body))

    def get(**params):
        return api.handle(h, srv, "GET", "/api/upgrade/line", dict(book=BOOK, id=ID, facts="1") | params)

    assert get()[0] == 401
    h.member = lambda: dict(user="qa", ok=True)
    h.studio_member = lambda: "qa"
    status, raw = get()
    assert status == 200
    doc = json.loads(raw)
    check(doc["record"])
    assert doc["record"]["offer"]["expires_at"] == "2026-12-26T20:10:00+00:00"
    assert doc["history"]["series"][0]["value"] == 15
    assert get(id="other-missing")[0] == get(book="prizepicks")[0] == 404
    feed["rows"].pop(0)
    assert get()[0] == 404
    assert (BOOK, ID) not in index


def test_no_second_board_index_without_receipts(monkeypatch):
    srv, feed, r, _, _, index = fake(monkeypatch)
    srv.BOARD.clear()
    class HotIndex(dict):
        def items(self):
            pytest.fail("No missing receipt to verify")
    feed["rows"] += [dict(r, id=str(i)) for i in range(50)]
    assert read(srv, HotIndex(index)) == {}


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_actual_web_held_offer_click_and_expiry(monkeypatch):
    srv, _, _, _, _, index = fake(monkeypatch)
    row = read(srv, index)[BOOK, ID]
    data = dict(board=dict(records=[row[0]], feeds={BOOK: {"state": "ok"}}),
                cards=[listing.card(srv, row)])
    js = Path(__file__).with_name("test_cs2_research_ui_1226.js")
    subprocess.run(["node", str(js)], input=json.dumps(data).encode(), timeout=10, check=True)

def test_research_inclusion_preserves_ordinary_payout_checks(monkeypatch):
    from tests.test_member_hold_1226 import offer
    srv, _, _, _, _, index = fake(monkeypatch)
    research = read(srv, index)[BOOK, ID][0]
    ordinary = offer("cs2", "payout")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    before = grade_every.STATS["errors"]
    alone = grade_every.for_slips("cs2", [ordinary])[0]
    first, middle, last = grade_every.for_slips("cs2", [research, ordinary, research])
    check(first)
    check(last)
    assert middle == alone and middle["scout"]["units"] == 0
    assert grade_every.STATS["errors"] == before
