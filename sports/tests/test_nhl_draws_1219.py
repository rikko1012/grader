import json
from sports.new_sports import nhl_draws, splits


def test_draws_need_unique_plays_and_both_official_totals():
    game=dict(id=42,gameDate='2026-12-17',startTimeUTC='2026-12-18T00:00:00Z',gameState='OFF',
              homeTeam=dict(id=1,abbrev='AAA'),awayTeam=dict(id=2,abbrev='BBB'))
    plays=[dict(eventId=1,typeDescKey='faceoff',details=dict(
        winningPlayerId=4,losingPlayerId=5,eventOwnerTeamId=1))]
    feed=dict(game,plays=plays,rosterSpots=[dict(positionCode='C',teamId=i,playerId=3+i) for i in [1,2]])
    rail=dict(teamGameStats=[dict(category='faceoffWins',homeValue='1/1',awayValue='0/1')])
    class Client:
        def get(self,url):
            return json.dumps(feed if url.endswith('play-by-play') else rail)
    k='nhl:nhl:42'
    data=nhl_draws.fallback([(k,None,None)],{k:game},Client())
    assert splits.faceoffs(game,data[k])=={(1,'4'):1,(2,'5'):0}
    for change in [dict(id=41),dict(plays=plays*2),dict(plays=[]),dict(gameState='LIVE')]:
        assert not nhl_draws.reconcile(game,dict(feed,**change),rail)
    rail['teamGameStats'][0]['awayValue']='1/1'
    assert not nhl_draws.reconcile(game,feed,rail)
