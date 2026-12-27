"""No price, period, athlete, forecast or clock can be borrowed by the optional NFL split reader."""
import base64
from contextlib import closing
import json
import sqlite3
import zlib

import pytest
from history_point import ladders, nfl_ladder_periods as contract
from sports import listed, listed_research as research, names, nfl_ladder_periods as reader
from sports.tests.test_nfl_period_gaps_1220 import NOW as CLOCK, PID, WHO, build
import workspace_ladders as cards
import workspace_listings as web

NOW = int(CLOCK)
FLAG = "SPORTS_NFL_LADDER_PERIODS_1226"
APP = "prizepicks"


def row(market=0):
    role, stat, label, period = contract.MARKETS[market]
    return [str(11 + market), NOW + 9000, "501", "41" if role == "QB" else "42",
            WHO if role == "QB" else "Kicker", "IND", "TEN", role, stat, label, period, 1.5, True, None, 0]


def play(i, period, title, yards, *roles):
    return dict(play_id=str(i), seq=i, period=period, type=title, yards=yards, penalty=0,
                team_id="h", offense_id="h", defense_id="v",
                athletes=json.dumps([dict(id=who, role=role) for who, role in roles]))


def seed(path, change=""):
    throw = (PID, "passer")
    kick = ("44", "kicker")
    log = [play(1, 1, "Pass Reception", 12, throw), play(2, 1, "Pass Incompletion", 0, throw),
           play(3, 2, "Field Goal Missed", 0, kick), play(4, 3, "Pass Interception Return", 0, throw),
           play(5, 4, "Field Goal Good", 40, kick, ("44", "scorer"))]
    facts = {"passing.passingAttempts": 3, "passing.completions": 1, "passing.passingYards": 12,
             "passing.passingTouchdowns": 0, "passing.interceptions": 1}
    kicks = {"kicking.fieldGoalsMade": 1, "kicking.fieldGoalAttempts": 2,
             "kicking.extraPointsMade": 0, "kicking.extraPointAttempts": 0}
    db, _ = build([(facts, log)] * 3)
    with closing(db):
        db.execute("CREATE TABLE sports_game_plays_z(league,event_id,cols,data)")
        keys = list(log[0])
        for n in range(1, 4):
            plays = [dict(p) for p in log]
            if n == 1:
                if change == "assignment":
                    plays[0]["offense_id"] = "v"
                elif change == "penalty":
                    plays[1]["penalty"] = 1
                elif change == "duplicate_passer":
                    plays[0]["athletes"] = play(1, 1, "x", 1, throw, throw)["athletes"]
                elif change == "bad_total":
                    db.execute("UPDATE sports_game_players SET stats=? WHERE event_id='1'",
                               (json.dumps({**facts, "passing.interceptions": 0}),))
                elif change == "no_kicker":
                    plays[2]["athletes"] = "[]"
                elif change == "wrong_scorer":
                    plays[4]["athletes"] = play(5, 4, "x", 40, kick, ("45", "scorer"))["athletes"]
                elif change == "truncated":
                    plays.pop()
                elif change == "clock":
                    db.execute("UPDATE sports_game_games SET fetched_at=start WHERE event_id='1'")
            packed = json.dumps([[p[k] for k in keys] for p in plays]).encode()
            db.execute("INSERT INTO sports_game_plays_z VALUES('nfl',?,?,?)",
                       (str(n), ",".join(keys), base64.b64encode(zlib.compress(packed)).decode()))
            db.execute("INSERT INTO sports_game_players VALUES ('nfl',?,?,?,?,?,?,?,?,1)",
                       (str(n), names.key("Kicker"), "Kicker", "44", "h", "v", 1, json.dumps(kicks)))
        db.commit()
        with closing(sqlite3.connect(path / "games.db")) as output:
            db.backup(output)
    root = path / "feed"
    root.mkdir()
    primary = row()
    primary[0], primary[3], primary[10] = "111", "94", "full_game"
    rows = [primary]
    extra = [("demon", row(n)) for n in range(3)]
    if change == "second_owner":
        alt = row()
        alt[0], alt[3] = "123", "77"
        extra.append(("demon", alt))
    doc = dict(v=1, league="nfl", book=APP, at=NOW, rows=rows, ladders=ladders.pack(extra, rows))
    listed._path(root, "nfl", APP).write_text(json.dumps(doc, separators=(",", ":")))
    return root


def run(root, monkeypatch, on):
    monkeypatch.setenv(FLAG, str(int(on)))
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    monkeypatch.setenv("SPORTS_PERIOD_SUMMARIES_1213", "1")
    (root / "listed-nfl-stats.json").unlink(missing_ok=True)
    result = research.run(root, NOW, seconds=5)
    assert isinstance(result["nfl"], int), result
    return json.loads(listed.response(root, "nfl", NOW)[1])


