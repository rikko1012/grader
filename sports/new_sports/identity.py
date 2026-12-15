"""Exact identity proof for new sports. No fuzzy name-only join or cross-sport fallback."""
import unicodedata
from datetime import datetime,timezone


def key(value):
    # Case/spacing/punctuation normalisation only. Collisions remain ambiguous.
    return ''.join(c for c in unicodedata.normalize('NFKD',str(value or '')).casefold()
                   if c.isalnum() and not unicodedata.combining(c))


def instant(value):
    d=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if d.tzinfo is None:raise ValueError('identity timestamp requires timezone')
    return d.astimezone(timezone.utc)


# VAL verified handles (sources and map checks in VAL_NEUTRAL_1214.md).
# Require the provider ID, VLR ID, names, club and event roster. Never infer
# identity by trimming a suffix or by assigning the last unpaired player.
_VAL_UD_ROSTER = {
    'valorant:underdog:780c7b98-f085-4d84-9943-ff7201d4ac3c':
        ('23777', 'leones', 'valorant:vlr:31476', 'mephisto', 'mephisto05'),
    'valorant:underdog:6426c679-e398-4a46-8589-1dc2e34f806c':
        ('23777', 'leones', 'valorant:vlr:17690', 'jow', 'jowzera'),
    'valorant:underdog:990fdd3e-85f0-4382-be37-349e29bf7da0':
        ('23777', 'leones', 'valorant:vlr:48802', 'dragon', 'dragon2'),
    'valorant:underdog:5515b260-cea7-4a2e-b73e-4e42fedcc95d':
        ('367', '9zglobant', 'valorant:vlr:41135', 'dantedeu5', 'dante'),
}


def _val_name(offer, event, team, player):
    ud = _VAL_UD_ROSTER.get(offer.get("player_id"))
    if (ud and event.get("source")=="vlr" and player.get("event_id")==event.get("id")
            and str(event["id"]).startswith("valorant:vlr:")
            and key(offer.get("opponent_name")) and key(offer.get("team_name"))==ud[1]
            and (str(team["id"]),key((team.get("aliases") or [""])[0]),
                 player["id"],key(player.get("name")),key(offer.get("player"))) == ud):
        return ud[-1]
    return ""


# Alternate feed spellings verified against the same ESPN ID and canonical label.
_CBB_TEAMS = {
    '84': ('IU', 'IND'), '2086': ('BTLR', 'BUT'), '245': ('TA&M', 'TAMU', 'TXAM'),
    '152': ('NCSU', 'NCST'),
    '333': ('ALA', 'BAMA'), '77': ('NU', 'NW'), '142': ('MIZ', 'MIZZ'),
}
_CBB_PLAYERS = {
    '5175011': 'Josiah Lake II', '4873151': 'Paul McNeil Jr.',
    '5177691': 'David Terrell Jr.', '5176464': 'Jason Fontenet II',
    '5060708': 'John Mobley Jr.', '5107148': 'Roddie Anderson III',
    '5144086': 'Nigel James Jr.', '5142715': 'Jason Crowe Jr.',
    '5314225': 'Leroy Blyden Jr.', '5254174': 'KJ Martin Jr.', '5177707': 'Corey Hadnot II',
}


# Verified ESPN player IDs on the 2026-12-13 roster and book slate.
# Alias recognition still requires one roster on the correct team, event,
# time and source. Never strip arbitrary suffixes or use a shared last name.
_CFB_PLAYERS = {
    '4685345': 'JC French IV',
    '5296086': 'Chris Gacayan II', '4710860': 'Oran Singleton Jr.',
    '5084704': 'Patrick Clacks III', '5295436': 'Dwayne Early Jr.',
    '5150003': 'Terrance Shelton Jr.', '5155048': 'L.J. Phillips Jr.',
    '5164331': 'Girard Pringle Jr.', '5161011': 'Jermaine Bishop Jr.',
    '5079613': 'Emmett Mosley V', '5141729': 'Michael Terry III',
    '5130407': 'Roger Saleapaga II', '4867887': 'Terrance Carter Jr.',
    '5220641': 'Boogie Woods III', '5091725': 'Lee Beebe Jr.',
    '4565355': 'Dexter Williams II', '5157287': 'David Wells Jr.',
}
# UConn game notes (26FBGM11_ODU.pdf, roster p.2) and the official
# /sports/football/roster/jediyah-willoughby/15675. The duplicated
# surname is a specific PrizePicks feed spelling, never a global rule.
_CFB_UCONN = {
    'cfb:espn:5300740': ('Ky Wilson', ('Flash Wilson',)),
    'cfb:espn:5125750': ('JD Willoughby', ('Jediyah Willoughby', 'Jediyah Willoughby Willoughby')),
}


