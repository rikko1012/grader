import copy
import json
from pathlib import Path
import sqlite3
import pytest

from sports.new_sports import history, store, research

FIX = Path(__file__).parent / 'fixtures' / 'new_sports_1210'
AT = '2026-12-11T03:20:00+00:00'


def test_mlb_pitcher_start_comes_from_explicit_game_stat():
    body = json.loads((FIX / 'mlb.json').read_text(encoding='utf-8'))
    rows = history.mlb_box(body, '849844', '2026-10-02T00:00:00Z', AT, completed=True)
    source = {str(p['person']['id']): p for t in body['teams'].values() for p in t['players'].values()}
    starters = relievers = 0
    for row in rows:
        pitching = source[row['player_id'].split(':')[-1]].get('stats', {}).get('pitching') or {}
        value = pitching.get('gamesStarted')
        if value in (0, 1):
            assert row['context']['pitcher_started'] is (value == 1)
            assert row['context']['pitcher_started_source'] == 'stats.pitching.gamesStarted'
            starters += value == 1
            relievers += value == 0
        else:
            assert 'pitcher_started' not in row['context']
    assert starters == 2 and relievers > 0


def test_revision_returned_is_exact_saved_input_and_asof_preserves_correction(tmp_path):
    body = json.loads((FIX / 'mlb.json').read_text(encoding='utf-8'))
    row = history.mlb_box(body, '849844', '2026-10-02T00:00:00Z', AT, completed=True)[0]
    db = tmp_path / 'history.db'
    store.append(db, [row])
    first = store.history(db, 'mlb', row['player_id'])[0]
    assert len(first['_revision']) == 64
    changed = copy.deepcopy(row)
    changed['observed_at'] = changed['known_at'] = '2026-12-11T04:20:00+00:00'
    stat = next(iter(changed['stats']))
    changed['stats'][stat] += 1
    store.append(db, [changed])
    latest = store.history(db, 'mlb', row['player_id'])[0]
    prior = store.history(db, 'mlb', row['player_id'], as_of=AT)[0]
    assert prior == first
    assert latest['_revision'] != first['_revision']
    assert latest['stats'][stat] == first['stats'][stat] + 1


def test_goalie_starter_requires_exact_game_player_and_explicit_start(tmp_path):
    body = json.loads((FIX / 'nhl.json').read_text(encoding='utf-8'))
    rows = history.nhl_box(body, AT)
    goalie = next(r for r in rows if r['context']['role'] == 'goalie')
    pid = int(goalie['player_id'].split(':')[-1])
    summary = {'data': [{'gameId': body['id'], 'playerId': pid, 'gamesStarted': 0}], 'total': 1}
    later = '2026-12-11T04:20:00+00:00'
    result = history.nhl_goalie_starts(rows, summary, later)
    found = next(r for r in result if r['player_id'] == goalie['player_id'])
    assert found['context']['goalie_started'] is False
    assert found['known_at'] == later and found['stats'] == goalie['stats']
    assert 'goalie_started' not in goalie['context']
    wrong = copy.deepcopy(summary); wrong['data'][0]['gameId'] += 1
    assert history.nhl_goalie_starts(rows, wrong, later) == rows
    assert history.nhl_goalie_starts(rows, {'data': [], 'total': 0}, later) == rows
    with pytest.raises(ValueError):
        history.nhl_goalie_starts(rows, {'data': [], 'total': 1}, later)
    conflict = {'data': summary['data'] + [{**summary['data'][0], 'gamesStarted': 1}], 'total': 2}
    with pytest.raises(ValueError):history.nhl_goalie_starts(rows, conflict, later)
    db = tmp_path / 'history.db'
    assert store.append(db, result) == len(result)
    again = history.nhl_goalie_starts(rows, summary, '2026-12-11T05:20:00+00:00')
    assert store.append(db, again) == 0  # timestamps cannot grow unchanged history


