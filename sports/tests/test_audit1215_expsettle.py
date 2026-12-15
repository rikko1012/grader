"""audit-1215 #59 / #60: soccer / tennis model settlement - an event whose store cannot be read moves to the back of
the rotation instead of blocking it (no review written: never a void on missing data); a corrected doubles final
appends a correction review. No network; test fixtures only."""

import json
from contextlib import closing

import pytest

from sports import expansion_archive, store
from sports import expansion_doubles as doubles
from sports import expansion_forecasts as model
from sports import expansion_learning as learn
from sports import expansion_review_worker as worker
from sports.tests.test_audit1128_expsettle import _event_store, _forecast, _obs
from sports.tests.test_expansion_doubles_1120 import _fixtures, _offer

AT = "2026-11-16T00:00:00Z"


def _world(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    root = tmp_path / "tennis"
    root.mkdir()
    fx = {k: dict(v, observed_at=AT) for k, v in _fixtures().items()}
    offer = dict(_offer("Luz O / Matos R", "Heliovaara H / Patten H"), start="2026-11-15T10:40:00Z")
    entry = doubles.facts(offer, fx, "2026-11-15T09:00:00Z")
    entry["event"]["status"] = "scheduled"
    f, reason = model.make_forecast(offer, entry, "2026-11-15T09:00:00Z")
    assert reason is None
    with closing(model.connect("tennis")) as c:
        c.execute(
            "INSERT INTO forecasts VALUES (?,?,?,?,?,?)",
            (f["id"], model.offer_key(offer), "atp", f["identity"]["event_id"], offer["start"], model.encode(f)),
        )
        c.commit()
    return root, fx, f


def _singles(fid, eid, start="2026-11-14T10:00:00Z"):
    with closing(model.connect("tennis")) as c:
        c.execute(
            "INSERT INTO forecasts VALUES (?,?,?,?,?,?)",
            (fid, "k-" + fid, "atp", eid, start, model.encode({"id": fid, "line": 20.5})),
        )
        c.commit()


def _checked():
    with closing(model.connect("tennis")) as c:
        return {r[0] for r in c.execute("SELECT event_key FROM checked")}


def _reviews():
    with closing(model.connect("tennis")) as c:
        return [
            (r[0], json.loads(r[1])) for r in c.execute("SELECT forecast_id, payload FROM reviews ORDER BY rowid")
        ]


def test_59_an_event_without_a_store_is_stamped_checked_and_gets_no_review(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    _singles("fc-nostore", "atp:espn:9:1")
    out = worker.settle("tennis", now=AT)
    assert "atp|atp:espn:9:1" in _checked()
    assert not [r for r in _reviews() if r[0] == "fc-nostore"] and out["added"] == 0


def test_59_an_event_whose_store_raises_no_longer_blocks_the_next_events(tmp_path, monkeypatch):
    root, fx, f = _world(tmp_path, monkeypatch)
    doubles.absorb(root, list(fx.values()), now=doubles.parse_utc(AT))
    _singles("fc-bad", "atp:espn:9:2", start="2026-11-14T09:00:00Z")  # oldest: first in the queue
    # Real cross-tour refusal before the healthy doubles event.
    with closing(store.connect(root / "atp" / "canonical.db")) as c:
        result = _obs("wta:espn:wta:9:2", "wta:player:espn:3", "aces", 3, scope="full_game", league="wta")
        assert store.put(c, result)["status"] == "inserted"
        c.commit()
    out = worker.settle("tennis", now=AT)
    assert out["added"] == 1 and out["unread"] == 1
    assert {"atp|atp:espn:9:2", "atp|" + f["identity"]["event_id"]} <= _checked()
    assert [r[0] for r in _reviews()] == [f["id"]]  # nothing written for the unread event


def _rescore(root, fx, eid, a, b, at):
    """Store the doubles final again with other linescores (a source correction, final -> final)."""
    r = dict(fx[eid])
    games = sum(a) + sum(b)
    r.update(games_played=games, observed_at=at)
    doubles.absorb(root, [r], now=doubles.parse_utc(at))
    return games


def test_60_a_corrected_doubles_final_appends_a_correction_review_and_settles_at_the_new_value(
    tmp_path, monkeypatch
):
    from sports import expansion_settle as es

    root, fx, f = _world(tmp_path, monkeypatch)
    eid = f["identity"]["event_id"]
    doubles.absorb(root, list(fx.values()), now=doubles.parse_utc(AT))
    # Existing rows emitted by the frozen worker remain authoritative.
    assert model.settle("tennis", now=AT)["added"] == 1
    first = es.results("tennis", [f["id"]])[f["id"]]
    assert first["actual"] == 22
    assert worker.settle("tennis", now="2026-11-16T01:00:00Z")["added"] == 0  # unchanged final: no new review
    assert es.results("tennis", [f["id"]])[f["id"]] == first  # same review id: same leg mark
    assert _rescore(root, fx, eid, [3, 7, 1], [6, 6, 1], "2026-11-16T02:00:00Z") == 24
    assert doubles.actual(f, root)[0] == 24
    assert worker.settle("tennis", now="2026-11-16T02:00:00Z")["added"] == 1
    got = es.results("tennis", [f["id"]])[f["id"]]
    assert got["actual"] == 24 and got["review_id"] != first["review_id"]
    assert worker.settle("tennis", now="2026-11-16T03:00:00Z")["added"] == 0  # re-read of the corrected final
    _rescore(root, fx, eid, [3, 7, 0], [6, 5, 1], "2026-11-16T04:00:00Z")  # corrected back to 22
    assert worker.settle("tennis", now="2026-11-16T04:00:00Z")["added"] == 1
    assert es.results("tennis", [f["id"]])[f["id"]]["actual"] == 22
    assert [r[1]["actual"] for r in _reviews()] == [22, 24, 22]


SOCCER_EID = "soccer:espn:eng.1:9:9"
PID = "soccer:player:espn:u1"
START = "2026-11-18T15:00:00Z"
FINAL = "2026-11-19T00:00:00Z"
NEXT = "2026-11-19T00:05:00Z"


def _pred(c, fid, comp, eid):
    c.execute(
        "INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?)",
        (
            fid,
            comp,
            eid,
            PID,
            "shots",
            "regulation",
            START,
            AT,
            learn.encode({"baseline": 1.5, "candidate": 1.75, "line_for_review": 1.5}),
        ),
    )


@pytest.mark.parametrize("optimized", ["1", "0"])
def test_full_missing_queues_never_block_a_real_result(tmp_path, monkeypatch, optimized):
    monkeypatch.setenv("SPORTS_QUEUE_READ_1213", optimized)
    monkeypatch.setenv("SOCCER_TENNIS_SETTLE_ROTATION", optimized)
    eid = _event_store(tmp_path, monkeypatch, [_obs(SOCCER_EID, PID, "shots", 2)])
    _forecast("good", eid)
    with closing(learn.connect("soccer")) as learn_db, closing(model.connect("soccer")) as c:
        _pred(learn_db, "good", "eng.1", eid)
        for i in range(100):
            key = f"soccer:espn:aus.1:{i}:{i}"
            _pred(learn_db, str(i), "aus.1", key)
            if i < 50:
                c.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?)", (str(i), str(i), "aus.1", key, AT, "{}"))
        c.commit()
        learn_db.commit()
        first = worker.settle("soccer", FINAL)
        assert first["unread"] == first["queued"] == first["visited"] == 50
        assert first["added"] == 0
        assert learn.settle_reviews(learn_db, "soccer", FINAL, 1e12) == {
            "unread": 100,
            "events_checked": 0,
            "added": 0,
        }
        assert worker.settle("soccer", NEXT)["added"] == 1
        assert learn.settle_reviews(learn_db, "soccer", NEXT, 1e12)["added"] == 1
        assert [r[0] for r in c.execute("SELECT forecast_id FROM reviews")] == ["good"]
        assert [r[0] for r in learn_db.execute("SELECT prediction_id FROM reviews")] == ["good"]


def test_corrupt_stat_skips_only_its_event_and_is_retried(tmp_path, monkeypatch):
    bad = "soccer:espn:eng.1:8:8"
    good = _event_store(tmp_path, monkeypatch, [_obs(SOCCER_EID, PID, "shots", 1)])
    _event_store(tmp_path, monkeypatch, [_obs(bad, PID, "shots", 2)], eid=bad)
    _forecast("bad", bad)
    _forecast("good", good)
    with (
        closing(store.connect(tmp_path / "soccer" / "eng.1" / "canonical.db")) as source,
        closing(learn.connect("soccer")) as c,
    ):
        payload = source.execute(
            "SELECT payload FROM records WHERE event_id=? AND kind='stat'", (bad,)
        ).fetchone()[0]
        source.execute("UPDATE records SET payload=? WHERE event_id=? AND kind='stat'", (b"corrupt", bad))
        source.commit()
        _pred(c, "bad", "eng.1", bad)
        _pred(c, "good", "eng.1", good)
        c.execute("INSERT INTO progress VALUES(?,?,?)", ("eng.1|" + bad, "before", AT))
        c.commit()
        out = worker.settle("soccer", FINAL)
        assert out["unread"] == out["added"] == 1
        assert learn.settle_reviews(c, "soccer", FINAL, 1e12) == {"added": 1, "events_checked": 1, "unread": 1}
        assert tuple(
            c.execute("SELECT signature,checked_at FROM progress WHERE event_key=?", ("eng.1|" + bad,)).fetchone()
        ) == ("before", FINAL)
        source.execute("UPDATE records SET payload=? WHERE event_id=? AND kind='stat'", (payload, bad))
        source.commit()
        assert worker.settle("soccer", NEXT)["added"] == 1
        assert learn.settle_reviews(c, "soccer", NEXT, 1e12)["added"] == 1
        assert [r[0] for r in c.execute("SELECT prediction_id FROM reviews ORDER BY id")] == ["good", "bad"]
    with closing(model.connect("soccer")) as c:
        assert [json.loads(r[0])["actual"] for r in c.execute("SELECT payload FROM reviews ORDER BY rowid")] == [
            1,
            2,
        ]


def test_worker_retries_a_failed_last_check_before_retirement(tmp_path, monkeypatch):
    monkeypatch.setenv("SOCCER_TENNIS_SETTLE_ROTATION", "1")
    root, fx, f = _world(tmp_path, monkeypatch)
    eid = f["identity"]["event_id"]
    doubles.absorb(root, list(fx.values()), now=doubles.parse_utc(AT))
    assert model.settle("tennis", now=AT)["added"] == 1
    with closing(model.connect("tennis")) as c:
        before = [tuple(r) for r in c.execute("SELECT * FROM forecasts")]
        first = tuple(c.execute("SELECT * FROM reviews").fetchone())
    (root / doubles.PATH).write_text("{", encoding="utf-8")
    broken = worker.settle("tennis", "2026-11-25T00:00:00Z")
    assert broken["unread"] == 1 and broken["added"] == 0
    later = "2026-11-25T00:10:00Z"
    _rescore(root, fx, eid, [4, 7, 0], [6, 6, 1], later)
    cycle = learn.cycle("tennis", later)
    assert cycle["published_reviews"]["added"] == 1
    assert cycle["release_allowed"] is False
    assert worker.settle("tennis", "2026-11-26T00:00:00Z")["visited"] == 0
    with closing(model.connect("tennis")) as c:
        # Normal upkeep can move a full payload to the verified archive.
        archived = list(expansion_archive.read(c, root / "archive" / "forecasts", "forecasts"))
        keys = ("id", "offer_key", "competition", "event_id", "start", "payload")
        assert [tuple(r[k] for k in keys) for r in archived] == before
        reviews = [tuple(r) for r in c.execute("SELECT * FROM reviews ORDER BY rowid")]
        assert len(reviews) == 2 and reviews[0] == first
        correction = json.loads(reviews[1][-1])
        assert correction["supersedes"] == first[0] and correction["actual"] == 24
        assert correction["book_settlement"] is False
        assert not c.execute("SELECT 1 FROM review_retry").fetchone()


@pytest.mark.parametrize("invalid", ["event", "tour", "pair", "future", "stale", "unfinished", "bool", "missing"])
def test_unverified_doubles_change_keeps_the_last_review(tmp_path, monkeypatch, invalid):
    root, fx, f = _world(tmp_path, monkeypatch)
    eid = f["identity"]["event_id"]
    doubles.absorb(root, [fx[eid]], now=doubles.parse_utc(AT))
    assert worker.settle("tennis", AT)["added"] == 1
    before = _reviews()
    row = dict(fx[eid], games_played=24)
    if invalid == "event":
        row["event_id"] += "1"
    elif invalid == "tour":
        row["tour"] = "wta"
    elif invalid == "pair":
        row["sides"] = [{"id": "other"}, {"id": "another"}]
    elif invalid == "future":
        row["observed_at"] = "2026-11-16T03:00:00Z"
    elif invalid == "stale":
        row["observed_at"] = "2026-11-15T23:00:00Z"
    elif invalid == "unfinished":
        row["status"] = "in_progress"
    elif invalid == "bool":
        row["games_played"] = True
    else:
        del row["games_played"]
    (root / doubles.PATH).write_text(json.dumps({"matches": {eid: row}}), encoding="utf-8")
    assert worker.settle("tennis", "2026-11-16T02:00:00Z")["added"] == 0
    assert _reviews() == before


def test_healthy_reviews_reproduce_the_frozen_writer_byte_for_byte(tmp_path, monkeypatch):
    monkeypatch.setenv("SOCCER_DNP_VOID", "1")
    monkeypatch.setenv("TENNIS_SET2_SETTLE", "1")
    monkeypatch.setenv("SOCCER_FM_ZERO_SETTLE", "1")

    def run(folder, write):
        folder.mkdir()
        root, fx, _ = _world(folder, monkeypatch)
        doubles.absorb(root, list(fx.values()), now=doubles.parse_utc(AT))
        eid = "atp:espn:atp:1"
        _event_store(
            folder,
            monkeypatch,
            [_obs(eid, p, "games_won", n, scope="set2", league="atp") for p, n in [("p1", 6.0), ("p2", 4.0)]],
            comp="atp",
            eid=eid,
        )
        _forecast(
            "set2",
            eid,
            comp="atp",
            stat="games_played",
            scope="set2",
            history_scope="set2",
            line=9.5,
            component_model="set2_games",
            identity={"player_id": "p1", "competition": "atp", "event_id": eid},
        )
        _event_store(
            folder,
            monkeypatch,
            [
                _obs(SOCCER_EID, PID, "shots", 3),
                _obs(SOCCER_EID, PID, "minutes", 28, source="fotmob"),
                _obs(SOCCER_EID, "u2", "appearance", 0, "did_not_play"),
            ],
        )
        _forecast("normal", SOCCER_EID)
        _forecast("zero", SOCCER_EID, stat="crosses")
        _forecast("void", SOCCER_EID, identity={"player_id": "u2", "competition": "eng.1", "event_id": SOCCER_EID})
        assert write("tennis", FINAL)["added"] == 2
        assert write("soccer", FINAL)["added"] == 3
        with closing(store.connect(folder / "soccer" / "eng.1" / "canonical.db")) as source:
            store.put_many(source, [_obs(SOCCER_EID, "u2", "minutes", 23, source="fotmob")])
        assert write("soccer", NEXT)["added"] == 1
        records = []
        for sport in ("soccer", "tennis"):
            assert write(sport, NEXT)["added"] == 0
            with closing(model.connect(sport)) as c:
                records.extend(tuple(r) for r in c.execute("SELECT * FROM reviews ORDER BY rowid"))
        return records

    assert run(tmp_path / "new", worker.settle) == run(tmp_path / "old", model.settle)
