import sqlite3
from contextlib import closing
import pytest
from sports import store, forecast_detail
from sports.model import datasets


@pytest.mark.parametrize('database',[store,datasets])
def test_canonical_read_only_store_escapes_hash_percent_and_space(tmp_path,database):
    path=tmp_path/'stats #100% done'/'canonical.db'
    with closing(database.connect(path)) as c:
        c.execute('CREATE TABLE test_marker(value TEXT)')
        c.execute("INSERT INTO test_marker VALUES ('correct database')")
        c.commit()
    with closing(database.connect(path,read_only=True)) as c:
        assert c.execute('SELECT value FROM test_marker').fetchone()[0]=='correct database'
        with pytest.raises(sqlite3.OperationalError):
            c.execute("INSERT INTO test_marker VALUES ('must remain read-only')")


def test_saved_forecasts_open_from_encoded_path(tmp_path,monkeypatch):
    root=tmp_path/'saved #100%';path=root/'model'/'forecasts.db';path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as c:
        c.execute('CREATE TABLE marker(value INT)');c.execute('INSERT INTO marker VALUES(23)');c.commit()
    monkeypatch.setattr(forecast_detail.config,'DATA_DIR',root)
    with closing(forecast_detail._db()) as c:
        assert c.execute('SELECT value FROM marker').fetchone()[0]==23