def team_keys(event, team):
    aliases = team.get('aliases') or []
    keys = {key(v) for v in aliases} - {''}
    if (event.get('sport') == 'nhl' and event.get('source') == 'nhl'
            and str(team.get('id')) == '14' and 'TBL' in aliases):
        # Apply to already captured official calendars as well as new ones.
        keys.update(('tb', 'tampabaylightning'))
    if event.get('sport') == 'cbb' and event.get('source') == 'espn':
        names = _CBB_TEAMS.get(str(team.get('id')))
        if names and names[0] in aliases:
            keys.update(key(v) for v in names[1:])
    return keys


def offer_team_keys(offer):
    """Calendar candidate tags only. The full ordered pair still needs proof below."""
    own = {key(offer.get('team')), key(offer.get('team_name'))} - {''}
    if (offer.get('sport') == 'nhl' and offer.get('platform') == 'underdog'
            and key(offer.get('team')) == 'nj' and 'newjerseydevils' in own):
        own.add('njd')
    return own


def _ud_devils(offer, event, sets, index, owners):
    """Underdog and NHL schedule both store away, home. Never alias NJ globally."""
    if (event.get('source') != 'nhl' or not str(event['id']).startswith('nhl:nhl:')
            or any(not str(offer.get(k) or '').startswith('nhl:underdog:') or
                   not str(offer[k]).split(':', 2)[-1] for k in ('player_id', 'event_id'))):
        return False
    pair = offer.get('teams') or []
    if (len(pair) != 2 or pair[index] != offer.get('team') or pair[1-index] != offer.get('opponent')
            or offer.get('match') != f'{pair[0]} @ {pair[1]}' or pair.count('NJ') != 1):
        return False
    for i, team in enumerate(event['teams']):
        tag = pair[i]
        aliases = team.get('aliases') or []
        tid = str(team.get('id'))
        label = key(offer.get('team_name' if i == index else 'opponent_name'))
        if not aliases or not label or owners.get(key(tag), set()) - {tid}:
            return False
        if tag == 'NJ':
            if tid != '1' or aliases[0] != 'NJD' or 'devils' not in sets[i] or label != 'newjerseydevils':
                return False
        else:
            # A schedule may carry just the nickname. Only use an independently
            # verified full name for the same ID, abbreviation and nickname.
            if tag != aliases[0] or (label not in sets[i] and not (
                    tid == '3' and tag == 'NYR' and 'rangers' in sets[i] and label == 'newyorkrangers')):
                return False
        if owners.get(label, set()) - {tid} or owners.get(key(aliases[0]), set()) - {tid}:
            return False
    return True


def player_keys(player, *, espn):
    names = {key(player.get('name')), *map(key, player.get('aliases') or [])} - {''}
    pid = str(player.get('id'))
    sport = player.get('sport')
    if espn and sport in ('cbb', 'cfb') and pid.startswith(sport + ':espn:'):
        if sport == 'cfb' and str(player.get('team_id')) == '41' and pid in _CFB_UCONN:
            original, variants = _CFB_UCONN[pid]
            if key(player.get('name')) == key(original):
                names.update(map(key, variants))
        official = (_CBB_PLAYERS if sport == 'cbb' else _CFB_PLAYERS).get(pid.split(':', 2)[2])
        if official and key(official) == key(player.get('name')):
            names.add(key(official.rsplit(' ', 1)[0]))
    return names


_INDEX = object()


