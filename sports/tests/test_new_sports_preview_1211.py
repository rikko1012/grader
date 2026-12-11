import copy
import json
from datetime import date
from sports.new_sports import preview,priority,research,store
from sports.new_sports.archive import save
from sports.tests.test_new_sports_1210 import rows

AT='2026-12-11T04:00:00+00:00'


def test_connected_research_is_not_published_as_a_validated_grade(tmp_path,monkeypatch):
    r=rows('nhl')[0];directory=tmp_path/'nhl';store.append(directory/'history.db',[r])
    event={'id':'nhl:nhl:future','sport':'nhl','start':'2026-12-12T00:00:00Z','observed_at':AT,'status':'scheduled',
           'teams':[{'id':r['team'],'aliases':['HOME']},{'id':r['opponent'],'aliases':['AWAY']}]}
    player={'id':r['player_id'],'sport':'nhl','name':r['name'],'team_id':r['team'],'observed_at':AT}
    offer={'sport':'nhl','player':r['name'],'team':'HOME','opponent':'AWAY','start':event['start'],
           'player_id':'nhl:prizepicks:p','event_id':'nhl:prizepicks:e','stat':'shots_on_goal','scope':'full_game','line':2.5}
    save(directory/'offers.json',{'sport':'nhl','built_at':AT,'offers':[offer]})
    monkeypatch.setattr(preview.discover,'load',lambda *a:([event],[player]))
    result=preview.build(tmp_path,'nhl',now=AT)
    assert result['research_ready']==1 and result['member_ready'] is False
    row=result['rows'][0]
    assert row['grade'] is None and row['probability'] is None and not row['eligible']
    assert row['research']['windows']['l10']['n']==1
    assert preview.build(tmp_path,'nhl',now='2026-12-11T04:31:00Z')['state']=='stale_offers'


def test_cod_history_never_mixes_game_titles():
    data=rows('cod');pid=data[0]['player_id']
    old=copy.deepcopy(data)
    for row in old:
        row['event_id']='cod:breakingpoint:older';row['context']['title_id']=14;row['stats']['kills']=999
    result=research.card(data+old,'cod',pid,'kills',30,scope='maps1_2',positions=[1,2],
                         before='2026-12-12T00:00:00Z',context_filter={'title_id':15})
    assert len(result['games'])==1 and result['games'][0]['value']<999
    assert result['games'][0]['opponent'] is not None


def test_priority_schedule_excludes_unfinished_and_wrong_team():
    e={'id':'10','competitions':[{'id':'10','date':'2026-12-01T00:00:00Z',
        'status':{'type':{'completed':True}},'competitors':[{'id':'1'},{'id':'2'}]}]}
    body={'team':{'id':'1'},'events':[e]}
    assert len(priority.targets(body,'cbb','1',date(2025,12,11)))==1
    e['competitions'][0]['status']['type']['completed']=False
    assert priority.targets(body,'cbb','1',date(2025,12,11))==[]
    e['competitions'][0]['status']['type']['completed']=True
    e['competitions'][0]['competitors']=[{'id':'3'},{'id':'4'}]
    assert priority.targets(body,'cbb','1',date(2025,12,11))==[]
