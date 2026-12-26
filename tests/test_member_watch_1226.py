"""No provider calls or persistent data in these end-to-end monitor tests."""
import json
import sys
from types import SimpleNamespace

import pytest

import member_coverage as audit
import site_watch as sw
import site_watch_page as page
import cs2_hs_coverage as hs


NOW = 1_798_289_000


def sample(sport="nba", rid="r1", book="prizepicks"):
    return {"sport": sport, "offer": {"platform": book, "offer_id": rid, "revision": 1, "over": {"offered": True},
             "under": {"offered": True}, "line": 16.5, "seen_at": NOW-60}, "player": {"id": "private-id"},
            "market": {"period": "game", "stat": "points"}, "event": {"id": "e", "start_utc": NOW+7200},
            "history": {"l10": {"n": 8, "over": 3, "under": 5}}, "scout": {"p_side": .54, "side": "under",
            "units": 0, "projection": 14, "grade": "B"}}


def pack(*rows, at=NOW-10, sport="nba", **kwargs):
    feeds = {k: {"at": at, "state": "ok"} for k in audit.PRIMARY}
    return json.dumps(dict(sport=sport, records=rows, feeds=feeds, **kwargs), separators=(",", ":")).encode()


def summary(*rows, at=NOW-10, sport="nba", **kwargs):
    body = pack(*rows, at=at, sport=sport, **kwargs)
    return dict(audit.measure(sport, body, body), state="read", at=at, index_checked=True,
                source_times={k: at for k in audit.PRIMARY})


@pytest.fixture(autouse=True)
def private(monkeypatch):
    monkeypatch.setattr(audit, "_CACHED", {})
    monkeypatch.setattr(audit, "_LAST", {})
    monkeypatch.setattr(hs, "_LAST", {})


def test_extra_books_do_not_offset_primary_losses_or_count_as_props(monkeypatch):
    monkeypatch.setattr(audit, "CHUNK", 119)
    monkeypatch.setattr(audit, "MAX_ROW", 2048)
    a = pack(sample())
    b = pack(novig_rows=[sample(rid=i, book="novig") for i in range(80)],
             comparison_rows=[sample(rid=i, book="sleeper") for i in range(50)])
    x = audit.measure("nba", a, b)
    assert x["counts"]["listed"] == 0 and x["counts"]["missing"] == 1
    assert x["prices"] == {"novig_rows": {"novig": 80}, "comparison_rows": {"sleeper": 50}}
    assert x["markets"]["prizepicks|points|game"]["missing"] == 1


def test_truncated_comparison_tail_is_not_a_verified_answer():
    b = pack(sample(), comparison_rows=[sample()])[:-2]
    with pytest.raises(ValueError):
        audit.measure("nba", b, b)


@pytest.mark.parametrize("field", ["raw", "wrapped"])
def test_wrapper_uses_the_exact_generation_and_both_indexes(monkeypatch, field):
    a, b = sample(), sample(rid=15)
    raw, listed, wrapped = pack(a), pack(a,b), pack(a,b)
    snap = dict(body=raw, gen=4, index={("prizepicks", "r1"): {}}, at=NOW-12)
    monkeypatch.setattr(audit, "_snap", lambda sport: snap)
    live = dict(body=listed, gen=4, at=NOW-10, stop=NOW+15, cards={("prizepicks","15"): {}})
    monkeypatch.setitem(sys.modules, "workspace_listings", SimpleNamespace(LIVE={"nba": live}))
    monkeypatch.setitem(sys.modules, "self_audit", SimpleNamespace(_CACHE={("board","nba"): (listed, 5, wrapped)}))
    candidate = listed if field == "raw" else wrapped
    grade = SimpleNamespace(enabled=lambda: True, empty=lambda row: False,
                            _OUT={("nba",None): dict(src=candidate, body=candidate, id=3, at=NOW-2)})
    result = audit._observe("nba", NOW, grade)
    assert result["index_checked"] and audit.assess("nba",result,{},NOW,100)[0] == "good"
    snap["gen"] += 1
    assert audit._observe("nba", NOW, grade)["state"] == "waiting"


