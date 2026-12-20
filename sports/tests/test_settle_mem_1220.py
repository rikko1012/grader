"""settle-mem-1220: expansion_settle.record() streams through a TEMP table (bounded memory, independent of the store size)
and answers byte for byte what the in-memory scan answers - every env state, ties, nulls, int / float keys, hidden rows,
tennis links / unlinks / relinks. Rollback SOCCER_TENNIS_RECORD_STREAM=0; a store without reviews_forecast falls back."""
import json
import random
import sqlite3
import tracemalloc

import pytest

from sports import expansion_forecasts as forecasts, expansion_settle as es

STATES = [(vis, ded) for vis in (None, "0", "1") for ded in ("1", "0")]


def _store(sport, n, seed=1220, links=True):
    """A seeded store with every edge the record rules touch (written through expansion_forecasts.connect)."""
    rng = random.Random(seed)
    events = [i if i % 17 == 0 else (None if i % 23 == 0 else f"ev{i}") for i in range(max(4, n // 40))]
    props = [(rng.choice(events), None if rng.random() < .02 else f"pl{rng.randrange(n // 4 + 3)}",
              rng.choice(["aces", "shots", "fouls"]), rng.choice(["full_game", "first_half"])) for _ in range(max(3, n // 3))]
    rows, revs = [], []
    for i in range(n):
        ev, pl, stat, scope = rng.choice(props)
        platform = rng.choice(["prizepicks", "underdog"])
        r = rng.random()
        made = None if r < .03 else "" if r < .05 else f"2026-12-0{1 + i // 500 % 9}T{i // 40 % 24:02d}:00:00Z"  # many ties
        p = rng.choice([.5, .55, .6, .65, 1.0, 1.0001, "0.6", None, 1]) if rng.random() < .05 else round(rng.uniform(.4, .8), 4)
        f = {"id": f"f{i}", "platform": platform, "offer_id": rng.choice([rng.randrange(500), str(rng.randrange(500)), None]),
             "stat": stat, "scope": scope, "line": rng.choice([1.5, 2.5, 2, 2.0, 3]), "side": rng.choice(["over", "under"]),
             "p_side": p, "grade": rng.choice(["A", "B+", "B", "Lean", None]), "made_at": made,
             "letter_basis": "chance_payout_unknown" if rng.random() < .1 else None, "identity": {"event_id": ev, "player_id": pl}}
        rows.append((f"f{i}", json.dumps(f)))
        if rng.random() < .85:
            for _ in range(1 if rng.random() < .85 else 3):
                revs.append((f"f{i}", {"outcome": rng.choice(["over", "under", "push", None, "void"]), "actual": 1}))
    rng.shuffle(revs)
    with forecasts.connect(sport) as c:
        c.executemany("INSERT INTO forecasts VALUES (?,?,?,?,?,?)", ((fid, fid, "c", "e", "2026-12-01T00:00:00Z", pj) for fid, pj in rows))
        c.executemany("INSERT INTO reviews VALUES (?,?,?,?)", ((f"r{j}", fid, "x", json.dumps(rv)) for j, (fid, rv) in enumerate(revs)))
        if links:
            c.execute("CREATE TABLE record_corrections(id TEXT PRIMARY KEY, kind TEXT, made_at TEXT, payload TEXT)")
            cor = []
            for j in range(max(6, n // 50)):
                a, b = rng.choice(props), rng.choice([p for p in props if p[2:] == props[j % len(props)][2:]] or props)
                if j % 3 == 0:
                    cor.append(("offer_relink", {"platform": rng.choice(["prizepicks", "underdog"]), "offer_id": rng.randrange(500),
                                                 "superseded": [{"event_id": a[0], "player_id": a[1]}],
                                                 "kept": {"event_id": b[0], "player_id": b[1]}}))
                else:
                    cor.append(("identity_link", {"alias": {"event_id": a[0], "player_id": a[1]},
                                                  "canonical": {"event_id": b[0], "player_id": b[1]}}))
                    if j % 7 == 0:
                        cor.append(("identity_unlink", {"alias": {"event_id": a[0], "player_id": a[1]}}))
            c.executemany("INSERT INTO record_corrections VALUES (?,?,?,?)",
                          ((f"c{j}", k, "x", json.dumps(p)) for j, (k, p) in enumerate(cor)))
        c.commit()


def _both(monkeypatch, sport, unrounded=False):
    if unrounded:       # the printed chance before round(., 4): the float sum order must match bit for bit
        monkeypatch.setattr(es, "round", lambda x, nd=None: repr(x), raising=False)
    monkeypatch.setenv("SOCCER_TENNIS_RECORD_STREAM", "1")
    a = json.dumps(es.record(sport))
    monkeypatch.setenv("SOCCER_TENNIS_RECORD_STREAM", "0")
    b = json.dumps(es.record(sport))
    monkeypatch.delenv("SOCCER_TENNIS_RECORD_STREAM")
    if unrounded:
        monkeypatch.delattr(es, "round")
    return a, b


@pytest.mark.parametrize("sport", ["tennis", "soccer"])
def test_streamed_record_is_byte_identical_in_every_env_state(monkeypatch, tmp_path, sport):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    _store(sport, 4000, links=sport == "tennis")
    linked = 0
    for vis, ded in STATES:
        for k, v in (("SOCCER_TENNIS_RECORD_VISIBLE", vis), ("SOCCER_TENNIS_RECORD_DEDUPE", ded)):
            monkeypatch.delenv(k, raising=False) if v is None else monkeypatch.setenv(k, v)
        a, b = _both(monkeypatch, sport)
        assert a == b, (vis, ded)
        ua, ub = _both(monkeypatch, sport, unrounded=True)
        assert ua == ub, (vis, ded)
        doc = json.loads(a)
        assert doc["forecasts"] > 100 and doc["quotes"] > doc["forecasts"]
        linked += doc["corrections"]["linked_props"]
    assert sport == "soccer" or linked > 0                  # the link-joined groups were exercised


def test_default_is_streamed_and_rollback_is_the_in_memory_scan(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    _store("tennis", 300)
    monkeypatch.delenv("SOCCER_TENNIS_RECORD_STREAM", raising=False)
    want = es._record_in_memory("tennis")
    real = es._record_in_memory
    monkeypatch.setattr(es, "_record_in_memory", lambda s: pytest.fail("default must stream"))
    assert es.record_stream_on() and es.record("tennis") == want
    monkeypatch.setattr(es, "_record_in_memory", real)
    monkeypatch.setattr(es, "_record_streamed", lambda *a: pytest.fail("rollback must not stream"))
    monkeypatch.setenv("SOCCER_TENNIS_RECORD_STREAM", "0")
    assert not es.record_stream_on() and es.record("tennis") == want


def test_store_without_the_review_index_uses_the_in_memory_scan(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    _store("soccer", 300, links=False)
    want = es.record("soccer")
    c = sqlite3.connect(tmp_path / "soccer" / "forecasts.db")
    c.execute("DROP INDEX reviews_forecast")
    c.commit()
    c.close()
    monkeypatch.setattr(es, "_record_streamed", lambda *a: pytest.fail("no index: no per-forecast seek"))
    assert es.record("soccer") == want
    assert es.record("tennis") == {"bands": [], "forecasts": 0}           # no store yet


def test_streamed_record_writes_nothing_to_the_store(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    _store("tennis", 500)
    db = tmp_path / "tennis" / "forecasts.db"
    before = (db.read_bytes(), sorted(p.name for p in db.parent.iterdir()))
    es.record("tennis")
    assert (db.read_bytes(), sorted(p.name for p in db.parent.iterdir())) == before


def _python_peak(sport):
    tracemalloc.start()
    try:
        es.record(sport)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_streamed_memory_does_not_grow_with_the_store(monkeypatch, tmp_path):
    """Python heap peak of one record(): the in-memory scan grows with every reviewed row, the streamed one holds a batch
    and one prop group (SQLite's own pages stay inside its bounded cache - measured with RSS in the release notes)."""
    for n, sub in ((2000, "small"), (20000, "large")):
        (tmp_path / sub).mkdir()
        monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path / sub))
        _store("soccer", n, seed=n, links=False)
    peaks = {}
    for sub in ("small", "large"):
        monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path / sub))
        monkeypatch.setenv("SOCCER_TENNIS_RECORD_STREAM", "1")
        peaks["stream", sub] = _python_peak("soccer")
        monkeypatch.setenv("SOCCER_TENNIS_RECORD_STREAM", "0")
        peaks["inmem", sub] = _python_peak("soccer")
    assert peaks["stream", "large"] < peaks["stream", "small"] * 1.5 + 256 * 1024, peaks
    assert peaks["inmem", "large"] > 3 * peaks["stream", "large"], peaks


def test_linked_identities_with_equal_made_at_keep_the_first_seen_identity(monkeypatch, tmp_path):
    """Two stored identities joined by an identity_link, same made_at, both countable: max() keeps the identity seen first
    in the scan (dict insertion order) - in both paths, whatever order the temp index returns rows in."""
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    made = "2026-12-05T10:00:00Z"
    rows = [("z1", .70, ("zz-ev", "zz-pl"), 1), ("a1", .58, ("aa-ev", "aa-pl"), 5)]   # z first in the scan, last by key
    for order in (rows, rows[::-1]):
        sub = tmp_path / ("fwd" if order is rows else "rev")
        sub.mkdir()
        monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(sub))
        with forecasts.connect("tennis") as c:
            for fid, p, (ev, pl), actual in order:
                f = {"id": fid, "platform": "underdog", "offer_id": fid, "stat": "aces", "scope": "full_game", "line": 2.5,
                     "side": "over", "p_side": p, "grade": "A", "made_at": made, "identity": {"event_id": ev, "player_id": pl}}
                c.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?)", (fid, fid, "c", ev, made, json.dumps(f)))
                c.execute("INSERT INTO reviews VALUES (?,?,?,?)", (f"r-{fid}", fid, made,
                                                                    json.dumps({"outcome": "over" if actual > 2.5 else "under"})))
            c.execute("CREATE TABLE record_corrections(id TEXT PRIMARY KEY, kind TEXT, made_at TEXT, payload TEXT)")
            c.execute("INSERT INTO record_corrections VALUES ('l1','identity_link','x',?)", (json.dumps(
                {"alias": {"event_id": "aa-ev", "player_id": "aa-pl"}, "canonical": {"event_id": "zz-ev", "player_id": "zz-pl"}}),))
            c.commit()
        a, b = _both(monkeypatch, "tennis")
        assert a == b
        doc = json.loads(a)
        by = {x["name"]: x for x in doc["bands"]}
        assert doc["forecasts"] == 1 and doc["corrections"]["linked_props"] == 1
        first = order[0][0]
        if first == "z1":       # .70 (65%+), actual 1 under 2.5: a loss
            assert (by["65%+"]["losses"], by["55-60%"]["wins"]) == (1, 0)
        else:                   # .58 (55-60%), actual 5: a win
            assert (by["55-60%"]["wins"], by["65%+"]["losses"]) == (1, 0)
