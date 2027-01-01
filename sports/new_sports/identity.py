"""Exact identity proof for new sports. No fuzzy name-only join or cross-sport fallback."""
import os
import unicodedata
from price_contracts.nhl_clubs import _NHL_CLUBS, _NHL_SHORT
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
    # Dec 20. ESPN roster API and same-game PrizePicks rows carry the suffix
    # on these IDs. Underdog omits it (sweep-1220 NS-3).
    '5210917': 'Bruce Branch III', '5060709': 'Robert Wright III',
    '5243130': 'Isaac Williams IV', '5037875': 'Tyrone Riley IV',
}


# Verified ESPN player IDs on the 2026-12-13 roster and book slate.
# Alias recognition still requires one roster on the correct team, event,
# time and source. Never strip arbitrary suffixes or use a shared last name.
_CFB_PLAYERS = {
    # Dec 17. ESPN game logs and same-game PrizePicks records have the
    # suffix on the same player IDs. Underdog omits it for these two.
    '5079653': 'Demond Williams Jr.', '5088888': 'Torrance Burgess Jr.',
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

# ESPN rosters checked 2026-12-26. Pittsburgh's own roster lists Cataurus
# "Blue" Hicks. Minnesota lists TJ Thomas, with the suffix on his Elon
# roster. Each spelling needs its own provider ID, role and current club.
# https://pittsburghpanthers.com/sports/football/roster/cataurus--blue--hicks/15003
# https://gophersports.com/sports/football/roster/tj-thomas/24009
# https://elonphoenix.com/sports/football/roster/tj-thomas-jr-/10851
_CFB_ROSTER_NAMES = {
    'cfb:prizepicks:260541': ('PITT', '221', 'WR', 'Blue Hicks', 'cfb:espn:5102556', 'Cataurus Hicks'),
    'cfb:underdog:3c612ba5-e59a-484a-a19d-fb50f4113d35':
        ('PITT', '221', 'WR', 'Blue Hicks', 'cfb:espn:5102556', 'Cataurus Hicks'),
    'cfb:prizepicks:342464': ('MINN', '135', 'RB', 'TJ Thomas Jr.', 'cfb:espn:5224792', 'TJ Thomas'),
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
            club = _NHL_CLUBS.get(aliases[0])
            official = (club and tid == club[0] and key(club[2]) in sets[i] and label == key(club[3]))
            # Only the three existing verified short forms are accepted.
            # Never turn a matching nickname alone into a book team code.
            if tag != aliases[0] and not (official and tag == _NHL_SHORT.get(aliases[0]) and key(tag) in sets[i]):
                return False
            if label not in sets[i] and not official:
                return False
        if owners.get(label, set()) - {tid} or owners.get(key(aliases[0]), set()) - {tid}:
            return False
    return True


# Exact book ID -> (book team, role, name, official ID, role, roster name).
# NHL landing + season skater summary (20262027) pair both spellings on
# the same league ID. ESPN's Duke roster gives Ngongba's suffix. PP's
# CAMP opponent has no full label. The same UD matchup names Campbell.
# Compare only these spellings, never drop suffixes or guess a nickname.
_BOOK_SPELLINGS = {
    'nhl:prizepicks:348301': ('TB', 'F', 'Jeff Viel', 'nhl:nhl:8479705', 'L', 'Jeffrey Viel'),
    'nhl:prizepicks:268019': ('SEA', 'F', 'Freddy Gaudreau', 'nhl:nhl:8477919', 'C', 'Frederick Gaudreau'),
    'nhl:underdog:5ed314a1-da46-48ba-af0c-f2e7b3b65cb6':
        ('SEA', 'C', 'Freddy Gaudreau', 'nhl:nhl:8477919', 'C', 'Frederick Gaudreau'),
    'nhl:underdog:636eaa1b-e2d3-4614-937d-bdcbd8d65eb3':
        ('CGY', 'D', 'Jacob Middleton', 'nhl:nhl:8478136', 'D', 'Jake Middleton'),
    'nhl:underdog:121de35d-d4f0-4ca1-a801-8bed7807c99d':
        ('BOS', 'D', 'William Borgen', 'nhl:nhl:8478840', 'D', 'Will Borgen'),
    'cbb:prizepicks:274124': ('DUKE', 'C', 'Patrick Ngongba II', 'cbb:espn:4873209', 'C', 'Patrick Ngongba II'),
    'cbb:prizepicks:360447':
        ('DUKE', 'F-C', 'Joaquim Boumtje Boumtje', 'cbb:espn:5347090', 'C', 'Joaquim Boumtje Boumtje'),
    'cbb:prizepicks:360448': ('DUKE', 'G', 'John Blackwell', 'cbb:espn:5103630', 'G', 'John Blackwell'),
    'cbb:underdog:3b22da9d-f74a-42a9-ba97-248494519502':
        ('DUKE', 'C', 'Patrick Ngongba', 'cbb:espn:4873209', 'C', 'Patrick Ngongba II'),
    # ESPN 401926136 and the 2026-27 Rutgers roster both list the Jr. suffix.
    'cbb:underdog:ea7e46b9-29bb-4b3d-abfa-6f7dc218335b':
        ('RUTG', 'G', 'Darren Buchanan', 'cbb:espn:5105402', 'G', 'Darren Buchanan Jr.'),
}

# Full team labels on those same book fixtures (2026-12-15). The NHL
# scoreboard includes the official tag and nickname but omits the city.
_BOOK_TEAMS = {
    'nhl': {**_NHL_CLUBS, **{short: _NHL_CLUBS[code] for code, short in _NHL_SHORT.items()}},
    'cbb': {
        'DUKE': ('150', 'DUKE', 'Blue Devils', 'Duke Blue Devils'),
        'CAMP': ('2097', 'CAM', 'Fighting Camels', 'Campbell Fighting Camels'),
        'RUTG': ('164', 'RUTG', 'Scarlet Knights', 'Rutgers Scarlet Knights'),
        'SPC': ('2612', 'SPU', 'Peacocks', "Saint Peter's Peacocks"),
    },
}


def _book_fixture(offer, event, index, sets, owners, spelling):
    """Verify both sides and the provider namespace before using a spelling."""
    sport, platform = offer['sport'], offer.get('platform')
    source = 'nhl' if sport == 'nhl' else 'espn'
    if (event.get('source') != source or not str(event['id']).startswith(f'{sport}:{source}:')
            or not str(event['id']).split(':', 2)[2].isdigit()
            or not offer['player_id'].startswith(f'{sport}:{platform}:')
            or not str(offer.get('event_id')).startswith(f'{sport}:{platform}:')
            or not str(offer['event_id']).split(':', 2)[2].isdigit()
            or (offer.get('team'), offer.get('role'), offer.get('player')) != spelling[:3]):
        return False
    pair = offer.get('teams') or []
    # NHL and both books use away @ home. ESPN lists the home side first.
    ordered = pair if sport == 'nhl' else pair[::-1]
    if (len(pair) != 2 or ordered[index] != offer.get('team') or ordered[1-index] != offer.get('opponent')
            or offer.get('match') != f'{pair[0]} @ {pair[1]}'):
        return False
    for i, team in enumerate(event['teams']):
        tag = ordered[i]
        verified = _BOOK_TEAMS[sport].get(tag)
        if not verified:
            return False
        tid, abbr, nickname, full = verified
        aliases = team.get('aliases') or []
        title = offer.get('team_name' if i == index else 'opponent_name')
        expected = nickname if platform == 'prizepicks' and i == index else full
        if (str(team.get('id')) != tid or not aliases or aliases[0] != abbr or key(nickname) not in sets[i]
                or (sport == 'cbb' and key(full) not in sets[i])
                or (title != expected and not (tag == 'CAMP' and platform == 'prizepicks' and not title))
                or any(owners.get(key(v), set()) - {tid} for v in (tag, abbr, full))):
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


_GENERATION = frozenset(('jr', 'sr', 'ii', 'iii', 'iv', 'v'))
_CFB_LISTED = frozenset(key(n.rsplit(' ', 1)[0]) for n in _CFB_PLAYERS.values())


def _suffix_on():
    """SPORTS_CFB_SUFFIX_1223=0: only the names listed in _CFB_PLAYERS match without their suffix, as before."""
    return os.environ.get('SPORTS_CFB_SUFFIX_1223', '1').strip().lower() not in ('0', 'false', 'off', 'no')


def _generation_twin(offer, player):
    """feeds-1223: Underdog leaves Jr. / Sr. / II / III off college names ("Dierre Hill"); ESPN's roster and PrizePicks have it. On
    December 23, 14 of its 22 players without results stood on the same board with the suffix, from PrizePicks, in the same game. The
    caller has already proved the event, both teams and the start. The same position and the whole remaining name must agree here, and
    every roster player who fits is counted, so a father's namesake or a "Jr." beside a "III" stays ambiguous."""
    if (offer.get('sport') != 'cfb' or offer.get('platform') != 'underdog'
            or not str(player.get('id') or '').startswith('cfb:espn:')):
        return False
    parts = str(player.get('name') or '').split()
    if len(parts) < 3 or parts[-1].rstrip('.').lower() not in _GENERATION:
        return False
    if not _suffix_on() or key(offer.get('player')) in _CFB_LISTED:
        return False                    # a listed player is his listed ESPN id and nobody else
    role = key(offer.get('role'))
    return bool(role) and role == key(player.get('role')) and key(offer.get('player')) == key(' '.join(parts[:-1]))


_INDEX = object()


class _Catalog:
    """Index immutable inputs once per worker pass. Retain collisions and source order."""

    def __init__(self, events, players):
        self.events, self.players = events, players
        self.owners, self.by_tag, self.by_team, self.keys = {}, {}, {}, {}
        self.person_aliases = {}
        self.cfb_names, self.cfb_slots = {}, 0
        self.nhl_names, self.nhl_slots = {}, 0
        self.nhl_fast = os.getenv("SPORTS_NHL_PP_FAST_1229", "1") == "1"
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

    def roster_names(self, player, *, espn):
        # Use the roster row itself. A provider ID can appear on two rows
        # with different aliases. Book-specific additions stay local to an offer.
        row = id(player)
        if row not in self.person_aliases:
            # College slates can span dozens of rosters. Keep only a few teams
            # of normalized names. Each offer still checks the source and age.
            if espn and len(self.person_aliases) >= 512:
                self.person_aliases.clear()
            self.person_aliases[row] = frozenset(player_keys(player, espn=espn))
        return set(self.person_aliases[row])

    def candidates(self, tags):
        indices = {i for tag in tags for i in self.by_tag.get(tag, ())}
        return (self.events[i] for i in sorted(indices))

    def nhl_prices(self, team, name):
        """Only ordinary NHL PrizePicks aliases. Keep every collision in source order."""
        roster = self.by_team.get(("nhl", team), ())
        if team not in self.nhl_names:
            if len(roster) > 128:
                return roster
            names, count = {}, 0
            for row in roster:
                if (row.get("event_id") or row.get("roster_basis")
                        or not str(row.get("id", "")).startswith("nhl:")):
                    return roster
                # The full walk checks clocks even on non-matches. A bad
                # source row must still fail in its original position.
                try:
                    instant(row["observed_at"])
                    aliases = self.roster_names(row, espn=False)
                except (KeyError, ValueError, TypeError, OverflowError):
                    return roster
                for alias in aliases:
                    names.setdefault(alias, []).append(row)
                    count += 1
                    if count > 1024:
                        return roster
            if self.nhl_slots + count > 1024:
                self.nhl_names.clear()
                self.nhl_slots = 0
            if count:
                self.nhl_names[team] = names
                self.nhl_slots += count
        return self.nhl_names.get(team, {}).get(name, ())

    def cfb_prices(self, team, name):
        """Shortlist exact roster names for PP, retaining collisions in source order."""
        roster = self.by_team.get(("cfb", team), ())
        if len(roster) > 512:
            return roster
        if team not in self.cfb_names:
            names, count = {}, 0
            for row in roster:
                if row.get("event_id") or row.get("roster_basis"):
                    return roster
                # Match the plain path on malformed input. Keep the original
                # clock checks at use even for a player in this index.
                instant(row["observed_at"])
                for alias in self.roster_names(row, espn=True):
                    names.setdefault(alias, []).append(row)
                    count += 1
                    if count > 512:
                        return roster
            if self.cfb_slots + count > 512:
                self.cfb_names.clear()
                self.cfb_slots = 0
            if count:
                self.cfb_names[team] = names
                self.cfb_slots += count
        return self.cfb_names.get(team, {}).get(name, ())


def _goalie_role(offer, proof):
    # The lookup memo is intentionally shared across a player's markets.
    # Check these three new contracts on both a fresh resolution and a hit.
    if (offer.get("sport") == "nhl" and proof.get("resolved")
            and ((offer.get("platform") == "underdog" and offer.get("stat") in ("saves", "goals_allowed"))
                 or (offer.get("platform") == "prizepicks" and offer.get("stat") == "goals_allowed"))
            and (offer.get("scope") != "full_game" or offer.get("role") != "G" or proof.get("role") != "G"
                 or proof.get("source") != "nhl" or (proof.get("proof") or {}).get("roster_basis"))):
        return {"resolved": False, "reason": "unverified_player_event_team"}
    return proof


def resolve(offer,events,players,*,now,max_age_s=21600,start_tolerance_s=900,memo=None):
    """Optional memo belongs to one immutable snapshot in the shadow worker."""
    if memo is None:
        return _goalie_role(offer, _resolve(offer, events, players, now, max_age_s, start_tolerance_s))
    catalog = memo.get(_INDEX)
    if catalog is None or catalog.events is not events or catalog.players is not players:
        memo.clear()
        catalog = memo[_INDEX] = _Catalog(events, players)
    person = tuple(offer.get(k) for k in (
        "sport", "platform", "player_id", "event_id", "player", "team",
        "team_name", "opponent", "opponent_name", "start")) + (
            (str(offer.get('role')), str(offer.get('match'))) if offer.get('sport') in ('nhl', 'cbb', 'cfb') else ())
    if offer.get("sport") == 'cbb' and offer.get('platform') == 'underdog':
        person += (repr(offer.get("cbb_number")),)
    if offer.get("sport") == 'cfb' and offer.get('platform') == 'underdog':
        person += (_suffix_on(),)
    token = (person, tuple(offer.get("teams", [])), now, max_age_s, start_tolerance_s,
             id(events), id(players))
    if token not in memo:
        if len(memo) >= 1024:
            memo.clear()
            memo[_INDEX] = catalog
        memo[token] = _resolve(offer, events, players, now, max_age_s, start_tolerance_s, catalog)
    return _goalie_role(offer, memo[token])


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
    spelling = _BOOK_SPELLINGS.get(offer.get('player_id')) if (
        sport == 'nhl' or (sport == 'cbb' and ('camp' in pair or pair == {'rutg', 'spc'}))) else None
    if spelling and sport == 'nhl' and offer.get('player') == spelling[5]:
        spelling = None  # Exact roster spelling takes the normal path.
    college = _CFB_ROSTER_NAMES.get(offer.get('player_id')) if sport == 'cfb' else None
    if college:
        tag, team_id, role, book_name, source_id, roster_name = college
        prefix = f"cfb:{offer.get('platform')}:"
        if (not offer['player_id'].startswith(prefix) or not str(offer.get('event_id')).startswith(prefix)
                or (offer.get('team'), offer.get('role')) != (tag, role)
                or offer.get('player') not in (book_name, roster_name)):
            return {'resolved':False, 'reason':'unverified_player_event_team'}
    abbr_owner=catalog.owners if catalog else {}
    if (opponent_name or nj or ud_nj or spelling) and not catalog:
        for e in events:
            for t in e.get('teams') or []:
                for v in t.get('aliases',[]):
                    abbr_owner.setdefault(key(v),set()).add(str(t.get('id')))
    if (nj or ud_nj) and abbr_owner.get('nj',set())-{'1'}:
        return {'resolved':False,'reason':'ambiguous_identity'}
    offered_name = key(offer.get('player'))
    matched=[]
    numbered=set()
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
            if college and (delay != 0 or e.get('source') != 'espn' or not e['id'].startswith('cfb:espn:')
                            or str(team['id']) != team_id or (team.get('aliases') or [None])[0] != tag):
                continue
            other=1-index
            if delayed:
                if (key(offer.get('team')) not in sets[index] or opponent not in sets[other]
                        or key(offer.get('team')) in sets[other] or opponent in sets[index]):continue
                rosters=[{p['id'] for p in players if p.get('event_id')==e['id']
                            and p.get('team_id')==t['id'] and p.get('sport')=='cod'
                            and 0<=(at-instant(p['observed_at'])).total_seconds()<=max_age_s} for t in teams]
                if any(len(roster)!=4 for roster in rosters) or rosters[0]&rosters[1]:continue
            if spelling:
                if not _book_fixture(offer, e, index, sets, abbr_owner, spelling):
                    continue
            elif ud_nj:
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
                    code, tag = (team.get('aliases') or [''])[0], offer.get('team')
                    club = _NHL_CLUBS.get(code)
                    # PrizePicks writes LA, SJ and TB where the NHL writes LAK, SJS and TBL.
                    # Only those verified short codes, for that very club ID.
                    short = bool(club and str(team.get('id'))==club[0] and tag and tag==_NHL_SHORT.get(code)
                                 and not abbr_owner.get(key(tag),set())-{club[0]})
                    named = (str(rival.get('id'))=='1' and (rival.get('aliases') or [''])[0]=='NJD'
                             and 'devils' in sets[other]
                             and (key(tag)==key(code) or short))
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
            roster = catalog.by_team.get((sport,team["id"]), ()) if catalog else players
            if (catalog and sport == "cfb" and e.get("source") == "espn"
                    and offer.get("platform") == "prizepicks" and not college):
                # A registered private spelling or UD suffix rule needs the
                # whole roster. Ordinary PP names can only match exact aliases.
                roster = catalog.cfb_prices(team["id"], offered_name)
            elif (catalog and sport == "nhl" and catalog.nhl_fast and not spelling and not delayed
                  and offer.get("platform") == "prizepicks" and e.get("source") == "nhl"):
                roster = catalog.nhl_prices(team["id"], offered_name)
            for p in roster:
                if p.get('sport')!=sport or p.get('team_id')!=team['id']:continue
                if ud_nj and not str(p.get('id') or '').startswith('nhl:nhl:'):continue
                if (delayed or p.get('event_id')) and p.get('event_id')!=e['id']:continue
                if not str(p.get('id','')).startswith(sport+':'):continue
                if not 0<=(at-instant(p['observed_at'])).total_seconds()<=max_age_s:continue
                if p.get('roster_basis') and (offer.get('platform')!='prizepicks' or
                        p['roster_basis'][1:]!=[offer.get('event_id'),offer.get('start')]):continue
                if catalog and sport == 'nhl':
                    names = catalog.roster_names(p, espn=False)
                elif catalog and sport == 'cfb' and e.get('source') == 'espn':
                    names = catalog.roster_names(p, espn=True)
                else:
                    names = player_keys(p, espn=e.get('source') == 'espn')
                # The Lightning's own profile uses "Jeff Viel", while its NHL
                # roster lists Jeffrey Viel. Bind only this pair of IDs on
                # Tampa's verified roster. Keep the normal ambiguity check.
                if (sport == "nhl" and e.get("source") == "nhl" and str(team["id"]) == "14"
                        and p["id"] == "nhl:nhl:8479705" and key(p.get("name")) == "jeffreyviel"
                        and offer.get("platform") == "underdog"
                        and offer.get("player_id") == "nhl:underdog:d1023827-0aa8-4727-9b39-ab65a78c0169"):
                    names.add("jeffviel")
                # Count either spelling as a possible collision. Only the
                # registered player and role can pass the final check.
                if spelling and key(spelling[5]) in names:
                    names.add(key(spelling[2]))
                if college and key(roster_name) in names:
                    names.add(key(book_name))
                if vlr_names and pair and named:
                    verified = _val_name(offer, e, team, p)
                    if verified:
                        names.add(verified)
                if offered_name not in names and not _generation_twin(offer, p):
                    if (sport!='cbb' or spelling or not offer.get('cbb_number')
                            or not (p.get('context') or {}).get('cbb_number')):
                        continue
                    from .cbb_roster import proven
                    if not proven(offer,e,index,p,sets,abbr_owner):
                        continue
                    # Append alongside natural names. A second player or
                    # second event must still fail the ambiguity check.
                    numbered.add((e['id'], p['id']))
                matched.append((e,p,team,teams[other]))
    distinct={(e['id'],p['id']):(e,p,t,o) for e,p,t,o in matched}
    # Two Vancouver team-mates have identical names. This one Underdog player
    # key is a centre. Never use the defenceman if the centre is absent/stale,
    # or silently pick the first matching name. Do not resolve other collisions.
    if (sport == 'nhl' and offer.get('platform') == 'underdog'
            and offer.get('player_id') == 'nhl:underdog:d27de586-24cd-4090-981f-9127338e3b5b'):
        if (offer.get('team') != 'VAN' or offer.get('role') != 'C'
                or offered_name != 'eliaspettersson'
                or any(e.get('source') != 'nhl' or str(t['id']) != '23' or 'VAN' not in t['aliases']
                       or key(p.get('name')) != 'eliaspettersson'
                       or (p['id'], p.get('role')) not in (('nhl:nhl:8480012', 'C'), ('nhl:nhl:8483678', 'D'))
                       for e,p,t,_ in matched)):
            return {'resolved':False,'reason':'ambiguous_identity'}
        distinct = {pair: row for pair, row in distinct.items() if pair[1] == 'nhl:nhl:8480012'}
    if len(distinct)!=1:
        return {'resolved':False,'reason':'ambiguous_identity' if distinct else 'unverified_player_event_team'}
    e,p,t,o=next(iter(distinct.values()))
    # Natural names also enter the collision check above. A lone namesake
    # cannot substitute when the registered player is missing or stale.
    if spelling and (p['id'], p.get('role'), p.get('name')) != spelling[3:]:
        return {'resolved':False,'reason':'unverified_player_event_team'}
    if sport == 'cfb' and (p.get('context') or {}).get('unverified_position'):
        return {'resolved':False,'reason':'unverified_player_event_team'}
    if college and (p['id'], p.get('role'), p.get('name')) != (source_id, role, roster_name):
        return {'resolved':False,'reason':'unverified_player_event_team'}
    # Research only. This is the scoreboard snapshot at capture, never a current prop quote.
    market = (e.get('context') or {}).get('match_market')
    evidence = {}
    if (e['id'], p['id']) in numbered:
        evidence.update(cbb_number=offer['cbb_number'],cbb_opponent=offer['opponent_name'])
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