class _Catalog:
    """Index immutable inputs once per worker pass. Retain collisions and source order."""

    def __init__(self, events, players):
        self.events, self.players = events, players
        self.owners, self.by_tag, self.by_team, self.keys = {}, {}, {}, {}
        for pos, event in enumerate(events):
            teams = event.get("teams") or []
            for team in teams:
                for v in team.get("aliases") or []:
                    self.owners.setdefault(key(v),set()).add(str(team.get("id")))
            if len(teams) == 2:
                pair = [team_keys(event, t) for t in teams]
                self.keys[id(event)] = pair
                for tag in pair[0] | pair[1]:
                    self.by_tag.setdefault(tag, []).append(pos)
        for player in players:
            self.by_team.setdefault((player.get("sport"),player.get("team_id")), []).append(player)

    def candidates(self, tags):
        indices = {i for tag in tags for i in self.by_tag.get(tag, ())}
        return (self.events[i] for i in sorted(indices))


def resolve(offer,events,players,*,now,max_age_s=21600,start_tolerance_s=900,memo=None):
    """Optional memo belongs to one immutable snapshot in the shadow worker."""
    if memo is None:
        return _resolve(offer, events, players, now, max_age_s, start_tolerance_s)
    catalog = memo.get(_INDEX)
    if catalog is None or catalog.events is not events or catalog.players is not players:
        memo.clear()
        catalog = memo[_INDEX] = _Catalog(events, players)
    person = tuple(offer.get(k) for k in (
        "sport", "platform", "player_id", "event_id", "player", "team",
        "team_name", "opponent", "opponent_name", "start")) + (
            (str(offer.get('role')), str(offer.get('match'))) if offer.get('sport') == 'nhl' else ())
    token = (person, tuple(offer.get("teams", [])), now, max_age_s, start_tolerance_s,
             id(events), id(players))
    if token not in memo:
        if len(memo) >= 1024:
            memo.clear()
            memo[_INDEX] = catalog
        memo[token] = _resolve(offer, events, players, now, max_age_s, start_tolerance_s, catalog)
    return memo[token]


