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
    # Reconstruct the previous payload, before the one-side audit marker was added.
    # Also pin the reference hashes generated with the exact 6798d70ad5 adapter below.
    row = dict(row)
    assert row.pop('single_checked', None) is True
    content = {k: v for k, v in row.items() if k not in ('observed_at', 'source_updated_at', 'revision', 'ud_ids')}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def test_underdog_rows_carry_link_ids_outside_the_revision():
    t = ud_tennis()
    t['over_under_lines'][0]['over_under']['id'] = OU
    row = offers.underdog(t, NOW)[0]
    assert row['ud_ids'] == [OU, 'g1', None]
    assert row['revision'] == 'ece265403ce684f0ce069b184512e25dc5de9698fee48eebc87c65ba62138a8e'
    assert row['revision'] == _old_revision(row)              # exactly the revision main wrote for this line
    s = ud_soccer()
    s['over_under_lines'][0]['over_under_id'] = OU
    row = offers.underdog_soccer(s, NOW)[0]
    assert row['ud_ids'] == [OU, 9, None] and row['revision'] == _old_revision(row)
    # 1221: soccer's verified scoring scope must break revision identity with
    # the old regulation-only product. The optional share link never does.
    assert row['revision'] == offers.underdog_soccer(ud_soccer(), NOW)[0]['revision']
    assert row['revision'] == '815925004ad4b2a67bd91e3e0a7eb340c56fb4180d69080dfb9b3c6e29402339'
    previous = dict(row)
    assert previous.pop('pickem_stat') == 'period_1_2_shots_attempted'
    assert _old_revision(previous) == '4f7fa19697ecb052fb19ccb78e8fdb56ec7af8295896490a208fcdc59a579ab0'
    assert _old_revision(previous) != row['revision']
    # Underdog listed no over_under id: no ids (never a made-up link), the row is otherwise the same
    assert 'ud_ids' not in offers.underdog(ud_tennis(), NOW)[0]


def test_soccer_underdog_read_by_default_and_received_counts(monkeypatch, tmp_path):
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
    assert [p.get('league_id') or p.get('sport_id') for p in calls] == [82, 'FIFA']
    assert snap['sources']['underdog']['ok'] and snap['sources']['underdog']['received'] == 1
    assert snap['sources']['prizepicks']['received'] == 1 and snap['sources']['prizepicks']['offers'] == 0
    calls.clear()
    monkeypatch.setenv('SCOUT_SOCCER_UNDERDOG', '0')                       # rollback: the old OFF
    snap = board.collect('soccer')
    assert [p.get('league_id') or p.get('sport_id') for p in calls] == [82] and 'underdog' not in snap['sources']


def test_soccer_combined_board_over_three_mb_reads_back_and_carries(monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    seen = []
    monkeypatch.setattr(board, "record_quote_history", lambda directory, history, at, *, ud_portraits=None: seen.append(len(history)))
    row = dict(offers.underdog_soccer(ud_soccer(), NOW)[0], observed_at=stamp,
               start=(now + timedelta(days=1)).isoformat(), padding="x" * 100)
    n = 3_700_000 // (len(json.dumps(row, separators=(",", ":"))) + 1)
    rows = [dict(row, offer_id=str(i)) for i in range(n)]
    rows[0].update(platform="prizepicks", variant="standard")
    snap = board.save("soccer", rows, {}, stamp)
    assert 3_000_000 < (board.root("soccer") / "board.json").stat().st_size <= board.board_limit("soccer")
    assert len(snap["offers"]) == n
    code, served = board.board(SimpleNamespace(query={"sport": "soccer"}))
    assert code == 200 and len(served["offers"]) == n
    assert len(board._carry("soccer", "underdog", set(), stamp)) == n - 1
    assert board._carry("soccer", "underdog", set(), (now + timedelta(seconds=301)).isoformat()) == []
    assert board.board_limit("tennis") == 3_000_000
    bigger = rows + [dict(r, offer_id="extra" + r["offer_id"]) for r in rows]
    capped = board.save("soccer", bigger, {}, stamp)
    assert len(capped["offers"]) + capped["omitted_offers"] == len(bigger)
    assert (board.root("soccer") / "board.json").stat().st_size <= board.board_limit("soccer")
    assert seen == [n, 2*n]
