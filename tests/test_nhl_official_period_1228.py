"""A 1P-only listing does not borrow a player identity, forecast, grade or price."""
from copy import deepcopy
import json

import pytest

import every_track
import grade_every
import slip_quality
import workspace_newsports as ws
from offer_contracts import new_sports_prices as prices, nhl_peer, nhl_period
from sports.new_sports import member, member_research, current_quotes
from sports.tests.test_nhl_position_1227 import NOW, fixture, at, seal, UD
from sports.tests.test_pp_nhl_period_research_1226 import item, offer


@pytest.fixture
def case(tmp_path, monkeypatch):
    for key in ("SCOUT_GRADE_EVERY", "SCOUT_GEN_ALL_SPORTS", "SCOUT_GEN_SOURCE_HOLDS", "SCOUT_GEN_BOARD_LETTERS",
                "SCOUT_ZERO_UNSUPPORTED", "SCOUT_NHL_POSITION_FORM_1227", "SLIP_QUALITY_V2",
                "SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES"):
        monkeypatch.setenv(key, "1")
    events, players, proof, base, detail = fixture(tmp_path, monkeypatch)
    first = member.read_offers
    pp = offer(player="Skater 4", role="F", match="BBB @ AAA", teams=["BBB","AAA"],
               observed_at=at(-2), start=events[0]["start"])
    incoming = [first(None,None,None,None,{})[1][1]]
    def read(root, sport, now, counts, feeds, sources):
        for book in (UD, prices.PP):
            feeds[book] = {"state":"ok","at":at(-2)}
        sources[prices.PP] = dict(sport="nhl", platform=prices.PP, seen=at(-2), main={}, other=[item(pp)])
        return [(UD, o) for o in incoming]
    monkeypatch.setattr(member, "read_offers", read)
    def build(on="1"):
        return member.build(tmp_path, "nhl", now=NOW, env=dict(SCOUT_RESEARCH_1220="1",
                            SCOUT_MEMBER_WORKLOAD="0", SPORTS_NHL_POSITION_FORM_1227=on))
    monkeypatch.setattr(ws, "_SNAP", {})
    clock = [NOW.timestamp()+1]
    monkeypatch.setattr(ws.time, "time", lambda: clock[0])
    def snap(doc):
        monkeypatch.setattr(ws.remote, "call", lambda *a, **kw: (doc,None))
        status, _ = ws._build(None,"nhl")
        assert status == 200
        return ws._SNAP["nhl"]
    return build, snap, clock, incoming, events, players, pp


def test_both_proofs(case):
    build, snap, clock, *rest = case
    doc = build()
    assert doc["counts"].get("nhl_peers") == 1, (doc["rows"],doc["counts"],doc.keys())
    row, = doc["rows"]
    assert nhl_peer.read(row,clock[0])
    assert "link" not in row and "research_log" not in row
    got = snap(doc)
    assert got["coverage"]["with_history"] == 2, (got["left"],[(x["row"],x["rec"]["history"]) for x in got["index"].values()])


@pytest.mark.parametrize("units,proof", [("0","1"),("1","1"),("0","0")])
def test_only_history_changes_and_both_views_expire(case, monkeypatch, units, proof):
    monkeypatch.setenv(nhl_peer.LIFE_SWITCH, "0")
    monkeypatch.setenv("SCOUT_NHL_1P_PROOF_1230", proof)
    build, snap, clock, *_ = case
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    original = build(on="0")
    doc = build()
    row, = doc["rows"]
    key = UD, row["row_id"]
    assert "nhl_peer" not in original["rows"][0]
    off = snap(original)
    on = snap(doc)
    assert on["coverage"]["current_offers"] == off["coverage"]["current_offers"] == 2
    assert on["coverage"]["with_history"] == off["coverage"]["with_history"] + 1
    assert set(off["index"]) == set(on["index"])
    assert {k for k in off["index"] if off["index"][k]!=on["index"][k]} == {key}
    assert "_nhl_reference" not in row and "link" not in on["index"][key]["row"]
    assert ws.price_state(on, *key) != ws.price_state(off, *key)
    status, card = ws.line_doc(None, "nhl", *key, on)
    assert status == 200 and card["forecast"] is None
    assert card["history"]["series"][0]["value"] == 1
    rec = grade_every.view(card["record"], now=clock[0])
    before = grade_every.view(off["index"][key]["rec"], now=clock[0])
    assert rec["history"]["l10"]["over"] == 1 and rec["history"]["nhl_position_reference"]
    assert rec["research_only"] and rec["slip_ok"] is False
    assert rec["offer"] == before["offer"]
    assert rec["scout"]["units"] == 0
    for field in ("side","grade","projection","p_over","p_under","p_side","ap","no_stake","units"):
        assert rec["scout"].get(field) == before["scout"].get(field), field
    assert not every_track.settle_of(rec, {"x":on["index"][key]}, "over")["kind"]
    reserve = []
    assert not slip_quality.pool([rec], now=clock[0], research_ok=True, reserve=reserve)[0]
    assert not reserve
    stop = on["index"][key]["row"]["period_until"]
    assert stop == NOW.timestamp()+180
    clock[0] = stop
    assert not ws.price_state(on,*key)
    status, card = ws.line_doc(None, "nhl", *key, on)
    assert status == 200 and not card["history"]["series"]
    assert not card["record"]["history"]["l10"]
    if proof == "0":
        assert ws._retire_periods(None)["coverage"]["with_history"] == 0
        return
    # The linked Underdog view ends at 180 s. The PrizePicks price's own proof stands to 300 s (nhl-blink-1230) and ends there.
    assert ws._retire_periods(None)["coverage"]["with_history"] == 1
    clock[0] = NOW.timestamp() + 299.9
    assert ws._retire_periods(None)["coverage"]["with_history"] == 1
    clock[0] = NOW.timestamp() + 300
    assert ws._retire_periods(None)["coverage"]["with_history"] == 0


