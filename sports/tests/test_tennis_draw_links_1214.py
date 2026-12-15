"""Independent fixture, identity, withdrawal, and record safety cases."""
from contextlib import closing

import pytest

from sports import expansion_history as h, expansion_research as r, store
from sports import tennis_draw_links as links, tennis_schedule as ts
from sports.expansion import isolated_database
from sports.contracts import Event, StatObservation

NOW = '2026-12-14T02:20:00Z'
START = '2026-12-14T05:30:00Z'
LATER = '2026-12-14T06:38:00Z'


def quote(**kw):
    base = dict(platform="underdog", sport="tennis", scope="full_game", line=9.5,
                stat="games_won", sides={"over": {}, "under": {}}, variant="balanced",
                start=START, observed_at=NOW, event_id="tennis:underdog:1",
                player_id="tennis:underdog:267d886e-527c-44e0-98ab-eae0c719371e",
                offer_id="one", revision="v1", player="Daniil Sarksian", opponent="M Rifqi Fitriadi",
                competition="ATP Challenger Nonthaburi 4", tour="atp")
    return {**base, **kw}


def game():
    return dict(event_id="atp:365scores:atp_challenger:7862:123", competition="atp_challenger",
                status="scheduled", start=START, name="Nonthaburi", participants=[
                    dict(id="atp:player:365scores:76953", name="Sarksian D."),
                    dict(id="atp:player:365scores:74568", name="M Rifki Fitriadi")])


def double_listing():
    a = quote(platform="prizepicks", player="Lisa Pigato", opponent="Aneta Laboutkova",
              tour=None, competition=None, variant="standard", event_id="tennis:prizepicks:11",
              player_id="tennis:prizepicks:22")
    b = quote(player=a["player"], opponent=a["opponent"], player_id="tennis:underdog:33",
              tour="wta", competition="WTA 125K Limoges", stat="games_played", line=23.5)
    lower = dict(event_id="wta:365scores:wta125:6192:33", competition="wta125",
                 name="Limoges Challenger", status="scheduled", start=START, participants=[
                     dict(id="wta:player:365scores:1", name=a["player"]),
                     dict(id="wta:player:365scores:2", name=a["opponent"])])
    upper = dict(event_id="wta:espn:wta:504-2026:44", competition="wta",
                 name="Open BLS de Limoges", status="scheduled", start=LATER, participants=[
                     dict(id="wta:player:espn:11", name=a["player"]),
                     dict(id="wta:player:espn:22", name=a["opponent"])])
    return a, b, lower, upper


def test_exact_pair_and_cross_source_draw():
    a, b, l, u = double_listing()
    assert not h.resolve(a, [l, u])
    checked = links.checked([b, dict(b, line=17.5), a], [l, u], NOW)
    assert checked.lookup(a, a) == h.resolve(b, [l, u]) == h.resolve(a, [l])
    assert not checked.resolve(b)  # ordinary labelled path
    o, m = quote(), game()
    assert not h.resolve(o, [m])
    checked = links.checked([o], [m], NOW)
    assert checked.lookup(o, o) == dict(event_id=m["event_id"], competition="atp_challenger",
                                         player_id=m["participants"][0]["id"])
    assert checked.lookup(dict(o, variant="alternate", line=11.5), o)
    assert not checked.lookup(dict(o, opponent="Another Player"), o)
    assert not checked.lookup(o, None)


@pytest.mark.parametrize("change", [
    dict(variant="alternate"), dict(sport="soccer"), dict(player_id="tennis:underdog:2"),
    dict(platform="prizepicks"), dict(event_id="football:underdog:1"), dict(competition_code="atp"),
    dict(tour="wta"), dict(competition="ATP Challenger Nonthaburi 5"), dict(start=LATER),
    dict(start="not-a-date"), dict(observed_at="2026-12-14T02:14:59Z"),
    dict(observed_at="2026-12-14T02:20:01Z"), dict(player="D. Sarksian"),
    dict(opponent="M Rifki Fitriadi"), dict(player_id=None)
])
def test_never_fuzzy_or_backdate(change):
    o = quote(**change)
    assert not links.checked([o], [game()], NOW).resolve(o)


@pytest.mark.parametrize("change", [dict(status="live"), dict(status="cancelled"), dict(status=None),
    dict(start=LATER), dict(competition="atp"), dict(name="Elsewhere"), dict(event_id="atp:365scores:atp_challenger:7863:123"),
    dict(participants=[]), dict(participants=game()["participants"] + [dict(id="foo", name="Bar")])])
def test_one_unambiguous_scheduled_event(change):
    o = quote()
    assert not links.checked([o], [dict(game(), **change)], NOW).resolve(o)


