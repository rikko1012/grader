import pytest
from sports.new_sports import store, research

def observation(event, start, known, value):
    return {'sport':'cbb','player_id':'cbb:espn:1','event_id':'cbb:espn:'+event,
            'scope':'full_game','start':start,'known_at':known,'observed_at':known,
            'stats':{'pts':value},'opponent':'Other','context':{}}

def test_history_cannot_be_inserted_before_game_started(tmp_path):
    r=observation('1','2026-12-02T00:00:00Z','2026-12-01T00:00:00Z',20)
    with pytest.raises(ValueError,match='before'):
        store.append(tmp_path/'history.db',[r])

def test_backdated_revision_rolls_back_entire_batch(tmp_path):
    p=tmp_path/'history.db'
    store.append(p,[observation('1','2026-12-01T00:00:00Z','2026-12-03T00:00:00Z',20)])
    new=observation('2','2026-12-01T00:00:00Z','2026-12-04T00:00:00Z',5)
    old=observation('1','2026-12-01T00:00:00Z','2026-12-02T00:00:00Z',10)
    with pytest.raises(ValueError,match='backdated'):
        store.append(p,[new,old])
    assert [r['stats']['pts'] for r in store.history(p,'cbb','cbb:espn:1')]==[20]

def test_recent_results_sort_instants_not_timezone_strings():
    # Lexical ordering ranks the older +02 event before the newer UTC event.
    old=observation('1','2026-12-02T01:00:00+02:00','2026-12-03T00:00:00Z',10)
    new=observation('2','2026-12-02T00:30:00Z','2026-12-03T00:00:00Z',20)
    card=research.card([old,new],'cbb','cbb:espn:1','points',15,before='2026-12-04T00:00:00Z')
    assert [g['value'] for g in card['games']]==[20,10]

def test_map_totals_preserve_requested_order_and_latest_known_instant():
    from sports.new_sports.history import selected_series
    a=observation('1','2026-12-01T00:00:00Z','2026-12-02T01:00:00+02:00',10)
    b=observation('1','2026-12-01T00:00:00Z','2026-12-02T00:30:00Z',20)
    for r,pos,name in ((a,1,'Mirage'),(b,2,'Inferno')):
        r['scope']='map'+str(pos);r['context']={'map_position':pos,'map_name':name}
    result=selected_series([b,a],a['player_id'],[1,2],'pts')[0]
    assert result['maps']==['Mirage','Inferno']
    assert result['known_at']==b['known_at']

@pytest.mark.parametrize('field,value',[('opponent','Different'),('start','2026-12-02T00:00:00Z')])
def test_map_totals_refuse_inconsistent_series_identity(field,value):
    from sports.new_sports.history import selected_series
    a=observation('1','2026-12-01T00:00:00Z','2026-12-03T00:00:00Z',10)
    b=observation('1','2026-12-01T00:00:00Z','2026-12-03T00:00:00Z',20)
    for r,pos in ((a,1),(b,2)):
        r['scope']='map'+str(pos);r['context']={'map_position':pos}
    b[field]=value
    assert selected_series([a,b],a['player_id'],[1,2],'pts')==[]