@pytest.mark.parametrize("fault", [
    "same_id_twice","namesake","bad_role","goalie","started","stale","wrong_start",
    "wrong_event","changed_price","duplicate_quote","wrong_scope","roster_inference","fresh_nonstandard"
])
def test_reject_ambiguous_athletes_and_new_terms(case,fault):
    build, _, _, incoming, events, players, _ = case
    p, e, o = players[0], events[0], incoming[0]
    if fault == "same_id_twice": players.append(dict(p))
    if fault == "namesake": players.append(dict(p, id="nhl:nhl:9999"))
    if fault == "bad_role": p["role"]="D"
    if fault == "goalie": p["role"]="G"
    if fault == "started": e["status"]="live"
    if fault == "stale": p["observed_at"]=at(-21601)
    if fault == "wrong_start": e["start"]=at(300)
    if fault == "wrong_event": events.append(dict(e))
    if fault == "changed_price": o["sides"]["over"]["multiplier"]=.71
    if fault == "duplicate_quote": incoming.append(seal(dict(o,offer_id="another")))
    if fault == "wrong_scope": incoming[0]=seal(dict(o,scope="full_game"))
    if fault == "roster_inference": p["roster_basis"]="prior"
    if fault == "fresh_nonstandard": incoming[0]=seal(dict(o,variant="goblin"))
    assert not any("nhl_peer" in r for r in build()["rows"])


@pytest.mark.parametrize("fault", [
    "bad_seal","other_id","clock","stale","bad_event","tampered_game","other_market","other_role",
    "closed","withdrawn","changed_quote","source_lock","wrong_scope","wrong_line","changed_team",
    "wrong_identity","fake_history","link","future","stale_feed","disabled","no_ladder","wrong_name"
])
def test_no_fallback_to_another_market(case, monkeypatch, fault):
    monkeypatch.setenv(nhl_peer.LIFE_SWITCH, "0")
    build, snap, clock, *_ = case
    doc = build()
    row, = doc["rows"]
    o = row["offer"]
    block = doc["research_prices"][prices.PP]
    other, ladder, analysis = block["other"][0]
    log = analysis[3]
    if fault == "bad_seal": row["nhl_peer"][0]="f"*32
    if fault == "other_id": log["player_id"]="nhl:nhl:998"
    if fault == "clock": row["nhl_peer"][1][0]=at(-61)
    if fault == "stale": clock[0]=NOW.timestamp()+180
    if fault == "bad_event": log["event_id"]="nhl:nhl:999"
    if fault == "tampered_game": log["games"][0][-1]=20
    if fault == "other_market": other[10]="goals"
    if fault == "other_role": other[3]="D"
    if fault == "closed": analysis[2]=at(-1)
    if fault == "withdrawn": block["other"]=[]
    if fault == "changed_quote": o["revision"]="a"*64
    if fault == "source_lock": row["source_lock"]=at(300)
    if fault == "wrong_scope": o["scope"]="full_game"
    if fault == "wrong_line": o["line"]=1.5
    if fault == "changed_team": o["team"]="CCC"
    if fault == "wrong_identity": row["nhl_peer"][1][4]="nhl:nhl:33"
    if fault == "fake_history": row.update(_nhl_reference=log,period_until=clock[0]+10,nhl_peer=None)
    if fault == "link": row["link"]={"player_id":log["player_id"]}
    if fault == "future": row["quote"]["evaluated_at"]=at(100)
    if fault == "stale_feed": doc["feeds"][prices.PP]["state"]="stale"
    if fault == "disabled": monkeypatch.setenv("SCOUT_NHL_POSITION_FORM_1227","0")
    if fault == "no_ladder": monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES","0")
    if fault == "wrong_name": other[2]="Other"
    rows = snap(doc)["index"]
    assert not rows[(UD,row["row_id"])]["rec"]["history"]["l10"]


