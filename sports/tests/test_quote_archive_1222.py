"""storage-room-1222: finished games' book prices in verified blocks. Same rows back, the board at any past moment equal to a
store that kept every single sighting, and power loss at any step loses or doubles nothing."""
import os
import random
import sqlite3
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sports.books import base, compare, quote_archive as qa, store

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
LATER = T0 + timedelta(days=6)
ROOT = Path(__file__).resolve().parents[2]


def at(m):
    return T0 + timedelta(minutes=m)


def offer(game, player, line, side, price, status="open", start="2026-12-11T01:00:00Z", upd=None):
    return base.make_offer(provider="fanduel", book="fanduel", jurisdiction="oh", league="nba", provider_event_id=game,
                           event_name="Los Angeles @ Boston", home="Boston", away="Los Angeles", start=start,
                           player=f"Jos\u00e9 N\u00fa\u00f1ez {player}", market="points", stat_label="Points", period="game", line=line, side=side,
                           price_decimal=price, market_type="standard", status=status, provider_market_id=f"m{player}",
                           provider_selection_id=7, provider_updated_at=upd)


@pytest.fixture
def db(tmp_path):
    d = store.connect(path=tmp_path / "books.db", dsn="")
    yield d
    d.close()


def play(db, games=("g1", "g2"), reads=30, seed=3, start="2026-12-11T01:00:00Z"):
    """A scripted day of reads. -> [(time, game, complete, {offer_key: (price, status)})], every sighting there was."""
    rnd, seen = random.Random(seed), []
    price = {(g, p, s): 1.8 for g in games for p in range(4) for s in ("over", "under")}
    line = {(g, p): 10.5 + p for g in games for p in range(4)}
    for r in range(reads):
        for i, g in enumerate(games):
            t, off, complete = at(r * 7 + i), [], rnd.random() < .8
            for p in range(4):
                if rnd.random() < .12:
                    continue                             # not listed in this read
                if rnd.random() < .1:
                    line[g, p] += rnd.choice((-1, 1))
                for s in ("over", "under"):
                    if rnd.random() < .3:
                        price[g, p, s] = rnd.choice((1.7, 1.8, 1.9, 2.0, 2))
                    off.append(offer(g, p, line[g, p], s, price[g, p, s], rnd.choice(("open",) * 9 + ("suspended",)), start))
            store.record_events(db, "fanduel", "nba", [base.Event(g, "nba", "A @ H", "H", "A", start)], {g: "espn:" + g}, now=t)
            store.save_offers(db, r + 1, "fanduel", "nba", g, "espn:" + g, off, complete, now=t)
            seen.append((store.iso(t), g, complete, {o["offer_key"]: (o["price_decimal"], o["status"]) for o in off}))
    return seen


def reference(seen, moment):
    """The board at `moment` from a store that wrote down every sighting."""
    held = {}
    for t, g, complete, offers in seen:
        if t > moment:
            break
        for k, v in offers.items():
            held[k] = (g, *v, t)
        if complete:
            held = {k: v for k, v in held.items() if v[0] != g or k in offers}
    return {k: v[1:] for k, v in held.items()}


def tables(db):
    return (db.all("SELECT * FROM sports_book_quotes ORDER BY id"), db.all("SELECT * FROM sports_book_offer_state ORDER BY offer_key"))


def everything(db):
    """All quote and state rows, hot and archived, as stored."""
    quotes, states = tables(db)
    for s, q in qa._blocks(db, "1=1", ()):
        states += s
        quotes += q
    return repr(sorted(quotes, key=lambda r: r["id"])), repr(sorted(states, key=lambda r: r["offer_key"]))


def finish(db, now=LATER):
    for _ in range(50):
        out = qa.run(db, now=now, budget_s=30)
        if out.get("lap"):
            return out
    raise AssertionError(out)