def _resolve(offer, events, players, now, max_age_s, start_tolerance_s, catalog=None):
    """Prove one player on one current team in one upcoming two-team event.

    Every event contains two team objects {id, aliases}. Player records contain
    {id,name,aliases,team_id,sport,observed_at}. Source namespace IDs are retained.
    No match is better than silently joining the wrong player or map history.
    """
    sport=offer['sport'];at=instant(now);start=instant(offer['start'])
    if start<=at:
        return {'resolved':False,'reason':'event_started'}
    own=offer_team_keys(offer)
    opponent=key(offer.get('opponent'))
    pair={key(v) for v in offer.get('teams',[]) if key(v)}
    # ns-refusals-1212: the provider's own full label of the opponent (UD full_team_names_title, PP market + nickname). It
    # proves the opponent side by an exact alias when the provider abbreviation differs from the source's (IND vs IU).
    # College only (ESPN abbreviations differ from the books'; pro leagues keep the abbreviation proof), and never when the
    # book's opponent abbreviation is an exact alias of some OTHER team on the loaded slate (a contradiction refuses).
    # For Valorant, require BOTH full names from the same Underdog game and VLR
    # event, with no conflict between a book tag and another team on the slate.
    vlr_names = (sport=='valorant' and offer.get('platform')=='underdog'
                 and bool(key(offer.get('team_name'))) and bool(key(offer.get('opponent_name')))
                 and key(offer.get('team_name')) != key(offer.get('opponent_name')))
    opponent_name=key(offer.get('opponent_name')) if sport in ('cbb','cfb') or vlr_names else ''
    # PrizePicks lists the Devils as NJ. Do not extend this to an
    # arbitrary abbreviation, a one-sided label or a different league.
    nj = (sport=='nhl' and offer.get('platform')=='prizepicks' and opponent=='nj'
          and len(offer.get('teams') or [])==2 and pair=={key(offer.get('team')),opponent}
          and key(offer.get('opponent_name')) in ('','newjerseydevils','devils')
          and all(str(offer.get(k) or '').startswith('nhl:prizepicks:') for k in ('event_id','player_id')))
    ud_nj = sport == 'nhl' and offer.get('platform') == 'underdog' and (
        'nj' in pair or key(offer.get('team')) == 'nj' or opponent == 'nj')
    abbr_owner=catalog.owners if catalog else {}
    if (opponent_name or nj or ud_nj) and not catalog:
        for e in events:
            for t in e.get('teams') or []:
                for v in t.get('aliases',[]):
                    abbr_owner.setdefault(key(v),set()).add(str(t.get('id')))
    if (nj or ud_nj) and abbr_owner.get('nj',set())-{'1'}:
        return {'resolved':False,'reason':'ambiguous_identity'}
    matched=[]
    for e in (catalog.candidates(own) if catalog else events):
        if e.get('sport')!=sport or not str(e.get('id','')).startswith(sport+':'):continue
        age=(at-instant(e['observed_at'])).total_seconds()
        if not 0<=age<=max_age_s or e.get('status')!='scheduled':continue
        if instant(e['start'])<=at:continue
        delay=(start-instant(e['start'])).total_seconds()
        delayed=abs(delay)>start_tolerance_s
        if delayed and not (sport=='cod' and offer.get('platform')=='prizepicks'
                            and e.get('source')=='breakingpoint' and start_tolerance_s==900
                            and (900<delay<=1800 or (-3600<=delay< -900 and e.get('context',{}).get('draft'))) and e.get('context',{}).get('title_id')):
            continue
        teams=e.get('teams') or []
        if len(teams)!=2 or teams[0].get('id')==teams[1].get('id'):continue
        sets=catalog.keys[id(e)] if catalog else [team_keys(e, t) for t in teams]
        for index,team in enumerate(teams):
            if not own & sets[index]:continue
            other=1-index
            if delayed:
                if (key(offer.get('team')) not in sets[index] or opponent not in sets[other]
                        or key(offer.get('team')) in sets[other] or opponent in sets[index]):continue
                rosters=[{p['id'] for p in players if p.get('event_id')==e['id']
                            and p.get('team_id')==t['id'] and p.get('sport')=='cod'
                            and 0<=(at-instant(p['observed_at'])).total_seconds()<=max_age_s} for t in teams]
                if any(len(roster)!=4 for roster in rosters) or rosters[0]&rosters[1]:continue
            if ud_nj:
                if not _ud_devils(offer, e, sets, index, abbr_owner):
                    continue
            elif pair:
                # The book may use GC while the stat feed uses GCU. The player's
                # own full team label has already matched this side exactly.
                if len(pair)!=2:continue
                named=bool(opponent_name) and e.get('source')=='espn' and opponent_name in sets[other] and not any(
                    abbr_owner.get(v,set())-{str(teams[other].get('id'))} for v in pair-own-sets[index])
                if nj and e.get('source')=='nhl' and e['id'].startswith('nhl:nhl:'):
                    rival = teams[other]
                    named = (str(rival.get('id'))=='1' and (rival.get('aliases') or [''])[0]=='NJD'
                             and 'devils' in sets[other]
                             and key(offer.get('team'))==key((team.get('aliases') or [''])[0]))
                if vlr_names and e.get('source')=='vlr':
                    tags = [(key(offer.get('team')),index),(opponent,other)]
                    full = [(key(offer.get('team_name')),index),(opponent_name,other)]
                    if any(abbr_owner.get(v,set())-{str(teams[i]['id'])} for v,i in tags):
                        continue
                    named=(pair=={v for v,_ in tags}
                           and all(v==key((teams[i].get('aliases') or [''])[0]) and
                                   abbr_owner.get(v)=={str(teams[i]['id'])} for v,i in full))
                    if not named and any(v not in sets[i] for v,i in tags):
                        continue
                if not named and (
                        not all(v==key(offer.get('team')) or any(v in s for s in sets) for v in pair) or not pair&sets[other]):continue
            elif not opponent or opponent not in sets[other]:continue
            for p in (catalog.by_team.get((sport,team["id"]), ()) if catalog else players):
                if p.get('sport')!=sport or p.get('team_id')!=team['id']:continue
                if ud_nj and not str(p.get('id') or '').startswith('nhl:nhl:'):continue
                if (delayed or p.get('event_id')) and p.get('event_id')!=e['id']:continue
                if not str(p.get('id','')).startswith(sport+':'):continue
                if not 0<=(at-instant(p['observed_at'])).total_seconds()<=max_age_s:continue
                if p.get('roster_basis') and (offer.get('platform')!='prizepicks' or
                        p['roster_basis'][1:]!=[offer.get('event_id'),offer.get('start')]):continue
                names=player_keys(p, espn=e.get('source') == 'espn')
                # The Lightning's own profile uses "Jeff Viel", while its NHL
                # roster lists Jeffrey Viel. Bind only this pair of IDs on
                # Tampa's verified roster. Keep the normal ambiguity check.
                if (sport == "nhl" and e.get("source") == "nhl" and str(team["id"]) == "14"
                        and p["id"] == "nhl:nhl:8479705" and key(p.get("name")) == "jeffreyviel"
                        and offer.get("platform") == "underdog"
                        and offer.get("player_id") == "nhl:underdog:d1023827-0aa8-4727-9b39-ab65a78c0169"):
                    names.add("jeffviel")
                if vlr_names and pair and named:
                    verified = _val_name(offer, e, team, p)
                    if verified:
                        names.add(verified)
                if key(offer.get('player')) not in names:continue
                matched.append((e,p,team,teams[other]))
    distinct={(e['id'],p['id']):(e,p,t,o) for e,p,t,o in matched}
    # Two Vancouver team-mates have identical names. This one Underdog player
    # key is a centre. Never use the defenceman if the centre is absent/stale,
    # or silently pick the first matching name. Do not resolve other collisions.
    if (sport == 'nhl' and offer.get('platform') == 'underdog'
            and offer.get('player_id') == 'nhl:underdog:d27de586-24cd-4090-981f-9127338e3b5b'):
        if (offer.get('team') != 'VAN' or offer.get('role') != 'C'
                or key(offer.get('player')) != 'eliaspettersson'
                or any(e.get('source') != 'nhl' or str(t['id']) != '23' or 'VAN' not in t['aliases']
                       or key(p.get('name')) != 'eliaspettersson'
                       or (p['id'], p.get('role')) not in (('nhl:nhl:8480012', 'C'), ('nhl:nhl:8483678', 'D'))
                       for e,p,t,_ in matched)):
            return {'resolved':False,'reason':'ambiguous_identity'}
        distinct = {pair: row for pair, row in distinct.items() if pair[1] == 'nhl:nhl:8480012'}
    if len(distinct)!=1:
        return {'resolved':False,'reason':'ambiguous_identity' if distinct else 'unverified_player_event_team'}
    e,p,t,o=next(iter(distinct.values()))
    # Research only. This is the scoreboard snapshot at capture, never a current prop quote.
    market = (e.get('context') or {}).get('match_market')
    evidence = {}
    if p.get('roster_basis'):
        evidence['roster_basis']=p['roster_basis']
    if sport=='cod' and start_tolerance_s==900 and abs((start-instant(e['start'])).total_seconds())>900:
        if start<instant(e['start']):
            evidence['draft']=e['context']['draft']
        evidence['delayed_slot'] = [offer['team'], offer['opponent'], e['id'], offer['start'], e['start']]
    if sport in ('cbb', 'cfb', 'wnba') and e.get('source') == 'espn' and market:
        if set(market['fair']) == {str(t['id']), str(o['id'])} and 0 <= (at-instant(e['observed_at'])).total_seconds() <= 900:
            evidence['pregame_market'] = dict(market, observed_at=e['observed_at'])
    return {'resolved':True,'sport':sport,'event_id':e['id'],'player_id':p['id'],
            'team_id':t['id'],'opponent_id':o['id'],'source_start':e['start'],
            'role':p.get('role'),'source':e.get('source'),'checked_at':now,
            'proof':{**evidence,'event_observed_at':e['observed_at'],'player_observed_at':p['observed_at'],
                     'provider_event_id':offer['event_id'],'provider_player_id':offer['player_id']}}
