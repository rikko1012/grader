"""audit-1215 #44: the soccer / tennis board's 'unchanged' shortcut fails closed - when the prepared entry it was built
from is no longer held (evicted by another sport / a newer board.json between the two locked reads), the member gets
the full board instead of an 'unchanged' that would re-stamp carried rows as fresh. No network; test fixtures only."""
from datetime import datetime, timedelta, timezone

from sports import expansion_board as board, expansion_offers as offers
from sports.contracts import now_utc, utc
from sports.tests.test_expansion_offers import pp
from sports.web import Request


def _req(version=None):
    q = {'sport': 'soccer'}
    if version:
        q['version'] = version
    return Request(path='/api/sports/expansion/board', query=q, role='member', member='m')


def test_44_an_evicted_prepared_entry_never_answers_unchanged(monkeypatch, tmp_path):
    monkeypatch.setenv('SCOUT_SOCCER_ENABLED', '1')
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(board, '_PREPARED', {})
    b = pp()
    b['data'][0]['attributes']['start_time'] = utc(datetime.now(timezone.utc) + timedelta(hours=3))
    now = now_utc()
    row = offers.prizepicks(b, 'soccer', now)[0]
    board.save('soccer', [row], {'prizepicks': {'ok': True, 'checked_at': now}}, now)
    code, full = board.board(_req())
    assert code == 200 and full['offers']
    assert board.board(_req(full['version']))[1].get('unchanged') is True       # held entry, restamp-safe: shortcut
    real = board._prepared

    def evicted(*a, **k):
        data = real(*a, **k)
        board._PREPARED.clear()                                     # another request evicts it before the lookup
        return data
    monkeypatch.setattr(board, '_prepared', evicted)
    code, body = board.board(_req(full['version']))
    assert code == 200 and 'unchanged' not in body and body['offers'] == full['offers']   # main: 'unchanged'
