import json
import pytest
from requests import HTTPError, Response
from sports.new_sports import collect,store


def run(root,status,flags=(False,True)):
    class Source:
        def get(self,url):
            if 'goalie/summary' in url:
                response=Response()
                response.status_code=status
                raise HTTPError(response=response)
            assert url.endswith('/boxscore')
            return json.dumps(dict(id=2026020551,gameState='OFF',startTimeUTC='2026-12-18T00:00:00Z',
                homeTeam=dict(id=10),awayTeam=dict(id=20),playerByGameStats=dict(homeTeam=dict(
                    goalies=[dict(playerId=i+2,starter=v,name=dict(default='Keeper'),position='G',
                                  toi='30:00',saves=10) for i,v in enumerate(flags)],
                    forwards=[dict(playerId=1,name=dict(default='Skater'),position='C',toi='20:00',sog=4)]))))
    return collect.collect('nhl','2026-12-17',root,client=Source(),
        target_list=[('https://api-web.nhle.com/v1/gamecenter/2026020551/boxscore',dict(id=2026020551))])


def test_summary_400_keeps_skaters_and_explicit_starts(tmp_path):
    res=run(tmp_path,400)
    assert res['new_rows']==3 and res['goalie_fallback']=='boxscore_400'
    def read(i):
        return store.history(tmp_path/'nhl'/'history.db','nhl','nhl:nhl:'+str(i))[0]
    assert read(1)['stats']['shots_on_goal']==4
    assert read(2)['context']['goalie_started'] is False
    assert read(3)['context']['goalie_started'] is True
    assert read(3)['context']['goalie_started_source']=='NHL boxscore.starter'
    assert run(tmp_path,400)['new_rows']==0


@pytest.mark.parametrize('flags',[(True,True),(False,None),(False,'true'),(False,False)])
def test_ambiguous_does_not_infer_start(tmp_path,flags):
    assert run(tmp_path,400,flags)['new_rows']==3
    assert 'goalie_started' not in store.history(tmp_path/'nhl'/'history.db','nhl','nhl:nhl:3')[0]['context']


@pytest.mark.parametrize('code',[403,429])
def test_provider_denial_still_stops(tmp_path,code):
    with pytest.raises(HTTPError):
        run(tmp_path,code)
