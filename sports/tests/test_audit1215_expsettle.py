"""audit-1215 #59 / #60: soccer / tennis model settlement - an event whose store cannot be read moves to the back of
the rotation instead of blocking it (no review written: never a void on missing data); a corrected doubles final
appends a correction review. No network; test fixtures only."""
import json
from contextlib import closing

from sports import expansion_doubles as doubles, expansion_forecasts as model
from sports.tests.test_expansion_doubles_1120 import NOW, _fixtures, _offer

AT = '2026-11-16T00:00:00Z'


def _world(tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('SCOUT_TENNIS_ENABLED', '1')
    root = tmp_path / 'tennis'
    root.mkdir()
    fx = _fixtures()
    offer = dict(_offer('Luz O / Matos R', 'Heliovaara H / Patten H'), start='2026-11-15T10:40:00Z')
    entry = doubles.facts(offer, fx, '2026-11-15T09:00:00Z')
    entry['event']['status'] = 'scheduled'
    f, reason = model.make_forecast(offer, entry, '2026-11-15T09:00:00Z')
    assert reason is None
    with closing(model.connect('tennis')) as c:
        c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', (f['id'], model.offer_key(offer), 'atp',
                  f['identity']['event_id'], offer['start'], model.encode(f)))
        c.commit()
    return root, fx, f


def _singles(fid, eid, start='2026-11-14T10:00:00Z'):
    with closing(model.connect('tennis')) as c:
        c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', (fid, 'k-' + fid, 'atp', eid, start,
                  model.encode({'id': fid, 'line': 20.5})))
        c.commit()


def _checked():
    with closing(model.connect('tennis')) as c:
        return {r[0] for r in c.execute('SELECT event_key FROM checked')}


def _reviews():
    with closing(model.connect('tennis')) as c:
        return [(r[0], json.loads(r[1])) for r in c.execute('SELECT forecast_id, payload FROM reviews ORDER BY rowid')]


def test_59_an_event_without_a_store_is_stamped_checked_and_gets_no_review(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    _singles('fc-nostore', 'atp:espn:9:1')
    out = model.settle('tennis', now=AT)
    assert 'atp|atp:espn:9:1' in _checked()                         # main: never stamped, first in every queue
    assert not [r for r in _reviews() if r[0] == 'fc-nostore'] and out['added'] == 0


def test_59_an_event_whose_store_raises_no_longer_blocks_the_next_events(tmp_path, monkeypatch):
    root, fx, f = _world(tmp_path, monkeypatch)
    doubles.absorb(root, list(fx.values()), now=doubles.parse_utc(NOW))
    _singles('fc-bad', 'atp:espn:9:2', start='2026-11-14T09:00:00Z')    # oldest: first in the queue
    real = model.isolated_database

    def broken(base, comp):
        raise ValueError('refusing a database containing another sport or tour')
    monkeypatch.setattr(model, 'isolated_database', broken)
    out = model.settle('tennis', now=AT)                             # main: raises, the doubles event never visited
    assert out['added'] == 1 and out['unread'] == 1
    assert {'atp|atp:espn:9:2', 'atp|' + f['identity']['event_id']} <= _checked()
    assert [r[0] for r in _reviews()] == [f['id']]                  # nothing written for the unread event
    monkeypatch.setattr(model, 'isolated_database', real)