def test_past_moments_equal_a_store_of_every_sighting_before_and_after_the_move(db):
    seen = play(db)
    moments = sorted({t for t, *_ in seen} | {store.iso(at(m) + timedelta(seconds=30)) for m in range(0, 230, 11)})
    hot = {}
    for m in moments:
        rows = qa.as_of(db, "nba", m)
        want = reference(seen, m)
        assert {r["offer_key"]: (r["price_decimal"], r["status"]) for r in rows} == {k: v[:2] for k, v in want.items()}, m
        for r in rows:                                   # the last sighting: exact at the end of a run, inside the run confirmed
            last = want[r["offer_key"]][2]
            assert r["seen_at"] == last if not r["confirmed"] or r["seen_at"] != m else r["seen_at"] >= last
        hot[m] = sorted(repr(sorted(r.items(), key=str)) for r in rows)
    whole, games = everything(db), {g: qa.history(db, "fanduel", g) for g in ("g1", "g2")}
    out = finish(db)
    assert out["archived"]["blocks"] >= 1 and tables(db) == ([], [])
    assert everything(db) == whole
    assert {g: qa.history(db, "fanduel", g) for g in games} == games
    for m in moments:
        assert sorted(repr(sorted(r.items(), key=str)) for r in qa.as_of(db, "nba", m)) == hot[m], m
    n = games["g1"][5]
    assert qa.quote(db, n["id"]) == n and qa.quote(db, 10**9) is None and qa.verify(db) == []


def test_only_finished_unlisted_games_move_and_the_live_board_is_unchanged(db):
    play(db, games=("old",))
    play(db, games=("late",), start="2026-12-30T01:00:00Z")                           # quiet feed, still to be played
    store.save_offers(db, 9, "fanduel", "nba", "now", "espn:now", [offer("now", 1, 5.5, "over", 1.9)], True, now=LATER)
    live = lambda: compare.current(db, "nba", now=LATER)                # noqa: E731
    before, upcoming = live(), db.all("SELECT * FROM sports_book_offer_state WHERE provider_event_id != 'old' ORDER BY offer_key")
    finish(db)
    assert live() == before and before
    assert db.all("SELECT * FROM sports_book_offer_state ORDER BY offer_key") == upcoming
    assert {r["provider_event_id"] for r in tables(db)[0]} == {"late", "now"}


def test_a_game_listed_again_after_the_move_reads_right(db):
    seen = play(db, games=("g1",), reads=6)
    finish(db)
    last = db.con.execute("SELECT MAX(id_hi) FROM sports_book_archive").fetchone()[0]
    o = offer("g1", 0, 10.5, "over", 2.4, start="2027-01-05T00:00:00Z")                # postponed three weeks
    assert store.save_offers(db, 99, "fanduel", "nba", "g1", "espn:g1", [o], True, now=LATER) == (1, 0)
    assert min(r["id"] for r in tables(db)[0]) > last                                  # ids are never given out twice
    rows = [r for r in qa.as_of(db, "nba", store.iso(LATER), started=True) if r["offer_key"] == o["offer_key"]]
    assert [r["price_decimal"] for r in rows] == [2.4]
    assert len(qa.as_of(db, "nba", seen[-1][0])) == len(reference(seen, seen[-1][0]))


@pytest.mark.parametrize("step", ["inserted", "verified", "deleted"])
def test_an_error_inside_a_block_changes_nothing(db, monkeypatch, step):
    play(db)
    before = tables(db)

    def fail(name):
        if name == step:
            raise OSError("power")
    monkeypatch.setattr(qa, "_step", fail)
    with pytest.raises(OSError):
        qa.run(db, now=LATER, budget_s=30)
    assert tables(db) == before and db.one("SELECT COUNT(*) AS n FROM sports_book_archive")["n"] == 0


@pytest.mark.parametrize("step", ["inserted", "verified", "deleted", "committed"])
def test_power_loss_in_the_middle_loses_and_doubles_nothing(tmp_path, monkeypatch, step):
    path = tmp_path / "books.db"
    d = store.connect(path=path, dsn="")
    play(d, reads=60)
    whole = everything(d)
    d.close()
    monkeypatch.setattr(qa, "PART_ROWS", 60)
    code = textwrap.dedent(f"""
        import os
        from datetime import datetime
        from sports.books import quote_archive as qa, store
        qa.PART_ROWS = 60
        n = [0]
        def step(name):
            n[0] += name == {step!r}
            if n[0] == 3:                                # the third block: two are done, this one is cut off
                os._exit(9)
        qa._step = step
        qa.run(store.connect(path={str(path)!r}, dsn=""), now=datetime.fromisoformat({LATER.isoformat()!r}), budget_s=60)
    """)
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)}).returncode == 9
    d = store.connect(path=path, dsn="")
    try:
        assert d.one("SELECT COUNT(*) AS n FROM sports_book_archive")["n"] == (3 if step == "committed" else 2)
        assert everything(d) == whole
        finish(d)
        assert everything(d) == whole and qa.verify(d) == []
    finally:
        d.close()


