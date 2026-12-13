"""A time mismatch alone is never enough to associate a prop to a match."""
import json
from pathlib import Path
import pytest
from sports.new_sports import cod_extra, cod_slots, identity, offers, settle


AT = "2026-12-13T10:00:00+00:00"
EARLY = "2026-12-13T19:00:00+00:00"
LATE = "2026-12-13T20:30:00+00:00"


def slate():
    books, events, players = [], [], []
    for i, (book, src) in enumerate([(EARLY, LATE), (LATE, EARLY)]):
        teams = [dict(id=i*2+j+1, aliases=[f"team{2*i+j+1}"]) for j in range(2)]
        eid = f"cod:breakingpoint:{i+100}"
        events.append(dict(id=eid, sport="cod", source="breakingpoint", observed_at=AT, status="scheduled",
                           start=src, teams=teams, context=dict(title_id=15, tournament_id=300, best_of=5)))
        for j in range(8):
            pid = f"cod:breakingpoint:{10*i+j}"
            nick = f"test{i}-{j}"
            team = teams[j//4]
            players.append(dict(id=pid, name=nick, team_id=team["id"], sport="cod", event_id=eid, observed_at=AT))
            books.append(dict(player_id=f"cod:prizepicks:{10*i+j}", player=nick, sport="cod", platform="prizepicks",
                              event_id=f"cod:prizepicks:{i+44}", team=team["aliases"][0], stat="kills", scope="maps1_2",
                              teams=[], variant="standard", observed_at=AT, start=book, opponent=teams[1-j//4]["aliases"][0]))
    return books, events, players


def test_reciprocal_slots_are_bound_to_exact_players_and_earliest_lock():
    books, events, players = slate()
    assert all(not identity.resolve(o, events, players, now=AT)["resolved"] for o in books)
    result = cod_slots.paired(books + [dict(books[0], stat="kd_ratio")], events, players, AT)
    assert len(result) == 16
    for o in books:
        ident = result[cod_slots.person(o)]
        assert ident["event_id"] != o["event_id"]
        assert settle.identity_problem(o, ident, at=AT) is None
        assert settle.identity_problem(o, ident, at=EARLY)
        assert settle.identity_problem(dict(o, player="somebody else"), ident, at=AT)
        assert settle.identity_problem(dict(o, opponent="other"), ident, at=AT)
        ident["proof"]["paired_slot"][2] = AT
        assert settle.identity_problem(o, ident, at=AT)
    assert not cod_slots.paired(books, events, players, EARLY)


@pytest.mark.parametrize("mutate", [
    lambda b,e,p: b.pop(),
    lambda b,e,p: p.pop(),
    lambda b,e,p: p[0].update(name="other"),
    lambda b,e,p: p[0].update(roster_basis=["estimated"]),
    lambda b,e,p: p[0].update(team_id=2),
    lambda b,e,p: e.pop(),
    lambda b,e,p: e[1]["context"].update(title_id=14),
    lambda b,e,p: e[1]["context"].update(tournament_id=301),
    lambda b,e,p: e[1].update(start="2026-12-13T19:01:00Z"),
    lambda b,e,p: e.append(dict(e[0], id="cod:breakingpoint:999")),
    lambda b,e,p: b[0].update(observed_at="2026-12-13T09:54:59Z"),
    lambda b,e,p: b[0].update(variant="demon"),
    lambda b,e,p: b[0].update(sport="valorant"),
    lambda b,e,p: b[0].update(opponent="different"),
    lambda b,e,p: b[0].update(platform="underdog"),
])
def test_never_guess_rematches_incomplete_rosters_or_just_a_similar_clock(mutate):
    books, events, players = slate()
    mutate(books, events, players)
    assert not cod_slots.paired(books, events, players, AT)


def test_combination_needs_both_named_singles_same_team_and_period():
    books, events, players = slate()
    swaps = cod_slots.paired(books, events, players, AT)
    def resolve(name):
        o = dict(books[0], stat="combo_kills", player=name, player_id="cod:prizepicks:299")
        return cod_extra.partners(o, books, swaps, events, players, AT, {})
    assert resolve("test0-1 + test0-0")["partner"] == "cod:breakingpoint:0"
    assert not resolve("test0-0 + test0-0")
    assert not resolve("test0-0 + test0-4")
    assert not resolve("test1-0 + test0-1")
    books[0]["scope"] = "map3"
    assert not resolve("test0-1 + test0-0")


def test_exact_label_duration_and_nonblank_name_fallback():
    assert offers.period("cod", "MAP 3 K/D", "MAP 3") == ("kd_ratio", "map3")
    assert offers.period("cod", "Series K/D", "Full") == ("kd_ratio", "series")
    assert offers.period("cod", "Series K/D", "MAP 3") == (None, None)
    assert offers.period("valorant", "Series K/D", "Full") == (None, None)
    path = Path(__file__).parent/"fixtures/new_sports_1210/pp_cod.json"
    body = json.loads(path.read_text())
    body["data"] = body["data"][:1]
    item = body["data"][0]
    item["attributes"]["stat_type"] = "MAPS 1-2 Kills (Combo)"
    ref = item["relationships"]["new_player"]["data"]
    player = next(i for i in body["included"] if i["type"] == ref["type"] and i["id"] == ref["id"])
    player["attributes"].update(combo=True, display_name="", name="Player A + Player B")
    parsed = offers.prizepicks(body, "cod", "2026-12-10T00:00:00+00:00")["offers"]
    assert len(parsed) == 1 and parsed[0]["stat"] == "combo_kills" and parsed[0]["player"] == "Player A + Player B"
    player["attributes"]["combo"] = False
    assert not offers.prizepicks(body, "cod", "2026-12-10T00:00:00+00:00")["offers"]


def _past():
    before = "2026-12-01T11:00:00Z"
    prior = {pid: [dict(sport="cod", source="breakingpoint", event_id="cod:breakingpoint:777",
                         player_id=pid, scope=f"map{i}", known_at=AT, start=before, opponent=2, team=1,
                         context=dict(completed=True, title_id=15, map_position=i, map_id=i+22, best_of=5),
                         stats=dict(kills=i+3, deaths=i)) for i in (1,2,3)] for pid in ("p","q")}
    game = dict(status="complete", event_id=99, id=777, best_of=5, team_1_score=3, team_2_score=0,
                team_1_id=1, team_2_id=2, winner_id=1, datetime=before, completed_at="2026-12-01T13:00:00Z")
    def card(scope="series", stat="kd_ratio"):
        scores = cod_extra.completed([game], 99, AT)
        return cod_extra.card(dict(stat=stat, scope=scope),
                              dict(player_id="p", partner="q", event_id="cod:breakingpoint:100"),
                              prior.get, 15, AT, scores)
    return prior, game, card


def test_ratio_uses_totals_and_complete_series_only():
    prior, game, card = _past()
    assert card()[0]["value"] == 15/6
    assert card("map3")[0]["value"] == 2
    game.update(team_2_score=1)
    assert card() == [] and card("map3")[0]["value"] == 2
    game.update(team_2_score=0, completed_at=LATE)
    assert card() == []
    prior["p"][-1]["stats"]["deaths"] = 0
    assert not card("map3")
    assert not card("maps1_2")


def test_combo_counts_only_shared_maps_and_refuses_incomplete_or_future_evidence():
    prior, game, card = _past()
    assert card("maps1_2", "combo_kills")[0]["value"] == 18
    for k,v in (("opponent",4),("team",4),("known_at",LATE),("scope","map3"),("player_id","p")):
        row = prior["q"][0]
        old = row[k]
        row[k] = v
        assert not card("maps1_2", "combo_kills")
        row[k] = old
    prior["q"][0]["context"]["map_id"] = 500
    assert not card("maps1_2", "combo_kills")


def test_earliest_map_lock_survives_missing_game_logs(tmp_path, monkeypatch):
    from sports.new_sports import member_research as logs, cod_maps
    books, events, players = slate()
    monkeypatch.setattr(logs.discover, "load", lambda *a:(events,players))
    monkeypatch.setattr(logs.store, "history", lambda *a, **kw: [])
    monkeypatch.setattr(cod_maps, "supplement", lambda *a:players)
    (tmp_path / "history.db").touch()
    rows = [dict(offer=dict(o, line=5.5), quote={"expires_at":LATE}) for o in books]
    # Even a market with no history adapter shares the verified game lock.
    rows.append(dict(offer=dict(books[-1], stat="other", line=2.5), quote={"expires_at":LATE}))
    assert logs.attach(tmp_path, "cod", rows, AT, 1000000, 2.5) == 0
    assert all("source_lock" not in r for r in rows[:8])
    assert all(r.get("source_lock")==EARLY and r["quote"]["expires_at"]==EARLY for r in rows[8:])
    assert all("forecast" not in r and "research_log" not in r for r in rows)