def test_replay_cannot_reuse_or_cross_a_clock(monkeypatch):
    o, m = quote(), game()
    assert not links.checked([o], [m, dict(m, start=LATER)], NOW).resolve(o)
    assert not links.checked([o], [m], START).resolve(dict(o, observed_at=START))
    m["participants"][1]["id"] += "9"
    assert not links.checked([o], [m], NOW).resolve(o)
    monkeypatch.setenv("SCOUT_TENNIS_NAMES_1213", "0")
    assert not links.checked([o], [game()], NOW).resolve(o)
    monkeypatch.setenv("SCOUT_TENNIS_CURRENT_DRAW", "0")
    assert links.checked([o], [game()], NOW) is None


def test_draw_requires_both_books_and_unique_two_schedules():
    a, b, l, u = double_listing()
    for other in ([], [dict(b, start=LATER)], [dict(b, player="Pigato L.")],
                  [dict(b, observed_at="2026-12-12T00:00:00Z")],
                  [b, dict(b, event_id="tennis:underdog:other")], [dict(b, competition="WTA Limoges")]):
        assert not links.checked([a] + other, [l, u], NOW).resolve(a)
    for matches in ([u], [l], [l, dict(u, status="cancelled")], [l, dict(u, name="Another tournament")],
                    [l, dict(u, start="2026-12-14T05:10:00Z")], [dict(l, status="final"), u],
                    [dict(l, event_id="wta:365scores:wta125:9000:33"), u], [l, u, dict(u)]):
        assert not links.checked([a, b], matches, NOW).resolve(a)


def test_research_store_and_immediate_withdrawal(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(r, "now_utc", lambda: NOW)
    root = tmp_path/"tennis"
    root.mkdir()
    m, o = game(), quote()
    monkeypatch.setattr(r.boards, "board", lambda q: (200, {"offers": [o]}))
    h.atomic_json(root/"current-matches.json", [m])
    db = isolated_database(tmp_path, "atp_challenger")
    with closing(store.connect(db)) as c:
        pid = m["participants"][0]["id"]
        old = "atp:365scores:atp_challenger:7862:111"
        known = '2026-12-10T08:00:00Z'
        rows = [Event(old, "atp", 2026, "unknown", None, None, '2026-12-10T04:00:00Z',
                      "365scores", status="final", observed_at=known, known_at=known),
                StatObservation(old,"atp",pid,"player","full_game","no","games_won","count",
                                12,"played","365scores","1",True,known,known),
                Event(m["event_id"],"atp",2026,"unknown",None,None,START,"365scores",
                      status="scheduled",observed_at=NOW,known_at=NOW)]
        outcome = store.put_many(c, rows)
        assert not outcome.get("quarantined"), outcome
    def run(budget=8):
        r._publish("tennis", budget_s=budget, results_at=NOW)
        return r.saved("tennis")["players"][r.key(o)]
    fact = run()
    assert fact["identity"]["player_id"] == pid
    assert [g["value"] for g in fact["games"]] == [12]
    assert not ts.conflict(o, fact)
    assert ts.conflict(dict(o, start=LATER), fact)
    assert ts.conflict(dict(o, opponent="Different Player"), fact)
    assert run()["identity"] == fact["identity"]
    monkeypatch.setenv("SCOUT_TENNIS_CURRENT_DRAW", "0")
    assert ts.conflict(o, fact)
    retired = run(0)
    assert not retired["identity"] and ts.conflict(o, retired)
    monkeypatch.delenv("SCOUT_TENNIS_CURRENT_DRAW")
    assert run()["identity"] == fact["identity"]
    h.atomic_json(root/"current-matches.json", [dict(m, status="cancelled")])
    retired = run()
    assert not retired["identity"] and ts.conflict(o, retired)


def test_retry_withdrawn_only_when_both_current_books_reprove_the_draw():
    a, b, lower, upper = double_listing()
    k = r.key(a)
    old = {k: dict(identity=None, draw_withdrawn=True, checked_at=NOW)}
    draws = links.checked([a, b], [lower, upper], NOW)

    def retry(links=draws, active={k}, member=a, prior=old, until=None):
        return r._recovered_draws({k: dict(a, variant="demon")}, prior, active, {k: member}, links, until)

    assert retry() == {k}
    assert not retry(member=dict(a, opponent="Other"))
    assert not retry(active=set())
    assert not retry(prior={k: dict(identity=None)})
    assert not retry(prior={k: dict(identity={"competition": "wta"}, draw_withdrawn=True)})
    assert not retry(until=0)
    assert not retry(links=None)
    assert not retry(links=links.checked([a], [lower, upper], NOW))
    assert not retry(links=links.checked([a, b], [dict(lower, status="cancelled"), upper], NOW))
    assert old == {k: dict(identity=None, draw_withdrawn=True, checked_at=NOW)}