@pytest.mark.parametrize("change,kept", [
    ("", "012"), ("assignment", "2"), ("penalty", "2"), ("duplicate_passer", "2"),
    ("bad_total", "2"), ("no_kicker", "01"), ("wrong_scorer", "01"), ("second_owner", "2"),
    ("truncated", ""), ("clock", ""), ("memory", "2"), ("budget", ""), ("wire", ""),
])
def test_real_listed_worker_preserves_every_original_receipt(tmp_path, monkeypatch, change, kept):
    root = seed(tmp_path, change)
    first = run(root, monkeypatch, False)
    memo = root / "listed-nfl-periods.v1"
    initial = memo.read_bytes()
    if change in ("memory", "budget", "wire"):
        monkeypatch.setattr(reader, {"budget": "BUDGET", "memory": "PACKED_LIMIT", "wire": "WIRE_LIMIT"}[change], 0)
    second = run(root, monkeypatch, True)
    assert memo.read_bytes() == initial
    doc = second["research"]
    assert contract.FIELD not in first["research"]
    assert first["research"] == {k: v for k, v in doc.items() if k != contract.FIELD}
    assert set(doc.get(contract.FIELD, {})) == {contract.key(row(int(i))) for i in kept}
    assert second["books"] == first["books"]
    if change:
        return
    # An unexpired quote may survive a newly expired research receipt.
    now = NOW + contract.AGE - 1
    second["books"][0]["at"] = now
    import grade_every
    monkeypatch.setattr(web.time, "time", lambda: now)
    view = web.build("nfl", None, second, now)
    assert view["stop"] == now + 1
    for i, value in enumerate((2, 0, 0)):
        rid = cards._id("nfl", row(i), "demon")
        rec, games, _ = cards.resolve(view, rid, now)["cards"][APP, rid]
        r = json.loads(rec)
        assert [v[-1] for v in json.loads(games)] == [value] * 3
        assert r["view_only"] and r["research_only"] and not r["slip_ok"]
        assert r["scout"]["units"] == 0 and not r["scout"]["projection"] and not r.get("point_estimate")
        assert r["scout"]["grade"] is None and r["scout"]["side"] is None
        response = web.line(view, APP, rid)
        assert response[0] == 200
        doc = json.loads(response[1])
        assert doc["forecast"] is None and [g["value"] for g in doc["history"]["series"]] == [value] * 3
        for shown in (grade_every.view(r, now=now), *grade_every.for_slips("nfl", [r])):
            assert shown["slip_ok"] is False and shown.get("manual_track") is not True
            assert shown["scout"]["grade"] is None and shown["scout"]["units"] == 0
        assert not cards.resolve(view, rid, now + 1)
        rebuilt = web.build("nfl", None, second, now + 1)
        raw, blank, _ = cards.resolve(rebuilt, rid, now + 1)["cards"][APP, rid]
        assert json.loads(raw)["offer"] == r["offer"] and not json.loads(blank)


@pytest.mark.parametrize("pos,value", [
    (1, NOW + 8999), (2, "502"), (3, "45"), (4, "Different"), (5, "TEN"), (6, "HOU"),
    (7, "K"), (8, "pass_int"), (9, "Pass Comp"), (10, "first_half"), (12, None), (14, 1),
])
def test_exact_alternate_only_binds_the_offered_scope(monkeypatch, pos, value):
    monkeypatch.setenv(FLAG, "1")
    r = row()
    k = contract.key(r)
    games = [["123", NOW - 18000, NOW - 500, "IND", "TEN", 7]]
    receipt = contract.pack(k, NOW, PID, games)
    proof = dict(v=1, league="nfl", at=NOW, **{contract.FIELD: {k: receipt}})

    def read(event=None, at=NOW):
        return contract.lookup(r, proof, at, event, web._team)

    assert read()[1][0][-1] == 7 and read()[2] is None
    assert not read({"id": "nfl:espn:123"}) and not read(at=NOW-1) and not read(at=NOW+2400)
    games[0][-1] = 1
    assert not read()
    games[0][-1] = 7
    r[pos] = value
    assert not read()


@pytest.mark.parametrize("pos,bad", [
    (0, "invalid"), (1, NOW + 10), (2, NOW + 1), (2, NOW - 20000), (3, "TEN"),
    (4, "IND"), (5, True), (5, -1), (5, 999),
])
def test_bad_source_rows_stay_held_even_if_sealed(monkeypatch, pos, bad):
    monkeypatch.setenv(FLAG, "1")
    r = row()
    k = contract.key(r)
    game = ["123", NOW - 18000, NOW - 500, "IND", "TEN", 7]
    game[pos] = bad
    proof = dict(v=1, league="nfl", at=NOW, **{contract.FIELD: {k: contract.pack(k, NOW, PID, [game])}})
    assert not contract.lookup(r, proof, NOW, None, web._team)


