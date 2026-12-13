"""A real line can have research without having a schedulable match."""
import pytest
from sports import expansion_history as h, expansion_research as r, expansion_forecasts as fc
from sports.tests.test_tennis_identity_service_1213 import objects

NOW = "2026-12-13T08:00:00Z"


def fixture():
    o, m, p = objects(1)
    o.update(start="2026-12-15T09:00:00Z", variant="balanced", event_id="tennis:underdog:353271",
             observed_at=NOW, offer_id="a", revision="x", stat="games_won", scope="set1", line=5.5)
    m.update(name="Guanzate", start="2026-12-14T09:00:00Z", status="scheduled")
    return o, m


def historical(m):
    return dict(date="2026-12-01T08:00:00Z", known_at="2026-12-01T11:00:00Z", source="365scores",
                event_id=m['event_id'][:-4]+"0053", value=0)


def produce(o, matches, extra=()):
    from sports import tennis_schedule as sched
    return sched.players([o, *extra], matches, NOW).candidate(o)


def test_one_exact_player_history_no_model_no_settlement(tmp_path, monkeypatch):
    from sports import tennis_schedule as sched
    o, m = fixture()
    assert not h.resolve(o, [m])
    catalog = {historical(m)["event_id"]: {"participants": m["participants"]}}
    reads = []
    def rows(path, sig, player, stat, scope, at, *args):
        reads.append((player, stat, scope, at))
        return [historical(m)]
    monkeypatch.setattr(h, "history_games", rows)
    rr = sched.players([o], [m], NOW)
    target = rr.candidate(o)
    assert target["player_id"] == m["participants"][0]["id"]
    result = rr.research(o, target, tmp_path / "canonical.db", catalog, None)
    assert reads == [(target["player_id"], "games_won", "set1", NOW)]
    assert result["games"][0]["value"] == 0 and result["games"][0]["opponent"]
    assert not h.resolve(o, [m])
    entry = dict(identity=None, schedule_history=result, scope="set1", games=[])
    assert fc.make_forecast(o, entry, NOW) == (None, "identity_or_start")
    assert rr.research(o, target, tmp_path / "canonical.db", catalog, result) == result
    assert len(reads) == 1


@pytest.mark.parametrize("diff", [
    {"opponent": "An Other"}, {"player": "Someone else"}, {"tour": "wta"},
    {"competition": "ATP Challenger Other"}, {"start": "2026-12-14T11:00:00Z"},
    {"start": "2026-12-15T12:00:00Z"}, {"start": NOW}, {"scope": "set2"},
    {"stat": "goals"}, {"sport": "soccer"}, {"platform": "another"}, {"player_id": "missing"},
])
def test_never_infer_a_different_identity(diff):
    o,m=fixture()
    assert not produce(dict(o, **diff), [m])


def test_ambiguous_retired_or_already_playing():
    o, m = fixture()
    for opts in ({"status": "final"}, {"status": "live"}, {"name": "Elsewhere"},
                 {"start": NOW}, {"participants": m["participants"][:1]}):
        assert not produce(o, [dict(m, **opts)])
    assert not produce(o, [m, dict(m,event_id=m["event_id"]+"1")])
    assert not produce(o, [m, dict(m,start=o["start"])])
    early = dict(o,start="2026-12-13T11:00:00Z")
    assert not produce(early,[dict(m,start=NOW)])


def test_tourless_prizepicks_requires_independent_pair_at_actual_time():
    o,m = fixture()
    exact = dict(o, start=m["start"])
    pp = dict(o, platform="prizepicks", variant="standard", event_id="tennis:prizepicks:7",
              player_id="tennis:prizepicks:9", tour=None,competition=None)
    # No cross-app alias. Both labels must be exact in their own right.
    for p in m["participants"]:
        p.update(name=o["player"] if p is m["participants"][0] else o["opponent"])
    assert produce(pp, [m], [exact])
    assert not produce(pp, [m])
    assert not produce(pp, [m], [o])
    assert not produce(pp, [m], [dict(exact,player="Someone Else")])
    assert not produce(pp, [m], [dict(exact,competition="ATP Challenger Other")])


def test_schedule_history_goes_first_under_cache_pressure():
    original = {"scope":"set1","games":[],"identity":None}
    second = {"scope":"set1","games":[{"value":1}]}
    cache = {"one":dict(original, schedule_history={"games":["a" * 1000]}), "two":second}
    assert r.fit(cache, {}, limit=250, priority={"one"}) == {"one":original, "two":second}


def test_scheduled_change_invalidates_unexpired_old_facts():
    o,m=fixture()
    fact=dict(identity={"competition":m["competition"],"event_id":m["event_id"],"player_id":m["participants"][0]["id"]},
              scope="set1",games=[],event=m)
    assert fc.make_forecast(o, fact, NOW)==(None,"fixture_time_changed")


