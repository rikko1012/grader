"""Re-confirm an unchanged BreakingPoint roster only on a real near-lock fetch."""
from contextlib import closing
import sqlite3
import pytest

from sports.new_sports import facts, identity
from sports.tests.test_cod_book_clock_1213 import apply, slate
from sports.tests.test_cod_pregame_1213 import fixture, PRE

EARLY = "2026-12-12T19:00:00Z"


def save(path, at, substitute=False):
    _, (events, players) = fixture()
    for r in events + players:
        r["observed_at"] = at
    if substitute:
        players[2]["name"]="Sub"
    return facts.cod_fixture(path,events[0],players,at)


def stored(directory):
    with closing(sqlite3.connect(directory/"pregame.db")) as db:
        return list(db.execute("SELECT kind,digest,known_at FROM facts ORDER BY id"))


def test_unchanged_roster_proof_survives_lock_and_cannot_be_manufactured(tmp_path):
    rows=slate(tmp_path/"offers")
    assert save(tmp_path, EARLY)
    assert not save(tmp_path, "2026-12-13T18:29:59Z")
    assert not apply(tmp_path,rows)
    first=stored(tmp_path)
    assert len(first)==2
    assert save(tmp_path,PRE)
    assert not save(tmp_path,"2026-12-13T18:59:59Z")
    assert not save(tmp_path,"2026-12-13T19:00:00Z")
    all_rows=stored(tmp_path)
    assert len(all_rows)==4 and all_rows[:2]==first
    for before, after in zip(first,all_rows[2:]):
        assert before[:2]==after[:2]
        old=facts.as_of(tmp_path,"cod",before[0],"cod:breakingpoint:100","2026-12-13T18:49:59Z")
        assert old["known_at"]==identity.instant(EARLY).isoformat()
        assert after[2]==identity.instant(PRE).isoformat()
    assert apply(tmp_path,rows)==8
    assert save(tmp_path,"2026-12-13T18:58:00Z",substitute=True)
    assert len(stored(tmp_path))==5
    assert not apply(tmp_path,slate(tmp_path/"offers"))


@pytest.mark.parametrize("when,changed", [("18:29:59",False),("18:30:00",True),("18:59:59",True),
                                         ("19:00:00",False),("19:00:01",False)])
def test_actual_fetch_time_boundary(tmp_path,when,changed):
    assert save(tmp_path,EARLY)
    assert save(tmp_path,"2026-12-13T"+when+"Z")==changed


def test_both_parts_or_neither_when_database_is_full(tmp_path,monkeypatch):
    assert save(tmp_path,EARLY)
    old=stored(tmp_path)
    monkeypatch.setattr(facts,"MAX_BYTES",0)
    with pytest.raises(RuntimeError,match="capacity"):
        save(tmp_path,PRE)
    assert stored(tmp_path)==old
    assert not save(tmp_path,"2026-12-13T18:01:00Z")
    with pytest.raises(ValueError,match="backdated"):
        save(tmp_path,"2026-12-11T18:01:00Z")
    assert stored(tmp_path)==old


def test_reject_mixed_snapshots_and_rollback_after_first_write(tmp_path):
    _, (events, players) = fixture()
    players[-1]["observed_at"]=EARLY
    with pytest.raises(ValueError,match="mismatch"):
        facts.cod_fixture(tmp_path,events[0],players,PRE)
    assert save(tmp_path,EARLY)
    old=stored(tmp_path)
    with closing(sqlite3.connect(tmp_path/"pregame.db")) as db, db:
        db.execute("CREATE TRIGGER reject_roster BEFORE INSERT ON facts WHEN NEW.kind='roster' "
                   "BEGIN SELECT RAISE(ABORT, 'simulate interrupted write'); END")
    with pytest.raises(sqlite3.IntegrityError,match="interrupted"):
        save(tmp_path,PRE)
    assert stored(tmp_path)==old
