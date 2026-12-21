"""Soccer-only completed player statistics. No NBA/NFL stat mappings or models.

Source field names verified against ESPN eng.1 summary on 2026-11-17.
Only records explicitly reported in that match are emitted. A roster listing
is not evidence of playing; appearances must be reported as one. Extra-time
matches are never regulation-time history: they are kept as scope 'full_game'.
"""
from .contracts import Player, SourceId, StatObservation, ContextSnapshot, utc
from .expansion import COMPETITIONS, Feed, _number

STATS = {'totalShots':'shots', 'shotsOnTarget':'shots_on_target', 'totalGoals':'goals',
         'goalAssists':'assists', 'saves':'saves', 'foulsCommitted':'fouls',
         'foulsSuffered':'fouls_suffered', 'yellowCards':'yellow_cards', 'redCards':'red_cards'}
APPEARANCE_STAT = 'appearance'      # did-not-play marker rows only (value 0, participation did_not_play); see parse_summary


def dnp_void_on():
    """audit_1128 expsettle (DNP): kill switch SOCCER_DNP_VOID, default on ('0' = origin/main exactly: parse_summary writes
    no APPEARANCE_STAT marker rows and expansion_forecasts.settle writes no did-not-play void). Platform-rule check
    2026-11-28: PrizePicks voids a player who 'does not participate in a single second', and certain sports like soccer
    require players to start - an unused substitute is void on both readings. Void reviews written while it was on stay
    the latest review of their forecast after a rollback, until a stored row says the player played (settle supersedes)."""
    import os
    return os.environ.get('SOCCER_DNP_VOID', '1') != '0'


# soccer-subvoid-1220: a substitute who CAME ON (starter False, subbedIn True, appearances 1) of a match-day squad with its
# real lineup (exactly 11 explicit starters). His real stats are stored exactly as before (history / projections unchanged);
# this extra marker row, under its own stat key (value 0, participation did_not_play: inactive for settlement), is what
# soccer_subvoid.sub_void (production settler expansion_review_worker) reads to void his legs on the platforms whose rule requires a START. Platform rules
# (read 2026-12-20): PrizePicks https://www.prizepicks.com/help-center/dnps-reboots-and-ties "certain sports like soccer
# require players to start the game in order to be considered active"; Underdog
# https://help.underdogsports.com/en/articles/11006231-pick-em-scoring-soccer-fifa "If a player does not start a game, their
# projection will void" (also articles 8923389 and 10982402: "even if they enter the game later (e.g., as a ... substitute)").
SUB_STAT = 'sub_appearance'


def subvoid_on():
    """soccer-subvoid-1220 kill switch SOCCER_SUBVOID_1220, default on ('0' = the previous rule exactly: parse_summary writes
    no SUB_STAT marker rows and settlement grades a used substitute at his stats). Voids written while it was on are
    superseded by a new review (never deleted) on the next settle visit after a rollback."""
    import os
    return os.environ.get('SOCCER_SUBVOID_1220', '1') != '0'


def parse_context(body, match, observed_at):
    """Keep source-listed lineups separately from projected playing time.

    A generic team roster is never a confirmed starting lineup. Require a
    match-specific roster with exactly eleven explicit starters on that team.
    Post-match collection stays post-match known_at, not usable in old forecasts.
    """
    out=Feed();header=body.get('header') or {};observed_at=utc(observed_at)
    comp=match['competition'];parts=match['event_id'].split(':')
    if (not observed_at or comp not in COMPETITIONS or COMPETITIONS[comp][0]!='soccer'
            or (header.get('league') or {}).get('slug')!=comp or str(header.get('id'))!=parts[-2]):return out
    teams={p['id'] for p in match['participants']}
    for roster in body.get('rosters') or []:
        tid='soccer:team:espn:'+str((roster.get('team') or {}).get('id'))
        if tid not in teams:continue
        players=roster.get('roster') or []
        starters=[str((p.get('athlete') or {}).get('id')) for p in players if p.get('starter') is True]
        if len(starters)!=11 or len(set(starters))!=11 or 'None' in starters:continue
        for p in players:
            pid='soccer:player:espn:'+str((p.get('athlete') or {}).get('id'))
            if not any(x['id']==pid and x['team_id']==tid for x in match.get('players',[])):continue
            if isinstance(p.get('starter'),bool):
                out.records.append(ContextSnapshot('soccer','starter',pid,match['event_id'],'source_listed',
                    'yes' if p['starter'] else 'no',source='espn',observed_at=observed_at,known_at=observed_at))
            role=(p.get('position') or {}).get('displayName')
            if role:
                out.records.append(ContextSnapshot('soccer','role',pid,match['event_id'],'source_listed','yes',
                    detail=role,source='espn',observed_at=observed_at,known_at=observed_at))
    return out


