"""BreakingPoint and the app announce the series before the later map clocks."""
from copy import deepcopy
import pytest
from sports.new_sports import cod_slots, identity
from sports.tests.test_cod_paired_1213 import slate, EARLY, AT


def group():
    books, events, players = slate()
    events[0]["start"] = EARLY
    first = [dict(o, scope="map1", label="MAP 1 Kills") for o in books[:8]]
    second = [dict(o, scope="map2", label="MAP 2 Kills", start="2026-12-13T19:20:00+00:00") for o in first]
    third = [dict(o, scope="map3", label="MAP 3 K/D", stat="kd_ratio",
                  start="2026-12-13T19:40:00+00:00") for o in first]
    return first + second + third, events[:1], players[:8]


def test_map_clock_only_enables_history():
    offers, events, players = group()
    old = deepcopy((offers, events, players))
    proof = cod_slots.third_map(offers, events, players, AT)
    assert len(proof)==8
    for o in offers[16:]:
        assert not identity.resolve(o,events,players,now=AT)["resolved"]
        p=proof[cod_slots.person(o)]
        assert p["player_id"]=="cod:breakingpoint:"+o["player_id"].split(":")[-1]
        assert p["source_start"]==EARLY and p.get("history_only")
    assert (offers, events, players)==old
    assert cod_slots.paired(offers,events,players,AT)=={}


@pytest.mark.parametrize("mutate", [
    lambda o,e,p:o.pop(3),
    lambda o,e,p:o[0].update(observed_at="2026-12-13T09:54:59Z"),
    lambda o,e,p:o[0].update(team=o[0]["opponent"]),
    lambda o,e,p:o[0].update(variant="goblin"),
    lambda o,e,p:p.pop(),
    lambda o,e,p:p.append(dict(p[0],id="cod:breakingpoint:extra")),
    lambda o,e,p:p[0].update(roster_basis=["unverified"]),
    lambda o,e,p:e.append(dict(e[0],id="cod:breakingpoint:909",start="2026-12-13T21:00:00Z")),
    lambda o,e,p:e[0].update(start="2026-12-13T18:59:59Z"),
    lambda o,e,p:e[0].update(status="live"),
    lambda o,e,p:e[0]["context"].pop("title_id"),
    lambda o,e,p:e[0]["context"].pop("tournament_id"),
])
def test_bad_roster_or_ambiguous_time_has_no_proof(mutate):
    o,e,p=group()
    mutate(o,e,p)
    assert not cod_slots.third_map(o,e,p,AT)


@pytest.mark.parametrize("i,d",[
    (8,dict(player_id="cod:prizepicks:new")), (8,dict(start=EARLY)), (8,dict(scope="map1")),
    (16,dict(start="2026-12-13T19:41:00Z")), (16,dict(player="Other")), (16,dict(team="Other")),
    (16,dict(variant="demon")), (16,dict(platform="underdog")), (16,dict(scope="map4")),
    (16,dict(stat="kills")), (16,dict(event_id="cod:prizepicks:other")),
    (16,dict(observed_at="2026-12-13T10:01:00Z")),
])
def test_one_malformed_or_unproven_map_cannot_borrow_a_clock(i,d):
    o,e,p=group()
    o[i].update(d)
    assert cod_slots.person(o[16]) not in cod_slots.third_map(o,e,p,AT)


def test_third_map_rollback_and_started_series(monkeypatch):
    o,e,p=group()
    for x in o:x["observed_at"]=EARLY
    assert not cod_slots.third_map(o,e,p,EARLY)
    o,e,p=group()
    monkeypatch.setenv("SPORTS_COD_MAP_CLOCK_1213","0")
    assert not cod_slots.third_map(o,e,p,AT)


def test_research_log_and_lock_require_same_live_identity(tmp_path, monkeypatch):
    from sports.new_sports import member_research as logs, cod_maps
    from sports.tests.test_cod_paired_1213 import _past, LATE
    books, events, players = group()
    monkeypatch.setattr(logs.discover, "load", lambda *a: (events,players))
    prior, _, _ = _past()
    monkeypatch.setattr(logs.store, "history", lambda path, sport, pid, *a, **kw:
                        [dict(r, player_id=pid) for r in prior["p"]])
    monkeypatch.setattr(cod_maps, "supplement", lambda *a:players)
    (tmp_path / "history.db").touch()
    rows = [dict(offer=dict(o, line=1.5), quote={"expires_at":LATE},
                 link=dict(player_id=players[i % 8]["id"], event_id=events[0]["id"]))
            for i, o in enumerate(books)]
    old = deepcopy(rows)
    logs.attach(tmp_path, "cod", rows, AT, 1000000, 2.5)
    for before, r in zip(old[16:], rows[16:]):
        record = r["research_log"]
        assert record["player_id"] == r["link"]["player_id"]
        assert record["scope"] == "map3" and record["games"][0][3] == 2
        assert record["schedule_difference"] == EARLY == r["source_lock"] == r["quote"]["expires_at"]
        assert r["offer"] == before["offer"]
        assert "forecast" not in r and "identity" not in r and "grade" not in r
    old[16]["link"]["player_id"] = players[3]["id"]
    old[17]["link"]["event_id"] = "cod:breakingpoint:101"
    old[19]["link"] = None
    del old[18]["link"]
    logs.attach(tmp_path, "cod", old, AT, 1000000, 2.5)
    assert all("research_log" not in r for r in old[16:20])
    assert all("research_log" in r for r in old[20:])
