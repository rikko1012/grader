import copy
import json
from pathlib import Path

import pytest
from sports.new_sports import catalog,history,store

FIX=Path(__file__).parent/'fixtures'/'new_sports_1210'
AT='2026-12-11T03:20:00+00:00'


def body(sport):
    return json.loads((FIX/(sport+'.json')).read_text(encoding='utf-8'))


def rows(sport):
    if sport=='valorant':return history.vlr_match((FIX/'valorant.html').read_text(encoding='utf-8'),'798094',AT)
    if sport=='cod':return history.cod_match('<script id="__NEXT_DATA__">'+json.dumps({'props':{'pageProps':body('cod')}})+'</script>',AT)
    if sport=='mlb':return history.mlb_box(body('mlb'),'849844','2026-10-02T00:00:00Z',AT,completed=True)
    if sport=='nhl':return history.nhl_box(body('nhl'),AT)
    return history.espn_box(body(sport),sport,AT)


@pytest.mark.parametrize('sport',catalog.NEW_SPORTS)
def test_real_completed_fixtures_have_identified_stats(sport):
    records=rows(sport)
    assert records
    assert all(r['known_at']==r['observed_at']==AT for r in records)
    assert all((r['stats'] or r['context'].get('participation')=='did_not_play') and r['event_id'].startswith(sport+':') and r['player_id'].startswith(sport+':') for r in records)
    assert len({(r['event_id'],r['player_id'],r['scope']) for r in records})==len(records)
    for r in records:store.validate(r)


def test_vlr_totals_not_attack_defense_or_all_maps_twice():
    r=rows('valorant')
    assert len(r)==30
    p=next(x for x in r if x['player_id']=='valorant:vlr:55845' and x['scope']=='map1')
    assert p['stats']['kills']==14  # includes attack 12 + defense 2, not 14+12+2
    assert p['stats']['rounds']==18
    assert p['context']['agents']==['neon']
    assert p['context']['patch']=='13.11'
    s=history.selected_series(r,p['player_id'],[1,2],'kills')
    assert len(s)==1
    assert s[0]['value']==sum(x['stats']['kills'] for x in r if x['player_id']==p['player_id'] and x['scope'] in ('map1','map2'))
    assert not history.selected_series(r,p['player_id'],[1,4],'kills')
    assert not history.selected_series(r+[p],p['player_id'],[1,2],'kills')


def test_mlb_fractional_innings_are_outs_not_decimal():
    d=body('mlb');p=next(iter(d['teams']['home']['players'].values()))
    p['stats']={'pitching':{'inningsPitched':'5.2','strikeOuts':7}}
    r=history.mlb_box(d,'1','2026-10-01T00:00:00Z',AT,completed=True)
    p=next(x for x in r if x['player_id']==f'mlb:mlb:{p["person"]["id"]}')
    assert p['stats']['pitcher_outs']==17
    assert 'hits' not in p['stats']
    assert not history.mlb_box(d,'1','2026-10-01T00:00:00Z',AT,completed=False)


def test_nhl_bench_goalie_is_not_a_zero_save_result():
    d=body('nhl');g=copy.deepcopy(d['playerByGameStats']['homeTeam']['goalies'][0]);g.update(playerId=999999,toi='00:00',saves=0)
    d['playerByGameStats']['homeTeam']['goalies'].append(g)
    r=history.nhl_box(d,AT)
    assert all(x['player_id']!='nhl:nhl:999999' for x in r)
    assert history.minutes('21:30')==21.5
    assert history.minutes('21:99') is None
    d['gameState']='LIVE';assert history.nhl_box(d,AT)==[]


def test_cfb_does_not_invent_stats_from_absent_groups():
    r=rows('cfb');qb=next(x for x in r if x['name']=='Arch Manning')
    assert qb['stats']['pass_yds']==194
    assert 'rec' not in qb['stats']  # absent receiving row is not evidence of zero in research


def test_cod_uses_mode_specific_exposure_and_actual_positions():
    r=rows('cod');assert len(r)==24
    assert {x['context']['mode'] for x in r}=={'Hardpoint','Search & Destroy','Hijack'}
    hp=next(x for x in r if x['scope']=='map1' and x['name']=='Diamondcon')
    assert hp['stats']['kills']==23
    assert hp['stats']['minutes']==pytest.approx(9.55)
    assert hp['stats']['kills_per_10_minutes']==pytest.approx(23/9.55*10)
    snd=next(x for x in r if x['scope']=='map2')
    assert snd['stats']['rounds']==11
    assert 'kills_per_10_minutes' not in snd['stats']
    assert all(x['start']=='2026-12-06T23:30:00+00:00' for x in r)  # player timestamp differs; series is authoritative


def test_store_dedup_and_append_corrections(tmp_path):
    path=tmp_path/'history.db';r=rows('valorant')[0]
    assert store.append(path,[r])==1
    again=copy.deepcopy(r);again['known_at']=again['observed_at']='2026-12-11T04:20:00+00:00'
    assert store.append(path,[again])==0
    again['stats']['kills']+=1
    assert store.append(path,[again])==1
    got=store.history(path,'valorant',r['player_id'])
    assert len(got)==1 and got[0]['stats']['kills']==15
    with store.open_store(path) as con:assert con.execute('SELECT COUNT(*) FROM observations').fetchone()[0]==2
    reverted=copy.deepcopy(r);reverted['known_at']=reverted['observed_at']='2026-12-11T05:20:00+00:00'
    assert store.append(path,[reverted])==1
    assert store.history(path,'valorant',r['player_id'])[0]['stats']['kills']==14
    with store.open_store(path) as con:assert con.execute('SELECT COUNT(*) FROM observations').fetchone()[0]==3


@pytest.mark.parametrize('field,value',[('known_at','2026-01-01T00:00:00Z'),('player_id','cs2:vlr:1'),('start','2026-01-01')])
def test_store_rejects_cross_sport_and_backdated_records(tmp_path,field,value):
    r=rows('valorant')[0];r[field]=value
    with pytest.raises(ValueError):store.append(tmp_path/'history.db',[r])


def test_all_competitor_sports_have_specific_model_and_card_contracts():
    assert len(catalog.CATALOG)==14
    for sport,spec in catalog.CATALOG.items():
        assert spec.sources and len(spec.factors)>len(catalog.COMMON) and len(spec.card)>=5
        assert spec.partitions and spec.exposure


def test_valorant_map_identity_excludes_duration_and_pick_labels():
    from bs4 import BeautifulSoup
    html=(FIX/'valorant.html').read_text(encoding='utf-8')
    soup=BeautifulSoup(html,'html.parser')
    expected=[]
    for game in soup.select('.vm-stats-game'):
        if game.get('data-game-id') in (None,'all'):continue
        map_node=game.select_one('.map')
        map_node.clear()
        name=soup.new_tag('div',attrs={'class':'map-name'})
        name.string='Abyss' if not expected else 'Haven'
        expected.append(name.string)
        pick=soup.new_tag('span',attrs={'class':'pick'})
        pick.string='PICK';name.append(pick)
        duration=soup.new_tag('div',attrs={'class':'map-duration'})
        duration.string='42:06'
        map_node.append(name);map_node.append(duration)
    parsed=history.vlr_match(str(soup),'798094',AT)
    assert parsed
    assert {r['context']['map_name'] for r in parsed} <= set(expected)
    assert all('42:06' not in r['context']['map_name'] for r in parsed)
    assert [r['stats'] for r in parsed]==[r['stats'] for r in history.vlr_match(html,'798094',AT)]
