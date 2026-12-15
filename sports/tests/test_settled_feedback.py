import sqlite3
from contextlib import closing

from forecast_feedback import settled_feedback as fb


def forecast(i, **changes):
    return dict(dict(id=str(i), model_version='v1', platform='underdog', sport='soccer', stat='shots',
                     scope='full_game', identity={'player_id':'p', 'event_id':str(i)}, side='over', grade='B',
                     projection=3, line=2.5, p_side=.56, made_at=f'2026-01-{i:02}T10:00:00Z',
                     start=f'2026-01-{i:02}T12:00:00Z'), **changes)


def record(root, f, actual, date):
    return fb.batch(root, [(f, {'actual':actual})], f'2026-01-{date:02}T15:00:00Z')['learned']


def trial(root, f):
    assert fb.batch(root, [(f,None)], f['made_at'])['predicted'] == 1
    with closing(sqlite3.connect(root/'residual-v1.db')) as db:
        return db.execute('SELECT candidate, calibrated, games FROM trials WHERE k=?',(fb._key(f)[0],)).fetchone()


def test_actual_adjusts_only_future_compared_projection_and_grade(tmp_path):
    a = forecast(1)
    assert trial(tmp_path, a) == (3,.56,0)
    assert record(tmp_path,a,5,1) == 1
    assert record(tmp_path,a,5,1) == 0
    assert record(tmp_path,dict(a,id='alt'),2,1) == 0
    b = forecast(2)
    pred, p, n = trial(tmp_path,b)
    assert pred > 3 and p > .56 and n == 1
    assert trial(tmp_path,forecast(3,grade='A')) == (pred,.56,1)
    assert trial(tmp_path,forecast(4,sport='tennis')) == (3,.56,0)
    assert trial(tmp_path,forecast(5,model_version='v2')) == (3,.56,0)
    assert record(tmp_path,a,1,6) == 1
    assert trial(tmp_path,forecast(7))[0] < 3
    assert record(tmp_path,a,None,8) == 1
    assert trial(tmp_path,forecast(9)) == (3,.56,0)
    with closing(sqlite3.connect(tmp_path/'residual-v1.db')) as db:
        assert db.execute('SELECT candidate FROM trials WHERE k=?',(fb._key(b)[0],)).fetchone()[0] == pred


def test_push_cannot_train_win_rate_and_late_capture_refused(tmp_path):
    a = forecast(1,line=2)
    assert not fb.batch(tmp_path,[(a,None)],a['start'])['predicted']
    trial(tmp_path,a)
    assert record(tmp_path,a,2,1)
    pred,p,n=trial(tmp_path,forecast(2))
    assert n==1 and pred<3 and p==.56


def test_closed_when_disabled_or_storage_unavailable(tmp_path,monkeypatch):
    monkeypatch.setenv('SCOUT_SETTLED_FEEDBACK','0')
    assert not fb.batch(tmp_path,[(forecast(1),None)])
    assert not list(tmp_path.iterdir())
    monkeypatch.setenv('SCOUT_SETTLED_FEEDBACK','1')
    assert fb.batch(tmp_path/'absent',[(forecast(1),None)])['error']=='OperationalError'


def test_forward_report_scores_paired_predictions_only(tmp_path):
    a,b = forecast(1),forecast(2)
    trial(tmp_path,a)
    record(tmp_path,a,5,1)
    trial(tmp_path,b)
    record(tmp_path,b,4,2)
    row, = fb.comparison(tmp_path/'residual-v1.db')
    assert row['matches']==row['props']==row['decisions']==1
    assert row['original_mae']==1 and row['candidate_mae']<1
    assert row['candidate_brier'] < row['original_brier']
    assert row['grade']=='B' and 'soccer' in row['labels']

def test_cold_store_does_not_starve_first_feedback_row(tmp_path, monkeypatch):
    # A slow first schema/open used all 200 ms before the first trial on CI.
    # Simulate that deterministically. One row must progress, never a second
    # after the deadline. The exact original publication remains immutable.
    from types import SimpleNamespace
    tick = [10.]
    real = fb._open

    def cold(path):
        conn = real(path)
        tick[0] += .3
        return conn

    monkeypatch.setattr(fb, "time", SimpleNamespace(monotonic=lambda:tick[0]))
    monkeypatch.setattr(fb, "_open", cold)
    a, b = forecast(1), forecast(2)
    assert fb.batch(tmp_path, [(a,None)], a["made_at"], budget=0)["predicted"] == 0
    rows = [(a,None), (b,None)]
    saved = fb.batch(tmp_path, rows, a["made_at"])
    assert saved["predicted"] == 1 and saved["partial"]
    with closing(sqlite3.connect(tmp_path/"residual-v1.db")) as c:
        assert c.execute("SELECT ref FROM follow").fetchall() == [("1",)]
    assert fb.batch(tmp_path, [(a,None)], a["made_at"])["predicted"] == 0
    assert record(tmp_path, a, 5, 1) == 1
    assert trial(tmp_path, b)[2] == 1
    assert fb.batch(tmp_path, [(forecast(3),None)], forecast(3)["start"])["predicted"] == 0