def parse_summary(body, competition, source_event_id, observed_at):
    if COMPETITIONS.get(competition, (None,))[0] != 'soccer':
        raise ValueError('soccer competition required')
    observed_at = utc(observed_at)
    if not observed_at:
        raise ValueError('observation time required')
    out=Feed()
    header=body.get('header') or {}
    actual_competition = (header.get('league') or {}).get('slug')
    if actual_competition and actual_competition != competition:
        out.rejected.append('summary competition does not match request')
        return out
    if str(header.get('id')) != str(source_event_id):
        out.rejected.append('summary event does not match request')
        return out
    competitions=header.get('competitions') or []
    if len(competitions)!=1:
        out.rejected.append('ambiguous match')
        return out
    match=competitions[0]
    status=(match.get('status') or {})
    typ=status.get('type') or {}
    regulation_final = (typ.get('name')=='STATUS_FULL_TIME' and status.get('period',2)==2) or (
        typ.get('name')=='STATUS_FINAL' and status.get('period')==2)
    # sg-scope (2026-11-20): a match that went to extra time / penalties is kept, not lost - as scope 'full_game'
    # (ESPN's box totals: regulation + extra time; shootout kicks are not in them - checked on mex.1 762465, players'
    # totalGoals summed to the 2-1 score of a 9-8 shootout). Never stored as regulation; regulation readers skip it.
    period = status.get('period')
    extra_final = typ.get('completed') is True and not regulation_final and (
        typ.get('name') in ('STATUS_FINAL_AET', 'STATUS_FINAL_PEN') or
        (typ.get('name') in ('STATUS_FULL_TIME', 'STATUS_FINAL') and isinstance(period, int) and
         not isinstance(period, bool) and period > 2))
    if not ((typ.get('completed') is True and regulation_final) or extra_final):
        out.rejected.append('not a verified completed regulation match')
        return out
    scope, overtime = ('regulation', 'no') if not extra_final else (
        'full_game', 'yes' if typ.get('name') == 'STATUS_FINAL_AET' or (isinstance(period, int) and period > 2)
        else 'unknown')
    teams={str(c.get('id')) for c in match.get('competitors') or [] if c.get('type')=='team' or
           (c.get('team') or {}).get('id') == c.get('id') and c.get('id') is not None}
    if len(teams)!=2 or 'None' in teams:
        out.rejected.append('match teams missing')
        return out
    eid=f"soccer:espn:{competition}:{source_event_id}:{match.get('id')}"
    seen=set()
    dnp=dnp_void_on()
    for roster in body.get('rosters') or []:
        if str((roster.get('team') or {}).get('id')) not in teams:
            out.rejected.append('roster team is not in match')
            continue
        rows=roster.get('roster') or []
        # audit_1128 expsettle (DNP): a match-day squad with its real lineup (exactly 11 explicit starters) lists its unused
        # substitutes as appearances 0, starter False, subbedIn False (verified on ESPN eng.1 401879234: 11 starters /
        # 5 used subs / 4 unused per team). Only that explicit record is a did-not-play fact; a player missing from the
        # squad is never one. Stored under its own stat key (APPEARANCE_STAT), never on a real stat, so no history or
        # projection reader sees it; settlement uses it to void the pick the apps void (kill switch: dnp_void_on).
        # A substitute who came on (subbedIn True, appearances 1) keeps every real stat row below and, with the same
        # confirmed lineup, also gets a SUB_STAT marker (soccer-subvoid-1220, owner decision 2026-12-20: the apps void a
        # player who did not START; kill switch subvoid_on).
        lineup=sum(1 for r in rows if r.get('starter') is True)==11
        subvoid=subvoid_on()
        for row in rows:
            athlete=row.get('athlete') or {}
            pid=athlete.get('id')
            if not pid or pid in seen:
                continue
            values={s.get('name'):_number(s.get('value')) for s in row.get('stats') or []}
            if (lineup and dnp and values.get('appearances')==0 and row.get('starter') is False and row.get('subbedIn') is False
                    and 'appearances' in values):
                seen.add(pid)
                out.records.append(StatObservation(eid,'soccer',f'soccer:player:espn:{pid}','player',scope,overtime,
                    APPEARANCE_STAT,'count',0.0,'did_not_play','espn',str(source_event_id),True,observed_at,observed_at))
                continue
            if values.get('appearances')!=1:
                continue
            seen.add(pid)
            player=Player(f'soccer:player:espn:{pid}','soccer',athlete.get('displayName') or '',
                position=(row.get('position') or {}).get('displayName'),
                source_ids=(SourceId('espn',str(pid)),),observed_at=observed_at,known_at=observed_at)
            if player.validate():
                continue
            out.records.append(player)
            for source_stat, stat in STATS.items():
                value=values.get(source_stat)
                if stat == 'fouls_suffered' and value is not None:
                    # The same observation feeds both history and result reviews. A duplicate
                    # conflicting or fractional count is never an explicit match result.
                    if not value.is_integer() or any(_number(s.get('value')) != value
                            for s in row.get('stats') or [] if s.get('name') == source_stat):
                        continue
                if value is not None:
                    out.records.append(StatObservation(eid,'soccer',player.player_id,'player',scope,overtime,stat,
                        'count',value,'played','espn',str(source_event_id),True,observed_at,observed_at))
            if lineup and subvoid and row.get('starter') is False and row.get('subbedIn') is True:
                out.records.append(StatObservation(eid,'soccer',player.player_id,'player',scope,overtime,SUB_STAT,
                    'count',0.0,'did_not_play','espn',str(source_event_id),True,observed_at,observed_at))
    return out
