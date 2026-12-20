"""Role benchmarks read the same backed, isolated stores as player research."""
from contextlib import closing
import json

from sports import role_court as rc
from sports.contracts import Event, Player, StatObservation

AT = 1796000000


def seed(root, comp, num, observations, *, days=2, status="final"):
    sport, league = rc.COMPETITIONS[comp]
    stamp = rc.listed.iso(AT - days * 86400)
    known = rc.listed.iso(AT - days * 86400 + 3600)
    eid = f"{league}:espn:{comp}:1:{num}"
    path = root / sport / comp / "canonical.db"
    with closing(rc.store.connect(path)) as con:
        def save(row):
            receipt = rc.store.put(con, row)
            assert receipt["status"] in {"inserted", "duplicate", "revised"}, receipt
        save(Event(eid, league, 2026, "unknown", None, None, stamp, "espn", status=status,
                   observed_at=known, known_at=known))
        for pid, role, stat, scope, value, source in observations:
            pid = f"{league}:player:espn:{pid}"
            if role:
                save(Player(pid, league, "Test " + pid, position=role, observed_at=known, known_at=known))
            save(StatObservation(eid, league, pid, "player", scope, "no", stat, "count", value,
                                 "played", source, str(num), True, known, known))
        con.commit()
    return eid


def test_soccer_league_position_and_distinct_observations(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    seed(tmp_path, "eng.1", 1, [
        (1, "Forward", "shots", "regulation", 2, "espn"),
        (2, "Striker", "shots", "regulation", 0, "espn"),
        (3, "Goalkeeper", "shots", "regulation", 1, "espn"),
        (4, None, "shots", "regulation", 10, "espn"),
        (1, None, "shots", "regulation", 2, "fotmob"),
        (2, None, "shots", "first_half", 0, "espn"),
        (1, None, "goals", "regulation", 1, "espn"),
        (1, None, "goals", "regulation", 2, "fotmob"),
    ])
    seed(tmp_path, "eng.1", 2, [(1, None, "shots", "regulation", 6, "espn")], days=3)
    seed(tmp_path, "eng.1", 3, [(1, None, "shots", "full_game", 11, "espn")])
    seed(tmp_path, "eng.1", 4, [(1, None, "shots", "regulation", 12, "espn")], days=366)
    seed(tmp_path, "eng.1", 5, [(1, None, "shots", "regulation", 14, "espn")], status="scheduled")
    seed(tmp_path, "aus.1", 1, [(1, "Forward", "shots", "regulation", 8, "espn")])
    a = rc.build("soccer", AT)
    eng = a["competitions"]["eng.1"]
    assert eng["players"]["soccer:player:espn:3"] == "G"
    assert eng["cohorts"]["F"]["markets"] == {
        "shots|regulation": dict(avg=2, players=2, games=3),
        "shots|first_half": dict(avg=0, players=1, games=1)}
    assert a["competitions"]["aus.1"]["cohorts"]["F"]["markets"]["shots|regulation"]["avg"] == 8
    with monkeypatch.context() as mp:
        def fail(*_):
            raise AssertionError("unexpected cold read")
        mp.setattr(rc, "_collect", fail)
        assert rc.build("soccer", AT) == a


def test_tennis_exact_scopes_surface_and_format(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    matches = {}
    for i in range(1, 13):
        eid = seed(tmp_path, "atp", i, [(8, None, "aces", "full_game", i, "espn"),
                                        (9, None, "aces", "set1", 1, "espn")], days=i)
        matches[eid] = dict(best_of=3 if i <= 11 else 5, surface="Hard" if i < 5 else "Clay")
    path = tmp_path / "tennis" / "atp" / "matches.json"
    path.write_text(json.dumps(matches), encoding="utf8")
    tour = rc.build("tennis", AT)["competitions"]["atp"]
    assert tour["cohorts"]["atp"]["markets"]["aces|full_game"] == dict(avg=5.5, players=1, games=10)
    assert tour["contexts"]["bo5"]["cohorts"]["atp"]["markets"]["aces|full_game"]["avg"] == 12
    hard = tour["contexts"]["bo3|hard"]
    assert hard["cohorts"]["atp"]["markets"]["aces|full_game"] == dict(avg=2.5, players=1, games=4)
    assert hard["cohorts"]["atp"]["markets"]["aces|set1"] == dict(avg=1, players=1, games=4)


def test_cold_and_hot_records_are_one_population(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from sports import expansion_compact

    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    seed(tmp_path, "wta", 1, [(1, None, "aces", "full_game", 4, "espn")], days=50)
    seed(tmp_path, "wta", 2, [(2, None, "aces", "full_game", 0, "espn")], days=1)
    path = tmp_path / "tennis" / "wta" / "canonical.db"
    out = expansion_compact.compact(path, 5, now=datetime.fromtimestamp(AT, timezone.utc))
    assert out["rows"] == 1, out
    tour = rc.build("tennis", AT)["competitions"]["wta"]
    assert tour["cohorts"]["wta"]["markets"]["aces|full_game"] == dict(avg=2, players=2, games=2)


def test_interrupted_competition_retries_first_and_keeps_original_timestamp(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    for comp in ("eng.1", "aus.1"):
        seed(tmp_path, comp, 1, [(1, "Forward", "shots", "regulation", 2, "espn")])
    original = rc.build("soccer", AT)
    clock, calls = [0], []
    collect = rc._collect

    def slow(db, path, sport, comp, at, end):
        calls.append(comp)
        if len(calls) == 2:
            clock[0] += 20
            raise TimeoutError()
        return collect(db, path, sport, comp, at, end)

    monkeypatch.setattr(rc, "_collect", slow)
    monkeypatch.setattr(rc, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    later = AT + 8 * 3600
    updated = rc.build("soccer", later)["competitions"]
    assert calls == ["aus.1", "eng.1"]
    assert updated["eng.1"] == original["competitions"]["eng.1"]
    assert updated["aus.1"]["as_of"] == rc.listed.iso(later)
    assert rc.build("soccer", later)["competitions"]["eng.1"]["as_of"] == rc.listed.iso(later)
    assert calls[-1] == "eng.1"