@pytest.mark.parametrize('sport,expected', [('wnba',4), ('cbb',11)])
def test_explicit_dnp_is_saved_without_becoming_a_zero_result(tmp_path,sport,expected):
    body=json.loads((FIX/(sport+'.json')).read_text(encoding='utf-8'))
    rows=history.espn_box(body,sport,AT)
    dnp=[r for r in rows if r['context'].get('participation')=='did_not_play']
    assert len(dnp)==expected and all(r['stats']=={} for r in dnp)
    db=tmp_path/'history.db'
    store.append(db,rows)
    row=store.history(db,sport,dnp[0]['player_id'])[0]
    card=research.card([row],sport,row['player_id'],'points',0.5,before='2026-12-12T00:00:00Z')
    assert card['games']==[] and card['windows']['l10']['n']==0
    bad=copy.deepcopy(row);bad['context']['did_not_play']=False
    with pytest.raises(ValueError):store.validate(bad)
    bad=copy.deepcopy(row);bad['stats']={'pts':0}
    with pytest.raises(ValueError):store.validate(bad)


def test_missing_or_zero_minutes_never_proves_dnp():
    body=json.loads((FIX/'wnba.json').read_text(encoding='utf-8'))
    for team in body['boxscore']['players']:
        for group in team['statistics']:
            for athlete in group['athletes']:
                if athlete.get('didNotPlay') is True:
                    athlete.pop('didNotPlay')
    assert not any(r['context'].get('participation')=='did_not_play' for r in history.espn_box(body,'wnba',AT))


def test_dnp_survives_history_transport_and_replay(tmp_path):
    from sports.new_sports import handoff
    body=json.loads((FIX/'wnba.json').read_text(encoding='utf-8'))
    dnp=next(r for r in history.espn_box(body,'wnba',AT) if r['context'].get('participation')=='did_not_play')
    source=tmp_path/'source.db';store.append(source,[dnp])
    with sqlite3.connect(source) as con:
        records=con.execute('SELECT * FROM observations').fetchall()
    packet=handoff.pack('wnba',records)
    spool,target=tmp_path/'spool',tmp_path/'destination'
    handoff.flush(packet,spool)
    assert handoff.drain(spool,target)=={'applied':1,'added':1,'errors':0}
    assert handoff.status(packet['id'],spool)['state']=='applied'
    got=store.history(target/'wnba/history.db','wnba',dnp['player_id'])[0]
    assert got['stats']=={} and got['context']['participation']=='did_not_play'
    assert got['_revision']==records[0][0]
    handoff.flush(packet,spool)
    assert handoff.drain(spool,target)['added']==0


def test_missing_valorant_map_cannot_renumber_remaining_maps():
    from bs4 import BeautifulSoup
    raw=(FIX/'valorant.html').read_text(encoding='utf-8')
    # Source navigation IDs/positions from the complete VLR 798094 page.
    soup=BeautifulSoup(raw,'html.parser')
    soup.select_one('.vm-stats-game[data-game-id="300468"]').decompose()
    rows=history.vlr_match(str(soup),'798094',AT)
    assert {r['scope'] for r in rows}=={'map1','map3'}
    assert not history.selected_series(rows,rows[0]['player_id'],[1,2],'kills')
    for nav in soup.select('.vm-stats-gamesnav-item'):
        nav.decompose()
    with pytest.raises(ValueError,match='navigation missing'):
        history.vlr_match(str(soup),'798094',AT)


def test_explicit_bo1_without_navigation_has_one_map_only():
    from bs4 import BeautifulSoup
    raw=(FIX/'valorant_bo1_747648.html').read_text(encoding='utf-8')
    rows=history.vlr_match(raw,'747648',AT)
    assert len(rows)==10
    assert {r['scope'] for r in rows}=={'map1'}
    assert {r['context']['map_id'] for r in rows}=={'281881'}
    assert {r['context']['map_name'] for r in rows}=={'Split'}
    soup=BeautifulSoup(raw,'html.parser')
    for node in soup.select('.match-header-vs-note'):
        if node.get_text(strip=True)=='Bo1':node.string='Bo3'
    with pytest.raises(ValueError,match='navigation missing'):
        history.vlr_match(str(soup),'747648',AT)
    soup=BeautifulSoup(raw,'html.parser')
    game=soup.select_one('.vm-stats-game');extra=copy.deepcopy(game)
    extra['data-game-id']='unproven-second-map';soup.append(extra)
    with pytest.raises(ValueError,match='navigation missing'):
        history.vlr_match(str(soup),'747648',AT)
