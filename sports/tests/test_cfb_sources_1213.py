"""College football on the same main/split read path, including mid-build changes."""
from contextlib import closing
from datetime import timedelta
import sqlite3

import pytest

from sports.new_sports import store, nhl_sources
from sports.tests.test_new_sports_shadow_1211 import game, NOW, START, iso


def make(pid, i, value, **times):
    row = game(pid, i, sport="cfb")
    row.update(stats={"rec_yds": value}, context={"completed":True,"position":"WR"}, **times)
    return row


def source(tmp_path, split):
    folder = tmp_path / "cfb"
    path = (folder / "splits" if split else folder) / "history.db"
    store.append(path, [make(str(pid), i, i+1) for pid in range(27) for i in range(5)])
    return path


PID = "cfb:espn:0"


def slate(path, at=NOW):
    with store.history_batch(reuse_cfb=True) as read:
        return [read(path, "cfb", "cfb:espn:"+str(i), 40, as_of=iso(at)) for i in range(27)]


def plain(path, at=NOW):
    return [store.history(path, "cfb", "cfb:espn:"+str(i), 40, as_of=iso(at)) for i in range(27)]


@pytest.mark.parametrize("split", [False, True])
def test_reuse_rechecks_both_import_and_observation_times(tmp_path, monkeypatch, split):
    path = source(tmp_path, split)
    later = iso(NOW + timedelta(hours=4))
    store.append(path,[make("0",0,60,observed_at=later,known_at=later),
                       make("1",1,70,observed_at=iso(NOW),known_at=iso(NOW))])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        db.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE observed=?",
                   (later,iso(NOW)))
    first, final = plain(path), plain(path, START)
    assert first[0][0]["stats"]["rec_yds"]==1
    assert first[1][1]["stats"]["rec_yds"]==2
    assert final[0][0]["stats"]["rec_yds"]==60
    assert final[1][1]["stats"]["rec_yds"]==70
    assert slate(path)==first
    assert path.with_name(".cfb-card-sources-v1.bin").stat().st_size < nhl_sources.FILE_LIMIT
    assert not path.with_name(".nhl-card-sources-v1.bin").exists()
    def miss(*args,**kwargs):
        pytest.fail("warm cards should not read the player source again")
    monkeypatch.setattr(store,"history",miss)
    assert slate(path, START)==final
    assert slate(path)==first


def test_two_different_files_and_a_new_correction(tmp_path):
    path, other = source(tmp_path, False), source(tmp_path, True)
    store.append(other,[make("0",0,33,observed_at=iso(NOW),known_at=iso(NOW))])
    assert slate(path)[0][0]["stats"]["rec_yds"]==1
    assert slate(other)[0][0]["stats"]["rec_yds"]==33
    with store.history_batch(reuse_cfb=True) as read:
        def get(p):
            return read(p,"cfb",PID,40,as_of=iso(NOW))[0]["stats"]["rec_yds"]
        assert get(path)==1 and get(other)==33
        store.append(path,[make("0",0,99,observed_at=iso(NOW),known_at=iso(NOW))])
        assert get(path)==1
    assert slate(path)==plain(path)
    assert slate(path)[0][0]["stats"]["rec_yds"]==99
    assert slate(other)[0][0]["stats"]["rec_yds"]==33


def test_isolated_and_disable_per_sport(tmp_path,monkeypatch):
    path = source(tmp_path,False)
    assert nhl_sources.start(path) is None
    with pytest.raises(ValueError):
        with store.history_batch(reuse_cfb=True,reuse_nhl=True):
            pass
    with store.history_batch(reuse_cfb=True) as read:
        with pytest.raises(ValueError):
            read(path,"cfb","nhl:espn:0",40,as_of=iso(NOW))
    monkeypatch.setenv("SPORTS_CFB_WINDOW_REUSE","0")
    assert slate(path)==plain(path)
    assert not path.with_name(".cfb-card-sources-v1.bin").exists()
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE","0")
    monkeypatch.setenv("SPORTS_CFB_WINDOW_REUSE","1")
    assert slate(path)==plain(path)
    assert path.with_name(".cfb-card-sources-v1.bin").exists()