@pytest.mark.parametrize("on, end", [("0", 180), ("1", 298)])       # 298 = five minutes from the first reading of the price
def test_exact_renewal_never_extends_old_clock(case, monkeypatch, on, end):
    monkeypatch.setenv(nhl_peer.LIFE_SWITCH, on)
    build, snap, clock, *_ = case
    doc = build()
    row, = doc["rows"]
    tick = NOW.timestamp()+85
    renewed = current_quotes._reconcile("nhl",row["row_id"],dict(row["offer"],observed_at=at(80)),
                                       row,None,NOW.fromtimestamp(tick,NOW.tzinfo))
    assert nhl_peer.read(renewed,tick)[-1] == NOW.timestamp()+end
    assert not nhl_peer.read(renewed,NOW.timestamp()+end)
    changed = current_quotes._reconcile("nhl",row["row_id"],dict(row["offer"],observed_at=at(80),revision="b"*64),
                                       row,None,NOW.fromtimestamp(tick,NOW.tzinfo))
    assert "nhl_peer" not in changed


@pytest.mark.parametrize("fault", ["stale", "failed", "absent", "older", "newer", "future"])
def test_peer_requires_the_current_underdog_feed(case, fault):
    build, snap, clock, *_ = case
    doc = build()
    feed = doc["feeds"][UD]
    if fault in ("stale", "failed"):
        feed["state"] = fault
    elif fault == "absent":
        del doc["feeds"][UD]
    else:
        feed["at"] = at({"older": -95, "newer": -1, "future": 50}[fault])
    got = snap(doc)
    assert not got["index"][UD, doc["rows"][0]["row_id"]]["rec"]["history"]["l10"]
    assert got["coverage"]["with_history"] == 1


@pytest.mark.parametrize("app", [UD, prices.PP])
@pytest.mark.parametrize("kind", ["identical", "terms", "player", "relisted", "evidence"])
def test_peer_checks_duplicates_before_the_index_coalesces_them(case, app, kind):
    build, snap, *_ = case
    doc = build()
    rows = doc["rows"] if app == UD else doc["research_prices"][app]["other"]
    duplicate = deepcopy(rows[0])
    if app == UD:
        o = duplicate["offer"]
        if kind == "terms": o["revision"] = "f"*64
        if kind == "player": o["player_id"] += "1"
        if kind == "relisted": o["offer_id"] = "relisted"
        if kind == "evidence": duplicate["nhl_peer"][0] = "f"*32
    else:
        compact, ladder, analysis = duplicate
        if kind == "terms": compact[prices.OFFER.index("revision")] = "f"*64
        if kind == "player": compact[prices.OFFER.index("player_id")] += "1"
        if kind == "relisted": compact[prices.OFFER.index("offer_id")] += "1"
        if kind == "evidence": analysis[3]["games"][0][-1] += 1
    rows.append(duplicate)
    got = snap(doc)
    rec = got["index"][UD, doc["rows"][0]["row_id"]]["rec"]
    assert bool(rec["history"]["l10"]) is (kind == "identical")
    assert got["coverage"]["with_history"] == 1 + int(kind == "identical")


@pytest.mark.parametrize("on", ["0", "1"])
def test_peer_retained_with_other_pp_stat_and_exact_renewed_underdog(case, monkeypatch, on):
    monkeypatch.setenv(nhl_peer.LIFE_SWITCH, on)
    build, snap, clock, *_ = case
    doc = build()
    row, = doc["rows"]
    clock[0] = NOW.timestamp() + 85
    doc["built_at"] = at(84)
    doc["feeds"][UD]["at"] = at(80)
    doc["rows"][0] = current_quotes._reconcile(
        "nhl", row["row_id"], dict(row["offer"], observed_at=at(80)), row, None,
        NOW.fromtimestamp(clock[0], NOW.tzinfo))
    rows = doc["research_prices"][prices.PP]["other"]
    other = deepcopy(rows[0])
    other[0][prices.OFFER.index("stat")] = "assists"
    other[0][prices.OFFER.index("offer_id")] += "2"
    rows.append(other)
    got = snap(doc)
    item = got["index"][UD, row["row_id"]]
    assert item["rec"]["history"]["l10"]
    if on == "0":
        assert item["row"]["period_until"] == NOW.timestamp() + 180
        return
    stop = item["row"]["period_until"]
    assert NOW.timestamp() + 200 < stop <= NOW.timestamp() + 298
    clock[0] = NOW.timestamp() + 200        # the next document is late: his games stay
    status, card = ws.line_doc(None, "nhl", UD, row["row_id"], got)
    assert status == 200 and card["record"]["history"]["l10"]
    clock[0] = stop
    status, card = ws.line_doc(None, "nhl", UD, row["row_id"], got)
    assert status != 200 or not card["record"]["history"]["l10"]


def test_two_ud_player_ids_must_not_share_a_peer(case):
    build, snap, clock, incoming, *_ = case
    o = incoming[0]
    incoming.append(seal(dict(o, offer_id="alias", player_id=o["player_id"].replace("aa000011", "cc000033"))))
    got = snap(build())
    assert len(got["index"]) == 3
    for (book, _), item in got["index"].items():
        assert bool(item["rec"]["history"]["l10"]) is (book == prices.PP)
