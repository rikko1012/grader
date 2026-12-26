"""Reconstruct official draw counts only after both team totals reconcile."""
from collections import Counter
import json

from requests import HTTPError


def reconcile(game, feed, rail):
    for k in ('id','gameDate','startTimeUTC'):
        if feed[k] != game[k]:
            return []
    if feed['gameState'] not in ('FINAL','OFF') or game['gameState'] not in ('FINAL','OFF'):
        return []
    teams = {}
    for name in ('homeTeam','awayTeam'):
        info = game[name]
        if feed[name]['id'] != info['id'] or info['id'] in teams:
            return []
        teams[info['id']] = info['abbrev']
    roster = {}
    for p in feed['rosterSpots']:
        pid = p['playerId']
        if not isinstance(pid, int) or pid <= 0 or pid in roster or p['teamId'] not in teams:
            return []
        if p['positionCode'] in ('C','R','L','D'):
            roster[pid] = p['teamId']
    wins, losses, team_wins = Counter(), Counter(), Counter()
    draws = set()
    for play in feed['plays']:
        if play['typeDescKey'] != 'faceoff':
            continue
        d = play['details']
        w, l = d['winningPlayerId'], d['losingPlayerId']
        if (play['eventId'] in draws or roster[w] == roster[l]
                or roster[w] != d['eventOwnerTeamId']):
            return []
        draws.add(play['eventId'])
        wins[w] += 1
        losses[l] += 1
        team_wins[roster[w]] += 1
    pair, = [s for s in rail['teamGameStats'] if s['category'] == 'faceoffWins']
    for side in ('home','away'):
        tid = game[side+'Team']['id']
        if not draws or pair[side+'Value'] != f'{team_wins[tid]}/{len(draws)}':
            return []
    return [dict(gameId=game['id'], gameDate=game['gameDate'], playerId=p,
                 gamesPlayed=1, teamAbbrev=teams[team], opponentTeamAbbrev=next(
                     code for k,code in teams.items() if k!=team),
                 totalFaceoffWins=wins[p], totalFaceoffLosses=losses[p],
                 totalFaceoffs=wins[p]+losses[p]) for p,team in roster.items()
            if wins[p]+losses[p]>0]


def fallback(batch, scores, client, *, gamecenter=None):
    out = {}
    for eid, _, _ in batch:
        if eid not in scores:
            continue
        game = scores[eid]
        if type(game.get('id')) is not int or game['id']<=0 or eid!='nhl:nhl:'+str(game['id']):
            continue
        prefix = f"https://api-web.nhle.com/v1/gamecenter/{game['id']}/"
        try:
            feed = json.loads(client.get(prefix+'play-by-play'))
            rail = json.loads(client.get(prefix+'right-rail'))
            if gamecenter is not None:
                gamecenter[eid] = feed, rail
            out[eid] = reconcile(game,feed,rail)
        except HTTPError as exc:
            if getattr(exc.response, 'status_code', None) not in (400,404,410):
                raise
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return out
