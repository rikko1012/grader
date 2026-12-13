"""Record sets, cache keys and participation inputs stay identical under the faster reads."""

from contextlib import closing
import random

import pytest

from sports import settled_scan as fast, results_public as rp, snapshots, store, without


def _put(
    db,
    i,
    kind,
    league,
    event,
    stat="x",
    source="s",
    key=None,
    revision=1,
    late=0,
    pid="p",
    participation="played",
):
    db.execute(
        """INSERT INTO records(kind,record_id,source,source_key,revision,content_hash,schema_version,league,
    event_id,player_id,stat,known_at,stored_at,payload,late) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            kind,
            str(i),
            source,
            key or str(i),
            revision,
            str(i),
            "t",
            league,
            event,
            pid,
            stat,
            "at",
            "at",
            store._pack(dict(participation=participation)),
            late,
        ),
    )


@pytest.mark.parametrize("seed", [1, 2, 3, 5, 11])
def test_no_change_in_keys_or_ever_settled(seed, tmp_path, monkeypatch):
    rng = random.Random(seed)
    with closing(store.connect(tmp_path / "c.db")) as db:
        i = 0
        for league in ["nfl", "nba"]:
            other = "nfl" if league == "nba" else "nba"
            for k in range(25):
                # Late rows count in Results, case-insensitive LIKE keeps original exact equality on event.
                e = (league.upper() if k % 3 == 0 else league) + ":" + str(k)
                for j in range(rng.randrange(6)):
                    i += 1
                    _put(db, i, "forecast", league if k % 4 else other, e, late=j % 2)
                for j in range(rng.randrange(6)):
                    i += 1
                    _put(db, i, "settlement", rng.choice((league, other, None)), e, late=j % 2)
            i += 1
            _put(db, i, "settlement", league, None)
        db.commit()
        db.execute("PRAGMA query_only=ON")
        for league in ["nfl", "nba"]:
            monkeypatch.setenv("SPORTS_SETTLED_SCAN_1213", "0")
            ref = snapshots.results_events(db, league)
            batches = rp.event_batches(db, league)
            assert fast.events(db, league) is None
            monkeypatch.delenv("SPORTS_SETTLED_SCAN_1213")
            assert fast.events(db, league) == ref == snapshots.results_events(db, league)
            assert fast.batches(db, league) == batches
            plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + fast.EVENTS, (league + ":%", league))]
            assert sum("records_event" in x for x in plan) >= 2
            assert not any("SCAN records" in x for x in plan)


@pytest.mark.parametrize("league", ["nba", "nfl"])
def test_heads_include_corrections_and_dnp_precedence(tmp_path, monkeypatch, league):
    with closing(store.connect(tmp_path / (league + ".db"))) as db:

        def add(i, **kw):
            props = dict(stat="min", key="key0", participation="did_not_play")
            props.update(kw)
            _put(db, i, "stat", league, "event", **props)

        add(1)
        add(2, revision=3, late=1, participation="played")
        add(3, key="key1", source="two", stat="shots", participation="played")
        add(4, key="key2", revision=4, pid="q", participation="inactive")
        add(5, key="key2", revision=1, pid="q", participation="played")
        add(6, key="key3", pid="r", participation="unreported")
        add(7, key="key4", pid=None)
        add(8, key="key5", pid="z", participation="played")
        add(9, key="key6", pid="z")
        add(10, key="key7", pid="p7", revision=2, participation="played")
        add(11, key="key7", pid="p7", revision=1)
        db.commit()
        for correction in (False, True):
            if correction:
                add(12, key="key7", revision=3, pid="p7", participation="inactive")
            monkeypatch.setenv("SPORTS_SETTLED_SCAN_1213", "0")
            assert fast.participation(db, league) is None
            expected = without._participation(db, league)
            monkeypatch.delenv("SPORTS_SETTLED_SCAN_1213")
            assert fast.participation(db, league) == without._participation(db, league) == expected
            assert expected == {
                ("event", "p"): "played" if league == "nfl" else "dnp",
                ("event", "q"): "dnp",
                ("event", "z"): "played",
                ("event", "p7"): "dnp" if correction else "played",
            }
        name, sql = fast.query(league)
        plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, (league,))]
        assert any(name in s for s in plan)


def test_missing_indexes_fall_back_and_reordering_does_not_relabel(tmp_path, monkeypatch):
    with closing(store.connect(tmp_path / "c.db")) as db:
        _put(db, 1, "stat", "nba", "nba:1", stat="min")
        _put(db, 2, "forecast", "nba", "nba:1")
        _put(db, 3, "settlement", "nba", "nba:1")
        for idx in ("records_ident_rev", "records_event"):
            db.execute("DROP INDEX " + idx)
        assert fast.participation(db, "nba") is None
        assert without._participation(db, "nba") == {("nba:1", "p"): "played"}
        assert fast.events(db, "nba") is None
        assert fast.batches(db, "nba") == [["nba:1"]]
        assert fast.events(db, "soccer") is None


def test_plan_only_read_preserves_snapshot_hash(tmp_path, monkeypatch):
    from sports import results_cache as cache

    with closing(store.connect(tmp_path / "c.db")) as db:
        if not hasattr(cache, "_code"):
            pytest.fail("missing cache version")
        monkeypatch.setenv("SPORTS_SETTLED_SCAN_1213", "0")
        a = cache._code()
        monkeypatch.delenv("SPORTS_SETTLED_SCAN_1213")
        assert cache._code() == a
        _put(db, 1, "forecast", "nba", "nba:1")
        assert fast.batches(db, "nba") == []
        _put(db, 2, "settlement", "nba", "nba:1")
        assert fast.batches(db, "nba") == [["nba:1"]]
        sig = cache._sig(db, ["nba:1"])
        _put(db, 3, "settlement", "nba", "nba:1")
        assert sig != cache._sig(db, ["nba:1"])


def test_noncanonical_unique_key_cannot_break_ties(tmp_path):
    with closing(store.connect(tmp_path / "c.db")) as db:
        db.execute("DROP INDEX records_ident_rev")
        db.execute("CREATE UNIQUE INDEX records_ident_rev ON records(record_id)")
        _put(db, 1, "stat", "nba", "nba:1", stat="min", key="k")
        _put(db, 2, "stat", "nba", "nba:1", stat="min", key="k", participation="inactive")
        assert fast.participation(db, "nba") is None
