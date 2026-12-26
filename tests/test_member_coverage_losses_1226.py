"""Check the same finished publication only. No member, network, or provider reads."""
from copy import deepcopy
import json
import sys
from types import SimpleNamespace

import pytest

import member_coverage as audit
from tests.test_member_watch_1226 import NOW, pack, sample, summary


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(audit, "_CACHED", {})
    monkeypatch.setattr(audit, "_PRICE_CACHE", {}, raising=False)
    monkeypatch.setitem(sys.modules, "supplemental_quotes", SimpleNamespace(CACHE={}))
    monkeypatch.setitem(sys.modules, "workspace_listings", SimpleNamespace(LIVE={}))
    monkeypatch.setitem(sys.modules, "self_audit", SimpleNamespace(_CACHE={}))
    monkeypatch.delenv("SCOUT_PRICE_COMPARISON", raising=False)
    monkeypatch.delenv("SCOUT_RESEARCH_1220", raising=False)


def level(data, mem=None, at=NOW):
    return audit.assess("nba", data, {} if mem is None else mem, at, 3600)[0]


def observe(monkeypatch, body, *, index=None, src=None):
    snap = {"body": body if src is None else src, "gen": 7, "at": NOW-4,
            "index": {("prizepicks","r1"): {}} if index is None else index}
    m = SimpleNamespace(enabled=lambda: True, empty=lambda _: False,
                        _OUT={("nba",None): {"src": body, "body": body, "at": NOW-3,"id": 1}})
    monkeypatch.setattr(audit, "_snap", lambda _: snap)
    return audit._observe("nba", NOW, m)


def test_cold_start_is_unknown_and_confirmed_empty_is_quiet(monkeypatch):
    monkeypatch.setattr(audit, "_snap", lambda _: {})
    assert level(audit._observe("nba", NOW, None)) == "unknown"
    empty = pack()
    assert level(observe(monkeypatch, empty, index={})) == "off"
    assert level(observe(monkeypatch, pack(sample()))) == "good"


@pytest.mark.parametrize("key", ["p_side","projection","forecast_at","payout"])
def test_forecast_or_payout_loss_cannot_be_hidden_by_history_and_a_healthy_other_market(key):
    previous = sample(book="underdog")
    previous["offer"]["over"]["payout"] = previous["offer"]["under"]["payout"] = 1.0
    previous["scout"]["forecast_at"] = NOW-60
    other = sample(rid="another")
    other["market"]["stat"] = "rebounds"
    state = {}
    assert level(summary(previous,other),state) == "good"
    missing = deepcopy(previous)
    if key == "payout":
        for side in ("over","under"):
            missing["offer"][side].pop("payout")
    else:
        missing["scout"].pop(key)
    for t in (1,2,3):
        info = summary(missing,other,at=NOW+t)
        assert info["counts"]["history_ready"] == 2
        assert level(info,state,NOW+t) == "wrong"
    assert level(summary(previous,other,at=NOW+3),state,NOW+3) == "unknown"
    assert level(summary(previous,other,at=NOW+7),state,NOW+7) == "good"


def test_first_read_cannot_be_good_when_ready_histories_have_no_estimates():
    r = sample()
    r["scout"] = {}
    assert level(summary(r)) == "wrong"


@pytest.mark.parametrize("kind", ["hold","view_only","research_inventory","reference","side_line","no_games"])
def test_deliberate_holds_and_research_gaps_are_not_forecast_outages(kind):
    r = sample()
    r["scout"] = {}
    if kind == "hold":
        r["scout"]["hold"] = {"reason": "waiting"}
    elif kind == "view_only":
        r["view_only"] = True
    elif kind == "research_inventory":
        r.update(research_only=True,inventory_only=True)
    elif kind == "reference":
        r["extra"] = {"reference_only": True}
    elif kind == "side_line":
        r["scout"]["std"] = {"line": 14}
    else:
        r["history"] = {"l10": {"n":0, "over":0,"under":0}}
    assert level(summary(r)) in ("look","good")


def test_loss_of_an_inventory_card_is_a_real_loss_only_on_the_matching_live_map(monkeypatch):
    main = pack(sample())
    extra = dict(sample(rid="i-123"),inventory_only=True,view_only=True)
    listed = pack(sample(),extra)
    live = dict(body=listed,gen=7,at=NOW-5,stop=NOW+60,cards={})
    sys.modules["workspace_listings"].LIVE["nba"] = live
    bad = observe(monkeypatch, listed, src=main)
    assert bad["counts"]["not_indexed"] == 1 and level(bad) == "wrong"
    live["cards"] = {("prizepicks","i-123"): (b"card",b"[]","native")}
    assert level(observe(monkeypatch, listed, src=main)) == "good"
    live["stop"] = NOW
    assert level(observe(monkeypatch, listed, src=main)) == "unknown"


def price(rid="secret-quote", ask=.55):
    row = sample(rid=rid,book="novig")
    row.update(comparison_only=True,slip_ok=False)
    row["offer"].update(price_kind="ask", over={"offered":True,"ask":ask},under={"offered":False},
                        expires_at=NOW+90)
    return row


def tail(*prices):
    return b',"novig_rows":' + json.dumps(prices,separators=(",",":")).encode() if prices else b""