def test_reused_id_prior_club_and_switched_off_do_not_supply_stats(monkeypatch):
    r = row()
    k = research.binding("nfl", r)
    other = row()
    other[10] = "full_game"
    other[3] = "99"
    assert contract.unique(r, contract.conflicts([other, r]))
    other[3], other[4] = r[3], "Different Player"
    assert not contract.unique(r, contract.conflicts([r], [[ladders.identity(other), []]]))
    active = reader.Samples([r], set())
    active.bind({k: PID}, {k})
    assert not active.bound
    monkeypatch.delenv(FLAG, raising=False)
    assert reader.candidates("nfl", [r], {"ladder_photo_rows": 1}) is not None
    monkeypatch.setenv(FLAG, "0")
    assert reader.candidates("nfl", [r], {"ladder_photo_rows": 1}) is None
    monkeypatch.setenv(FLAG, "1")
    assert reader.candidates("nba", [r], {"ladder_photo_rows": 1}) is None


def _sample_game(pid, i, problem=""):
    game = [str(i), NOW - i * 86400, NOW - i * 86400 + 15000, "IND", "TEN"]
    if problem == "missing":
        return game, None
    if problem == "transfer":
        game[3] = "JAX"
    passer = pid, "passer"
    plays = [play(1, 1, "Pass Reception", 12, passer), play(2, 1, "Pass Incompletion", 0, passer),
             play(3, 2, "Timeout", 0), play(4, 3, "Pass Interception Return", 0, passer),
             play(5, 4, "Timeout", 0)]
    if problem == "penalty":
        plays[0]["penalty"] = 1
    cols = list(plays[0])
    body = json.dumps([[p[c] for c in cols] for p in plays]).encode()
    packed = reader.research_periods.Packed(dict(cols=",".join(cols),
                                                data=base64.b64encode(zlib.compress(body)).decode()))
    return game, (packed, len(plays), "h", "v", (3, 1, 12, 0, 1), 1)


@pytest.mark.parametrize("problems,expected", [
    ({1: "penalty"}, ["1", "11"]),
    ({1: "missing"}, ["11"]),
    ({1: "transfer"}, ["11"]),
    ({2: "penalty", 3: "transfer"}, ["1", "2", "11"]),
    ({2: "missing", 3: "penalty"}, ["1", "3", "11"]),
])
def test_ineligible_qb_cannot_consume_next_complete_sample(monkeypatch, problems, expected):
    from types import SimpleNamespace

    monkeypatch.setenv(FLAG, "1")
    trial = reader.Samples([], set())
    other = row()
    other[3:5] = ["43", "Other Player"]
    trial.bound["99"] = [other]
    trial.bound[PID] = [row(), row(1)]
    trial.logs["99"] = [_sample_game("99", i, problems.get(i)) for i in range(1, 11)]
    trial.logs[PID] = [_sample_game(PID, 11)]
    reads, metrics = [], {}
    original = reader.store.plays

    def counted(db, lg, eid):
        reads.append(eid)
        return original(db, lg, eid)

    monkeypatch.setattr(reader.store, "plays", counted)
    monkeypatch.setattr(reader, "time", SimpleNamespace(monotonic=lambda: len(reads) * .025))
    proof = json.loads(trial.append(b'{"v":1}', {}, NOW, 1, reader.WIRE_LIMIT, web._team, metrics))
    assert set(proof.get(contract.FIELD, {})) == {contract.key(row()), contract.key(row(1))}
    proof.update(league="nfl", at=NOW)
    assert [contract.lookup(row(i), proof, NOW, None, web._team)[1][0][-1] for i in (0, 1)] == [2, 0]
    assert reads == expected and metrics == {"ladder_period_ready": 2}


@pytest.mark.parametrize("cost,kept", [(0, True), (.025, False)])
def test_complete_walk_required_even_with_one_permitted_early_gap(monkeypatch, cost, kept):
    from types import SimpleNamespace

    trial = reader.Samples([], set())
    trial.bound[PID] = [row()]
    trial.logs[PID] = [_sample_game(PID, i, "penalty" if i in (2, 4) else "") for i in range(1, 11)]
    reads, metrics = [], {}
    original = reader.store.plays

    def counted(db, lg, eid):
        reads.append(eid)
        return original(db, lg, eid)

    monkeypatch.setattr(reader.store, "plays", counted)
    monkeypatch.setattr(reader, "time", SimpleNamespace(monotonic=lambda: len(reads) * cost))
    proof = json.loads(trial.append(b'{"v":1}', {}, NOW, 1, reader.WIRE_LIMIT, web._team, metrics))
    if kept:
        assert [g[0] for g in proof[contract.FIELD][contract.key(row())][2]] == ["1", "3", "5", "6", "7", "8", "9", "10"]
        assert len(reads) == 10
    else:
        assert contract.FIELD not in proof and metrics == {"ladder_period_budget": True}
