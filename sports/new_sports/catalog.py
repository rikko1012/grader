"""Verified competitor coverage and sport-specific research contracts (2026-12-10).

These are candidate inputs, not assertions that every field exists or improves a model.
Only measured feature families may enter a promoted gradecore model.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Sport:
    label: str
    sources: tuple[str, ...]
    exposure: str
    factors: tuple[str, ...]
    card: tuple[str, ...]
    partitions: tuple[str, ...]


COMMON = ('pregame availability', 'exact event/player/market/period identity',
          'source and observation timestamps', 'offered sides and actual payout',
          'same-line two-sided book prices', 'role changes', 'opponent strength',
          'recency and season effects', 'missingness and sample support')
BASKETBALL = ('projected minutes', 'starter/bench rotations', 'usage and touches',
              'shot attempts and shot zones', 'potential assists', 'rebound chances',
              'teammate absences', 'opponent scheme and pace', 'possession forecast',
              'foul trouble', 'rest/travel', 'blowout and overtime mixture')
FOOTBALL = ('starter/depth chart', 'snaps/routes', 'target/carry share', 'team plays',
            'pass rate over expectation', 'air yards/aDOT', 'red-zone role',
            'offensive line availability', 'opponent coverage/pressure/run front',
            'weather/roof', 'game script', 'QB changes', 'recent injuries')


def spec(label, sources, exposure, factors, card, partitions):
    return Sport(label, tuple(sources), exposure, COMMON + tuple(factors), tuple(card), tuple(partitions))


CATALOG = {
 'nba': spec('NBA', ('ESPN', 'NBA Stats', 'sportsdataverse/hoopR'), 'minutes × possessions per minute', BASKETBALL,
             ('minutes trend','usage','shot/rebound/assist opportunities','lineup absences','opponent scheme'), ('season','team','role')),
 'wnba': spec('WNBA', ('ESPN', 'WNBA Stats', 'sportsdataverse/wehoop'), 'WNBA minutes × possessions per minute', BASKETBALL,
              ('minutes and starter status','usage','rotation changes','rest','opponent pace'), ('season','team','role')),
 'cbb': spec('College basketball', ('ESPN', 'sportsdataverse/hoopR-mbb-data'), 'college minutes × possessions per minute',
             BASKETBALL + ('conference strength','transfer/roster turnover','neutral venue'),
             ('rotation','conference-adjusted matchup','minutes','fouls','neutral venue'), ('season','conference','team','role')),
 'nfl': spec('NFL', ('ESPN', 'nflverse/nflverse-data'), 'plays × snap/route/target/carry share', FOOTBALL,
             ('depth chart','snap/route trends','targets/carries','injuries','weather','coverage matchup'), ('season','team','QB','role')),
 'cfb': spec('College football', ('ESPN', 'sportsdataverse/cfbfastR'), 'college plays × role share',
             FOOTBALL + ('conference strength','transfer/roster turnover','option offense','QB rotation'),
             ('depth chart','QB rotation','tempo','opponent strength','targets/carries','weather'), ('season','conference','team','QB')),
 'mlb': spec('MLB', ('MLB StatsAPI', 'Baseball Savant', 'jldbc/pybaseball'), 'plate appearances or batters faced',
             ('confirmed batting order','platoon handedness','pitch mix and velocity','contact/whiff/chase rates',
              'xwOBA/barrel/hard-hit rates','park/weather/roof','bullpen availability','pitch-count/leash',
              'opponent lineup strikeout rates','umpire context','opener/bulk role','pinch-hit risk'),
             ('batting slot','handedness matchup','pitch mix','Statcast contact','park/weather','pitch count'),
             ('season','hitter/pitcher','handedness','starter/bulk/reliever')),
 'nhl': spec('NHL', ('NHL Web API', 'NHL Stats REST', 'MoneyPuck'), 'even-strength and power-play time on ice',
             ('line assignment','PP unit','shot attempts per 60','shots-on-goal share','individual xG',
              'opponent shot suppression','expected goalie','goalie workload/save quality','rest/travel',
              'score effects','empty-net exposure','special-teams opportunity','zone starts'),
             ('TOI trend','line/PP unit','shots and attempts','opponent goalie','saves workload','rest'),
             ('season','skater/goalie','even-strength/power-play','line')),
 'soccer': spec('Soccer', ('ESPN','FotMob','Sofascore','Understat','Club Elo','soccerdata','StatsBomb open data'),
             'starting probability × minutes × possession/opportunity rate',
             ('confirmed XI','substitution pattern','tactical position','set-piece/penalty role','xG/xA',
              'shot volume and location','pass/touch volume','opponent press/block','possession forecast',
              'goalkeeper quality','referee','weather','schedule congestion','competition strength'),
             ('minutes/starts','position','lineup','set pieces','shot/pass map','opponent style'),
             ('competition','club/international','season','position','regulation/extra-time')),
 'tennis': spec('Tennis', ('ESPN','Sofascore','tennis-data.co.uk','Tennis Abstract'),
             'serve/return point model → sets, games and service opportunities',
             ('surface/court speed','serve and return points won','first-serve rate','ace/DF per service point',
              'opponent return quality','best-of format','tiebreak rules','indoor/wind/temperature',
              'fatigue/travel','injury/retirement risk','surface-adjusted strength'),
             ('surface split','serve/return matchup','aces allowed','format','recent workload','retirement status'),
             ('ATP/WTA','surface','format','tour/challenger','retirement rules')),
 'cs2': spec('CS2', ('HLTV existing collector','BO3.gg'), 'expected rounds per selected map × player rate',
             ('map veto probabilities','map positions','side split','KPR/HS rate','AWP/rifle/IGL role',
              'opponent strength','roster/stand-ins','LAN/online','economy','overtime','patch/map pool'),
             ('map picker','two-map series history','KPR/HS%','role','veto','opponent rank'),
             ('patch','map','map position','role','roster','LAN/online')),
 'lol': spec('League of Legends', ('existing LoL collector','Oracle’s Elixir','Riot Data Dragon'),
             'map duration × team kills × kill participation/share',
             ('lane-opponent matchup','champion pool/draft uncertainty','patch','side','team tempo',
              'objective control','gold/CS at 10/15','kill share','assist participation','roster','series length'),
             ('lane matchup','champions','kill share','early gold/CS','team pace','map totals'),
             ('patch','league','role','draft-known/predraft','series format')),
 'dota': spec('Dota 2', ('DLTV existing collector','OpenDota'),
             'map duration × team kills × participation/share',
             ('lane versus opposing lane','position 1–5','hero pool and draft mixture','patch','side',
              'lane gold/XP/CS','teamfight participation','kill/assist share','support rotation',
              'roster','team rank','objective timing','game duration','series format'),
             ('lane matchup','hero pool','position','KPM/APM','kill share','early lane stats','duration'),
             ('patch','hero','position','roster','predraft/postdraft','map range')),
 'valorant': spec('Valorant', ('https://vlr.gg/','https://thespike.gg/','Riot public game metadata'),
             'map-specific rounds × role/agent kill rate',
             ('agent/role','map veto and map position','attack/defense rates','entry duel rate',
              'first kills/deaths','ACS/ADR/KAST','economy/weapon mix','opponent strength',
              'roster','patch','LAN/online','overtime/series format'),
             ('map picker','agents/roles','KPR','attack/defense','first duels','round forecast','series history'),
             ('patch','map','agent','role','roster','map position')),
 'cod': spec('Call of Duty', ('https://breakingpoint.gg/','https://callofdutyleague.com/'),
             'respawn minutes or search rounds × mode-specific kill rate',
             ('game title/patch','actual mode and map order','AR/SMG/flex role','HP kills per 10 minutes',
              'SnD kills per round','current third-mode rules','hill/objective role','pace',
              'opponent strength','veto','roster','LAN/online','series format'),
             ('game title','mode/map splits','role','KP10M/KPR','map order','objective time','series history'),
             ('game title','mode','map','role','roster','LAN/online')),
}

NEW_SPORTS = ('wnba','cbb','cfb','mlb','nhl','valorant','cod')
SOCCER_TARGETS = ('eng.1','eng.2','esp.1','ita.1','ger.1','fra.1','usa.1','usa.nwsl','mex.1','bra.1','arg.1',
                  'ksa.1','uefa.champions','uefa.europa','eng.league_cup','arg.copa','concacaf.leagues.cup',
                  'fifa.world','fifa.worldq','uefa.nations')
COMPETITOR_SOURCES = ('https://www.pickfinder.app/',
 'https://www.pickfinder.app/blog/soccer/soccer-leagues-supported-on-pickfinder',
 'https://help.outlier.bet/en/articles/6676022-find-your-next-bet-outlier-quick-start-guide')