@pytest.mark.parametrize("sport", list(audit.SPORTS))
def test_feed_body_alarms_remain_private_on_all_sports(sport):
    data = summary(sample(sport), sport=sport, coverage={"current_offers": 5})
    assert data["counts"]["before_missing"] == 4
    state = {}
    level, text, still = audit.assess(sport, data, state, NOW, 3600)
    assert (level, still) == ("wrong", True)
    assert "private-id" not in text
    missing = dict(data, state="waiting")
    assert audit.assess(sport,missing,state,NOW+60,3600)[0] == "unknown"
    assert audit.assess(sport,missing,state,NOW+1400,3600)[0] == "wrong"
    assert "loss" in state


def test_new_quote_clocks_and_same_sized_market_do_not_hide_lost_history():
    r, state = sample(), {}
    assert audit.assess("nba",summary(r),state,NOW,3600)[0] == "good"
    r.pop("history")
    for t in (1,2,3):
        assert audit.assess("nba",summary(r,at=NOW+t),state,NOW+t,3600)[0] == "wrong"
    assert audit.assess("nba",summary(sample(),at=NOW+5),state,NOW+5,3600)[0] == "good"


def test_early_market_withdrawal_is_for_review_never_reintroduced():
    a, b, state = sample(), sample(rid="r2"), {}
    b["market"]["stat"] = "rebounds"
    audit.assess("nba",summary(a,b),state,NOW,3600)
    out = summary(a, at=NOW+2)
    level, note, _ = audit.assess("nba",out,state,NOW+2,3600)
    assert level == "look" and "rebounds" in note and out["counts"]["listed"] == 1


def test_mlb_pp_only_and_dota_deliberate_opt_out(monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_UD", "0")
    for sport in ("mlb","dota"):
        doc = summary(sample(sport), sport=sport)
        doc["source_times"].pop("underdog")
        assert audit.assess(sport, doc, {}, NOW,3600)[0] == "good"
        doc["source_times"].clear()
        assert audit.assess(sport, doc, {}, NOW,3600)[0] == "unknown"


def test_read_failure_is_local_and_can_never_clear_a_previous_issue(monkeypatch):
    def observe(sport, now, grader):
        if sport == "cfb":
            raise ValueError("sensitive data")
        return summary(sample(sport), sport=sport)
    monkeypatch.setattr(audit, "_observe", observe)
    data = audit.collect(NOW)
    assert data["cfb"] == {"state": "unread", "cause": "ValueError"}
    assert len([v for v in data.values() if v["state"] == "read"]) == 13
    assert "sensitive data" not in json.dumps(audit.status())


def test_admin_proof_escapes_every_dimension_and_never_renders_athlete_fields():
    info = summary(sample())
    info["markets"]["<script>|stat|1"] = {"no_projection": 1}
    html = page._data({"member_coverage":{"at": NOW, "sports":{"nba":info}}}, NOW+2)
    assert "&lt;script&gt;" in html and "<script>" not in html
    assert "private-id" not in html and "no projection" in html
    assert "<details>" in html and "Player data by market" in html


def test_capture_fresh_but_unaccounted_or_truncated():
    c = [dict(sport=s,platform="underdog",age_s=25,state="fresh") for s in sw.CAPTURE_SPORTS["underdog"]]
    assert sw._capture_seen("underdog",c,{},NOW).level == "good"
    c[1]["market_truncated"] = 2
    assert sw._capture_seen("underdog",c,{},NOW).level == "look"
    c[1]["unaccounted"] = 1
    assert sw._capture_seen("underdog",c,{},NOW).level == "wrong"


def test_maps_background_only_release_and_blind_failure(monkeypatch):
    closed = []
    fake = SimpleNamespace(close=lambda:closed.append(True))
    monkeypatch.setitem(sys.modules,"hltv",SimpleNamespace(_connect=lambda:fake))
    monkeypatch.setattr(hs,"read",lambda con, now:dict(level="good",archive=dict(level="look", note="Provider paused")))
    hs.refresh(NOW)
    assert closed == [True]
    facts = {"map_coverage":hs.status()}
    mem = {}
    results = sw._coverage(facts, mem, 3600, NOW)
    assert results["cs2_map_source"].level == "look" and results["cs2_map_data"].level == "good"
    facts["walkovers"]={"state":"unread"}
    assert sw._coverage(facts, mem, 3600,NOW)["cs2_map_data"].level == "unknown"
    assert sw._coverage(facts, mem, 3600,NOW+1201)["cs2_map_data"].level == "wrong"
    monkeypatch.setenv("SCOUT_CS2_HS_COVERAGE","0")
    hs.refresh(NOW+1205)
    assert hs.status()["level"] == "off" and closed == [True]