def add(base, suffix):
    return base[:-1]+suffix+b"}" if suffix else base


def cache(base, expected, shown, *, card=None, deadline=NOW+60):
    sys.modules["supplemental_quotes"].CACHE["nba"] = (
        base, None, None, NOW-2, NOW+40, add(base, shown), deadline, expected if card is None else card, expected)


@pytest.mark.parametrize("suffix", [b"",tail(price("replaced")),tail(price(ask=.50)),tail(price(ask=None)),tail(price(),price())],
                         ids=["lost","replaced","moved","absent","duplicate"])
def test_attached_prices_disappearing_or_going_wrong_do_not_hide_behind_history(monkeypatch, suffix):
    base = pack(sample())
    cache(base,tail(price()),suffix)
    data = observe(monkeypatch,base)
    assert data["counts"]["listed"] == data["counts"]["history_ready"] == 1
    level_, note, pending = audit.assess("nba",data,{},NOW,3600)
    assert level_ == "wrong" and pending and "price" in note.lower()
    assert "secret-quote" not in str(data) and "private-id" not in str(data)


def test_complete_same_prices_without_money_or_ask_cannot_be_green(monkeypatch):
    base = pack(sample())
    invalid = tail(price(ask=None))
    cache(base,invalid,invalid)
    assert level(observe(monkeypatch,base)) == "wrong"


def test_raw_price_loss_can_be_seen_in_a_single_inline_publication():
    before, after = pack(sample(),novig_rows=[price()]), pack(sample())
    result = summary(sample())
    result.update(audit.measure("nba",before,after))
    assert level(result) == "wrong"


def test_prices_have_their_own_cache_key_without_reparsing_the_primary_board(monkeypatch):
    base = pack(sample())
    index = {("prizepicks","r1"): {}}
    cache(base,tail(price()),tail(price()))
    reader = observe(monkeypatch,base,index=index)
    assert level(reader) == "good" and reader["prices"] == {"novig_rows":{"novig":1}}
    monkeypatch.setattr(audit, "measure", lambda *a,**k: pytest.fail("reparsed an unchanged primary board"))
    cache(base,tail(price()),b"")
    assert level(observe(monkeypatch,base,index=index)) == "wrong"
    cache(base,tail(price()),tail(price()))
    assert level(observe(monkeypatch,base,index=index)) == "good"


def test_expired_or_unrelated_bytes_are_never_compared_and_card_only_is_expected(monkeypatch):
    base, sibling = pack(sample()), pack(sample())
    assert base is not sibling
    cache(base,b"",b"",card=tail(price()))
    assert level(observe(monkeypatch,base)) == "good"
    cache(sibling,tail(price()),b"")
    assert level(observe(monkeypatch,base)) != "wrong"
    cache(base,tail(price()),b"",deadline=NOW)
    assert level(observe(monkeypatch,base)) != "wrong"
    cache(base,tail(price()),b"")
    monkeypatch.setenv("SCOUT_PRICE_COMPARISON","0")
    assert level(observe(monkeypatch,base)) == "good"


def test_monitor_never_needs_price_or_grade_rebuild_and_reports_lost_grade_copy(monkeypatch):
    body = pack(sample())
    monkeypatch.setattr(audit,"_snap",lambda _: {"body":body,"index":{("prizepicks","r1"):{}}, "gen":1})
    hit = {"src":body,"body":body,"at":NOW-1,"id":1,"failures":2}
    grader = SimpleNamespace(enabled=lambda:True, empty=lambda _:False, _OUT={("nba",None):hit})
    assert level(audit._observe("nba",NOW,grader)) in ("unknown","wrong")


def test_new_primary_clocks_alone_cannot_clear_a_known_lost_price(monkeypatch):
    memory = {}
    original = pack(sample())
    cache(original,tail(price()),b"")
    lost = observe(monkeypatch,original)
    assert level(lost,memory) == "wrong"
    fresh = pack(sample(),at=NOW-1)
    waiting = observe(monkeypatch,fresh)
    assert level(waiting,memory) == "unknown"
    cache(fresh,tail(price()),tail(price()))
    assert level(observe(monkeypatch,fresh),memory) == "good"


@pytest.mark.parametrize("key", ["projection","p_side"])
def test_complete_forecast_column_missing_on_first_read(key):
    row = sample()
    row["scout"].pop(key)
    assert level(summary(row)) == "wrong"


def test_missing_evidence_is_never_reported_as_a_healthy_empty():
    data = summary()
    assert level(data) == "off"
    assert level(dict(data, counts={})) == "unknown"
    assert level(dict(data, index_checked=None)) == "unknown"


def test_admin_summary_exposes_price_gaps_without_quoting_an_offer(monkeypatch):
    import site_watch_page as page
    base = pack(sample())
    cache(base,tail(price()),b"")
    info = observe(monkeypatch,base)
    html = page._data({"member_coverage":{"at":NOW, "sports":{"nba":info}}}, NOW)
    assert "1 missing price</li>" in html and "private-id" not in html and "secret-quote" not in html
    cache(base,tail(price()),tail(price()))
    info = observe(monkeypatch,base)
    html = page._data({"member_coverage":{"at":NOW, "sports":{"nba":info}}}, NOW)
    assert "1 comparison price" in html and "private-id" not in html and "secret-quote" not in html