def test_switch_disables_schedule_history(monkeypatch):
    from sports import tennis_schedule as sched
    monkeypatch.setenv("SPORTS_TENNIS_SCHEDULE_HISTORY_1213", "0")
    assert not sched.enabled()


def test_one_provider_reuses_index_and_asof_but_never_drops_other_sources(monkeypatch, tmp_path):
    from sports import store
    from sports.contracts import Event
    from contextlib import closing
    path = tmp_path / "history.db"
    eid = "atp:365scores:atp_challenger:12:9876"
    tomorrow = "2026-12-14T10:00:00Z"
    later = "2026-12-15T09:00:00Z"
    def ev(key, provider, arrival, status):
        return Event(key, "atp", 2026, "unknown", None, None, tomorrow, provider,
                     status=status, observed_at=arrival, known_at=arrival)
    with closing(store.connect(path)) as writer:
        store.put_many(writer, [ev(eid,"365scores",NOW,"scheduled")])
        store.put_many(writer, [ev(eid,"365scores",later,"final")])
        monkeypatch.setattr(h, "_EVENTS", {})
        monkeypatch.setattr(h, "_EVENTS_ON", [True])
        with closing(store.connect(path,read_only=True)) as c:
            sig = h._file_signature(path)
            sql=[]
            c.set_trace_callback(sql.append)
            for when in (NOW, tomorrow, later):
                row = h._event(c,str(path),sig,eid,when)
                assert row == store._any_event(c,eid,when)
            assert any("source=" in s.replace(" ", "") and "source_key" in s for s in sql)
            assert h._event(c,str(path),sig,"not-listed",later) is None
            store.put_many(writer, [ev("atp:2","espn",NOW,"scheduled")])
            row=h._event(c,str(path),sig,"atp:2",later)
            assert row is not None and row == store._any_event(c,"atp:2",later)
            monkeypatch.setenv("SPORTS_EVENT_SEEK_1213", "0")
            assert h._event(c,str(path),sig,"atp:2",NOW) == store._any_event(c,"atp:2",NOW)


def test_no_old_forecast_between_new_schedule_and_worker_refresh(tmp_path, monkeypatch):
    import json
    o, m = fixture()
    current = dict(o, start=m["start"], offer_id="other", scope="full_game")
    k, valid = fc.offer_key(o), fc.offer_key(current)
    monkeypatch.setattr(fc.boards, "root", lambda s:tmp_path)
    path = tmp_path / "forecasts.json"
    path.write_text(json.dumps(dict(sport="tennis",at=NOW,forecasts={k:{"grade":"A"},valid:{"grade":"B"}})))
    original = path.read_bytes()
    fact = {"identity": {"competition": "atp_challenger"}, "event":m}
    data = dict(offers=[o, current], research={r.key(o):fact, r.key(current):fact})
    result = fc.attach("tennis",data)
    assert result["forecasts"] == {valid:{"grade":"B"}}
    data["research"][r.key(o)] = {"identity":None,"schedule_history":{"games":[historical(m)]}}
    assert fc.attach("tennis",data)["forecasts"] == result["forecasts"]
    assert path.read_bytes()==original


def test_unparseable_lower_tour_start_fails_closed():
    from sports import tennis_schedule as ts
    o, m = fixture()
    fact = dict(identity={"competition":m["competition"]}, event=dict(m,start="TBD"))
    assert ts.time_changed(o, fact)
    assert not ts.time_changed(dict(o,sport="soccer"),fact)


@pytest.mark.parametrize("reason", ["unlinked_with_history", "retimed"])
def test_zero_budget_never_restores_an_earlier_recommendation(tmp_path, monkeypatch, reason):
    import json
    import sqlite3
    o, m = fixture()
    o.update(sides={"over":{"multiplier":1.0},"under":{"multiplier":1.0}})
    monkeypatch.setattr(fc.boards,"root",lambda s:tmp_path)
    monkeypatch.setattr(fc.boards,"board",lambda _: (200, {"offers":[o]}))
    monkeypatch.setattr(fc,"storage",lambda s:dict(full=False))
    monkeypatch.setattr(fc,"connect",lambda s:sqlite3.connect(":memory:"))
    malformed = {"identity":None,"schedule_history":{"games":[historical(m)]}}
    conflict = {"identity":{"competition":m["competition"]}, "event":m}
    fact = malformed if reason=="unlinked_with_history" else conflict
    monkeypatch.setattr(fc.research,"saved",lambda s:{"players":{r.key(o): fact}})
    f=tmp_path/"forecasts.json"
    f.write_text(json.dumps(dict(sport="tennis",at=NOW,forecasts={fc.offer_key(o):dict(
        grade="Lean",offer_id="a",platform=o["platform"],start=o["start"],stat="games_won",units=0)})))
    result=fc.publish("tennis",NOW,budget_s=0)
    assert result["pending"].get("budget") == 1
    assert result["pending"].get("carried") == 0
    assert result["published"] == 0
    assert not json.loads(f.read_text())["forecasts"]
