"""bc-1212 (owner 2026-12-12 "we should have all lines for all sports"), sports side. Each test fails on origin/main 279d61e4.

- Underdog soccer (sport_id FIFA) is read with the soccer quotes by default; SCOUT_SOCCER_UNDERDOG=0 = the old OFF.
- Underdog tennis / soccer rows carry Underdog's link ids (ud_ids) OUTSIDE the revision: same revision as without them, so
  saved forecasts, quote history and members' checked revisions never move.
- Each source's answer names how many lines the provider listed ('received'), report-only, beside the adapter's 'offers'."""
import hashlib
import json

from sports import expansion_board as board
from sports import expansion_offers as offers
from sports.tests.test_expansion_offers import NOW, ud_soccer, ud_tennis

OU = '00000000-0000-0000-0000-000000001234'


def _old_revision(row):
    content = {k: v for k, v in row.items() if k not in ('observed_at', 'source_updated_at', 'revision', 'ud_ids')}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def test_underdog_rows_carry_link_ids_outside_the_revision():
    t = ud_tennis()
    t['over_under_lines'][0]['over_under']['id'] = OU
    row = offers.underdog(t, NOW)[0]
    assert row['ud_ids'] == [OU, 'g1', None]
    assert row['revision'] == _old_revision(row)              # exactly the revision main wrote for this line
    s = ud_soccer()
    s['over_under_lines'][0]['over_under_id'] = OU
    row = offers.underdog_soccer(s, NOW)[0]
    assert row['ud_ids'] == [OU, 9, None] and row['revision'] == _old_revision(row)
    # Underdog listed no over_under id: no ids (never a made-up link), the row is otherwise the same
    assert 'ud_ids' not in offers.underdog(ud_tennis(), NOW)[0]


def test_soccer_underdog_flag_and_received_counts(monkeypatch, tmp_path):
    from sports import expansion_odds
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('SCOUT_SOCCER_PP_LEAGUES', '0')
    monkeypatch.delenv('SCOUT_SOCCER_UNDERDOG', raising=False)
    monkeypatch.delenv('SCOUT_SOCCER_PP_MLS', raising=False)
    calls = []

    def get_json(sport, url, params=None, **kw):
        calls.append(dict(params or {}))
        if (params or {}).get('sport_id') == 'FIFA':
            return ud_soccer()
        return {'data': [{'type': 'projection', 'id': 'x'}], 'included': []}
    monkeypatch.setattr('sports.expansion_sources.get_json', get_json)
    monkeypatch.setattr(expansion_odds, 'collect', lambda sport, get, directory: ([], {}))
    snap = board.collect('soccer')
    assert [p.get('league_id') or p.get('sport_id') for p in calls] == [82]         # default: still OFF (board size)
    assert snap['sources']['prizepicks']['received'] == 1 and snap['sources']['prizepicks']['offers'] == 0
    calls.clear()
    monkeypatch.setenv('SCOUT_SOCCER_UNDERDOG', '1')
    snap = board.collect('soccer')
    assert [p.get('league_id') or p.get('sport_id') for p in calls] == [82, 'FIFA']
    assert snap['sources']['underdog']['ok'] and snap['sources']['underdog']['received'] == 1
    assert snap['sources']['prizepicks']['received'] == 1 and snap['sources']['prizepicks']['offers'] == 0
    calls.clear()
    monkeypatch.setenv('SCOUT_SOCCER_UNDERDOG', '0')
    snap = board.collect('soccer')
    assert [p.get('league_id') or p.get('sport_id') for p in calls] == [82] and 'underdog' not in snap['sources']