def test_a_damaged_block_is_never_read_as_prices(db):
    play(db)
    finish(db)
    db.con.execute("DROP TRIGGER sports_book_archive_no_update")
    db.con.execute("UPDATE sports_book_archive SET body = zeroblob(LENGTH(body)) WHERE id = 1")
    with pytest.raises(qa.ArchiveCorrupt):
        qa.history(db, "fanduel", "g1") and qa.history(db, "fanduel", "g2")
    assert qa.verify(db)


def test_blocks_are_append_only_and_the_switch_keeps_them_readable(db, monkeypatch):
    play(db)
    n = len(qa.history(db, "fanduel", "g1"))
    monkeypatch.setenv("SPORTS_BOOK_ARCHIVE_1222", "0")
    assert qa.run(db, now=LATER) == {"state": "off"} and not qa.ready(db)
    monkeypatch.delenv("SPORTS_BOOK_ARCHIVE_1222")
    finish(db)
    for sql in ("DELETE FROM sports_book_archive", "UPDATE sports_book_archive SET league = 'x'"):
        with pytest.raises(sqlite3.IntegrityError):
            db.con.execute(sql)
        db.rollback()
    monkeypatch.setenv("SPORTS_BOOK_ARCHIVE_1222", "0")
    assert len(qa.history(db, "fanduel", "g1")) == n


def test_rows_of_an_older_store_keep_their_values_and_gain_no_invented_mark(tmp_path):
    old = store.DB(path=tmp_path / "old.db")
    row = store._quote_row(offer("g", 1, 10.5, "over", 1.9), 1, store.iso(T0), "espn:1")
    qid = old.insert(store._INSERT_Q, row)
    old.commit()
    before = old.all("SELECT * FROM sports_book_quotes")
    old.close()
    db = store.connect(path=tmp_path / "old.db", dsn="")
    try:
        after = db.all("SELECT * FROM sports_book_quotes")
        assert [{k: r[k] for k in before[0]} for r in after] == before
        assert after[0]["id"] == qid and after[0]["prev_seen_at"] is None
    finally:
        db.close()


def test_values_come_back_with_their_types():
    rows = [(1, 10.0, 10, None, "é", 1.5), (4, 10.0, 10, None, "é", 2), (5, 11.5, 10, "x", "", 2.0)]
    sc, s, qc, q = qa.decode(qa.encode(["a"], [("k",)], list("abcdef"), rows))
    assert repr(q) == repr(rows) and repr(s) == repr([("k",)])


def test_the_books_job_moves_finished_games_and_never_fails_on_it(monkeypatch, tmp_path):
    from sports import worker
    from sports.books import worker as book_worker
    d = store.connect()                                                                # the job's own books.db (tmp DATA_DIR)
    play(d, games=("g1",), reads=5)
    d.close()
    budget = book_worker.TimeBudget(60)
    out = worker._archive_books(budget)
    assert out["state"] == "ok" and out["archived"]["blocks"] == 1
    d = store.connect()
    try:
        assert tables(d) == ([], []) and store.lease(d, "worker") is None
        assert qa.status(d)["archived"] == out["archived"]
        assert store.take_lease(d, "elsewhere:1", 600)
        assert worker._archive_books(budget) == {"state": "busy"}                       # another books job is running
        store.release_lease(d, "elsewhere:1")
    finally:
        d.close()
    monkeypatch.setattr(qa, "run", lambda *a, **k: 1 / 0)
    assert worker._archive_books(budget)["state"] == "failed"
    monkeypatch.setenv("SPORTS_BOOK_ARCHIVE_1222", "0")
    assert worker._archive_books(budget) == {"state": "off"}


def test_the_storage_report_does_not_charge_archived_prices_to_the_rows_left(db, tmp_path):
    from sports import storage_report
    play(db, games=("old",), reads=60)
    finish(db)
    play(db, games=("now",), reads=10, start="2026-12-30T01:00:00Z")
    db.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    whole = tmp_path.joinpath("books.db").stat().st_size / 1e6
    got = storage_report.report(tmp_path, now=at(80))
    rows = got["dbs"]["books.db"]["quotes_24h"]
    assert rows == len(tables(db)[0]) > 0 and "sports_book_archive" in got["dbs"]["books.db"]["rows"]
    assert 0 < got["written_mb_24h"] <= whole - got["dbs"]["books.db"]["free_mb"] + .1
