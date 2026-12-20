"""fix-expid-1220: soccer / tennis identity plumbing from the 2026-12-20 sweep (ST-3, ST-4, ST-5, ST-10).

Replays of the live book labels (board reads 2026-12-20 01:54-02:13Z) against ESPN fixtures / rosters read the same night.
Identity only: no threshold, chance rule, stake or side changes."""
import pytest

from sports import expansion_history as history


def _side(tid, name, short=None, abbr=None):
    return dict(id='soccer:team:espn:' + tid, name=name, short_name=short or name, abbreviation=abbr or '')


def _soccer(comp, event, start, home, away, players):
    return dict(competition=comp, start=start, event_id=f'soccer:espn:{comp}:{event}:{event}', status='scheduled',
                participants=[home, away], players=players)


# ---------------------------------------------------------------- ST-4: PrizePicks "M'gladbach" v 'Schalke 04'
GLADBACH = _side('268', 'Borussia M\u00f6nchengladbach', 'Gladbach', 'BMG')
SCHALKE = _side('133', 'Schalke 04', 'Schalke', 'S04')
KICKOFF = '2026-12-20T18:30:00Z'


def _gladbach_match():
    players = [dict(id='soccer:player:espn:272135', name='Joe Scally', team_id=GLADBACH['id']),
               dict(id='soccer:player:espn:318343', name='Soufian El-Faouzi', team_id=SCHALKE['id']),
               dict(id='soccer:player:espn:220538', name='Nikola Kati\u0107', team_id=SCHALKE['id'])]
    return _soccer('ger.1', '401884693', KICKOFF, SCHALKE, GLADBACH, players)


def _pp(player, pid, team, teams, start=KICKOFF, code='ger.1', stat='passes_attempted'):
    return dict(sport='soccer', platform='prizepicks', player=player, player_id='soccer:prizepicks:' + pid, team=team,
                teams=teams, start=start, stat=stat, competition_code=code)


def test_st4_gladbach_label_links_the_fixture(monkeypatch):
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '1')
    m = _gladbach_match()
    scally = _pp('Joe Scally', '366618', "M'gladbach", ["M'gladbach", 'Schalke 04'])
    assert history.resolve(scally, [m]) == dict(competition='ger.1', event_id=m['event_id'],
                                                player_id='soccer:player:espn:272135')
    katic = _pp('Nikola Katic', '366827', 'Schalke 04', ['Schalke 04', "M'gladbach"], stat='clearances')
    assert history.resolve(katic, [m])['player_id'] == 'soccer:player:espn:220538'
    # PrizePicks' own El-Faouzi spelling: its own checked entry (the Underdog one is keyed to the Underdog id)
    faouzi = _pp('Soufiane El-Faouzi', '366823', 'Schalke 04', ['Schalke 04', "M'gladbach"])
    assert history.resolve(faouzi, [m])['player_id'] == 'soccer:player:espn:318343'
    assert history.resolve(dict(faouzi, player_id='soccer:prizepicks:1'), [m]) is None
    assert history.resolve(dict(faouzi, start='2026-12-20T18:31:00Z'), [m]) is None     # the entry pins the kickoff
    # still exact labels only: a near spelling of the club pairs with nothing
    assert history.resolve(dict(scally, team='Mgladbach', teams=['Mgladbach', 'Schalke 04']), [m]) is None


def test_st4_gladbach_alias_never_pairs_without_both_teams():
    m = _gladbach_match()
    other = _soccer('ger.1', '1', KICKOFF, _side('131', 'Bayer Leverkusen', 'Leverkusen', 'B04'), GLADBACH,
                    [dict(id='soccer:player:espn:272135', name='Joe Scally', team_id=GLADBACH['id'])])
    o = _pp('Joe Scally', '366618', "M'gladbach", ["M'gladbach", 'Schalke 04'])
    assert history.resolve(o, [other]) is None
    assert history.resolve(o, [m, dict(m, event_id='soccer:espn:ger.1:2:2')]) is None     # two fixtures: abstain


# ---------------------------------------------------------------- ST-10: PrizePicks 'Newcastle' v 'Adelaide Utd'
JETS = _side('5323', 'Newcastle Jets', 'Newcastle Jets', 'NEW')
ADELAIDE = _side('5321', 'Adelaide United FC', 'Adelaide Utd', 'ADL')


def _aus_match():
    players = [dict(id='soccer:player:espn:9001', name='Max Burgess', team_id=JETS['id']),
               dict(id='soccer:player:espn:9002', name='Ethan Alagich', team_id=ADELAIDE['id'])]
    return _soccer('aus.1', '401892118', '2026-12-20T08:00:00Z', ADELAIDE, JETS, players)


@pytest.mark.parametrize('start', ['2026-12-20T08:00:00Z', '2026-12-20T06:00:00Z'])
def test_st10_newcastle_label_links_both_listed_kickoffs(start):
    """PrizePicks listed 3 rows of event 205986 at 06:00Z and 3 at 08:00Z; ESPN has the one fixture at 08:00Z. Both
    stay inside resolve's inclusive 2 h window (exactly 7200 s), so all six rows reach the same ESPN fixture."""
    m = _aus_match()
    o = _pp('Max Burgess', '283438', 'Newcastle', ['Newcastle', 'Adelaide Utd'], start=start, code=None)
    o.pop('competition_code')
    assert history.resolve(o, [m]) == dict(competition='aus.1', event_id=m['event_id'],
                                           player_id='soccer:player:espn:9001')
    o2 = _pp('Ethan Alagich', '1', 'Adelaide Utd', ['Adelaide Utd', 'Newcastle'], start=start, code=None)
    o2.pop('competition_code')
    assert history.resolve(o2, [m])['player_id'] == 'soccer:player:espn:9002'
    late = dict(o, start='2026-12-20T05:59:00Z')                     # past the 2 h window: never linked
    assert history.resolve(late, [m]) is None


def test_st10_newcastle_alias_cannot_take_newcastle_united():
    """'Newcastle' is Newcastle United's ESPN short name; the A-League alias belongs to ESPN 5323 only, so an eng.1
    'Newcastle' v 'Sunderland' line keeps resolving to Newcastle United's fixture."""
    united = _side('361', 'Newcastle United', 'Newcastle', 'NEW')
    sunderland = _side('366', 'Sunderland', 'Sunderland', 'SUN')
    eng = _soccer('eng.1', '7', '2026-12-20T08:00:00Z', united, sunderland,
                  [dict(id='soccer:player:espn:1', name='Bruno Guimar\u00e3es', team_id=united['id'])])
    aus = _aus_match()
    aus['players'].append(dict(id='soccer:player:espn:2', name='Bruno Guimar\u00e3es', team_id=JETS['id']))
    o = _pp('Bruno Guimaraes', '9', 'Newcastle', ['Newcastle', 'Sunderland'], start='2026-12-20T08:00:00Z', code=None)
    o.pop('competition_code')
    assert history.resolve(o, [eng, aus]) == dict(competition='eng.1', event_id=eng['event_id'],
                                                  player_id='soccer:player:espn:1')
    assert 'newcastle' in history.participant_names(JETS)
    assert 'newcastle' not in history.participant_names(ADELAIDE)


# ---------------------------------------------------------------- ST-5: Underdog spellings with a second surname
UD_CASES = [
    ('32ae3ffa-f3af-4e73-8ea1-51a3c265cca5', 'Alieu Eybi Njie', 'ita.1', '109', 'ACF Fiorentina', 'Fiorentina',
     '107', 'Bologna FC', 'Bologna', '2026-12-20T11:30:00Z', '367743', 'Alieu Njie'),
    ('d6df4e5c-e9ce-42b1-af9b-c9e338dfbccb', 'Alessandro Gianni Romano', 'ita.1', '2925', 'Cagliari Calcio', 'Cagliari',
     '239', 'Torino FC', 'Torino', '2026-12-20T14:00:00Z', '6729', 'Alessandro Romano'),
    ('47d21068-df56-45aa-b93e-8c93a56cf8ec', 'Juan Rodriguez Camejo', 'ita.1', '2925', 'Cagliari Calcio', 'Cagliari',
     '239', 'Torino FC', 'Torino', '2026-12-20T14:00:00Z', '361506', 'Juan Rodr\u00edguez'),
    ('5aa95393-e75b-468d-8438-ed2b5194dd45', 'Juan Berrocal Gonzalez', 'esp.1', '99', 'Malaga CF', 'M\u00e1laga',
     '101', 'Rayo Vallecano', 'Rayo Vallecano', '2026-12-20T13:00:00Z', '262061', 'Juan Berrocal'),
]


@pytest.mark.parametrize('case', UD_CASES, ids=[c[1] for c in UD_CASES])
def test_st5_underdog_second_surname_spellings(case, monkeypatch):
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '1')
    uid, label, comp, team, book_team, espn_team, opp, book_opp, espn_opp, start, pid, name = case
    own, rival = _side(team, espn_team), _side(opp, espn_opp)
    roster = [dict(id='soccer:player:espn:' + pid, name=name, team_id=own['id'])]
    m = _soccer(comp, '1', start, own, rival, roster)
    o = dict(sport='soccer', platform='underdog', player=label, player_id='soccer:underdog:' + uid, team=book_team,
             teams=[book_team, book_opp], team_aliases=[[espn_team], [espn_opp]], start=start, stat='shots')
    assert history.resolve(o, [m]) == dict(competition=comp, event_id=m['event_id'],
                                           player_id='soccer:player:espn:' + pid)
    assert history.resolve(dict(o, player_id='soccer:underdog:other'), [m]) is None
    assert history.resolve(o, [dict(m, players=[dict(roster[0], team_id=rival['id'])])]) is None   # never the opponent
    assert history.resolve(o, [dict(m, players=[dict(roster[0], name='Someone Else')])]) is None
    monkeypatch.setenv('SOCCER_VERIFIED_LINKS_1213', '0')
    assert history.resolve(o, [m]) is None


# ---------------------------------------------------------------- ST-3: one tennis match, two stores, two books
def _tennis(comp, eid, names, ids, start='2026-12-20T14:30:00Z'):
    return {'competition': comp, 'event_id': eid, 'start': start, 'status': 'scheduled',
            'participants': [{'id': i, 'name': n} for i, n in zip(ids, names)]}


PAIR = ['Ekaterina Alexandrova', 'Joanna Garland']
TOUR = _tennis('wta', 'wta:espn:wta:504-2026:187618', PAIR, ['wta:player:espn:3182', 'wta:player:espn:77'])
LOW = _tennis('wta125', 'wta:365scores:wta125:6192:4926305', PAIR[::-1],
              ['wta:player:365scores:51206', 'wta:player:365scores:25219'])
UD = {'sport': 'tennis', 'platform': 'underdog', 'tour': 'wta', 'competition': 'WTA 125K Somewhere',
      'player': 'Ekaterina Alexandrova', 'opponent': 'Joanna Garland', 'start': '2026-12-20T14:30:00Z',
      'stat': 'games_played', 'scope': 'full_game'}
PP = {'sport': 'tennis', 'platform': 'prizepicks', 'tour': None, 'player': 'Ekaterina Alexandrova',
      'opponent': 'Joanna Garland', 'start': '2026-12-20T14:30:00Z'}
TOUR_ID = {'competition': 'wta', 'event_id': TOUR['event_id'], 'player_id': 'wta:player:espn:3182'}
LOW_ID = {'competition': 'wta125', 'event_id': LOW['event_id'], 'player_id': 'wta:player:365scores:25219'}


def test_st3_resolve_itself_is_unchanged():
    assert history.resolve(UD, [TOUR, LOW]) == LOW_ID          # Underdog: the 365Scores level store, as before
    assert history.resolve(PP, [TOUR, LOW]) == TOUR_ID         # PrizePicks: the tour store (two-store rule)


def test_st3_tour_twin_is_the_same_match_only():
    assert history.tour_twin(UD, [TOUR, LOW], LOW_ID) == TOUR_ID
    near = dict(LOW, start='2026-12-20T14:10:00Z')                         # 20 min apart: one match
    assert history.tour_twin(UD, [TOUR, near], LOW_ID) == TOUR_ID
    far = dict(LOW, start='2026-12-20T15:01:00Z')                          # 31 min apart: two matches
    assert history.tour_twin(UD, [TOUR, far], LOW_ID) is None
    assert history.tour_twin(UD, [TOUR], None) == TOUR_ID                  # only the tour store lists it
    assert history.tour_twin(UD, [LOW], LOW_ID) is None
    assert history.tour_twin(PP, [TOUR, LOW], TOUR_ID) is None             # PrizePicks already reads the tour store
    assert history.tour_twin(dict(UD, competition='WTA Somewhere'), [TOUR, LOW], None) is None   # not a 125 label
    assert history.tour_twin(dict(UD, tour='atp'), [TOUR, LOW], None) is None
    swapped = dict(UD, opponent='Someone Else')
    assert history.tour_twin(swapped, [TOUR, LOW], None) is None           # exact pair, both players
    assert history.tour_twin(UD, [TOUR, dict(TOUR, event_id='dup')], LOW_ID) is None   # one answer only
    chall = dict(UD, tour='atp', competition='2025 ATP Challenger Bogota', player='A B', opponent='C D')
    atp = _tennis('atp', 'atp:espn:1', ['A B', 'C D'], ['atp:player:espn:1', 'atp:player:espn:2'])
    assert history.tour_twin(chall, [atp], None)['player_id'] == 'atp:player:espn:1'


class _History:
    """The expansion_history calls _tour_twin_identity makes, with stored game counts per player id."""
    import sqlite3

    def __init__(self, counts, twin=TOUR_ID):
        self.counts, self.twin, self.reads = counts, twin, []

    def tour_twin(self, offer, matches, identity):
        return self.twin

    def _file_signature(self, path):
        return (1, 1)

    def history_games(self, path, signature, player, stat, scope, before):
        self.reads.append((player, stat, scope))
        source = '365scores' if ':365scores:' in player else 'espn'
        return [{'source': source}] * self.counts.get(player, 0) + [{'source': 'other'}] * self.extra

    extra = 0


def _twin(h, identity=LOW_ID, offer=UD, memo=None):
    from sports.expansion_research import _tour_twin_identity
    return _tour_twin_identity(h, dict(offer, start='2099-01-01T00:00:00Z'), [], identity, lambda comp: f'/{comp}.db',
                               memo)


def test_st3_research_takes_the_tour_identity_only_under_min_games():
    # Alexandrova live: 4 matches in the 365Scores store, 10+ in ESPN's -> the tour identity
    h = _History({LOW_ID['player_id']: 4, TOUR_ID['player_id']: 20})
    assert _twin(h) == TOUR_ID
    assert h.reads == [(LOW_ID['player_id'], 'games_played', 'full_game'), (TOUR_ID['player_id'], 'games_played', 'full_game')]
    # a player with MIN_GAMES (5) or more 365Scores matches keeps the identity: no shown chance moves
    h = _History({LOW_ID['player_id']: 5, TOUR_ID['player_id']: 20})
    assert _twin(h) == LOW_ID
    assert h.reads == [(LOW_ID['player_id'], 'games_played', 'full_game')]
    # only matches the forecast may read count: 4 readable + 9 from a source that is not a forecast input -> under 5
    h = _History({LOW_ID['player_id']: 4, TOUR_ID['player_id']: 20})
    h.extra = 9
    assert _twin(h) == TOUR_ID
    # the tour store has no more matches: keep
    assert _twin(_History({LOW_ID['player_id']: 3, TOUR_ID['player_id']: 3})) == LOW_ID
    # no 365Scores answer at all -> the tour answer
    assert _twin(_History({}), identity=None) == TOUR_ID
    # no twin -> the resolve answer, whatever it is
    assert _twin(_History({}, twin=None)) == LOW_ID
    assert _twin(_History({}, twin=None), identity=None) is None


def test_st3_one_decision_per_player_and_match_for_every_set_score_line():
    """Every set-score line of one player in one match moves together (one memo entry), whatever its own stat's count;
    theScore stats (aces / double faults / break points) and components keep the 365Scores identity, so a line whose
    tour-store rows may not settle never moves."""
    memo = {}
    h = _History({LOW_ID['player_id']: 4, TOUR_ID['player_id']: 20})
    for stat in ('games_played', 'games_won', 'sets_played', 'sets_won', 'tie_breakers_played'):
        assert _twin(h, offer=dict(UD, stat=stat), memo=memo) == TOUR_ID
    assert len(h.reads) == 2 and len(memo) == 1                       # decided once, reused for the siblings
    for stat in ('breakpoints_won', 'aces', 'double_faults', 'fantasy_tennis'):
        assert _twin(h, offer=dict(UD, stat=stat), memo=memo) == LOW_ID
    keep = {}
    h = _History({LOW_ID['player_id']: 7, TOUR_ID['player_id']: 20})
    for stat in ('games_played', 'sets_won'):
        assert _twin(h, offer=dict(UD, stat=stat), memo=keep) == LOW_ID
    assert keep == {(LOW_ID['event_id'], LOW_ID['player_id'], TOUR_ID['event_id'], TOUR_ID['player_id']): False}


def test_st3_research_keeps_resolve_answer_on_read_failure():
    class Broken(_History):
        def history_games(self, *a):
            raise self.sqlite3.OperationalError('locked')
    assert _twin(Broken({})) == LOW_ID


def test_st3_flag(monkeypatch):
    monkeypatch.delenv('SCOUT_TENNIS_UD_TOUR_TWIN', raising=False)
    assert history.ud_tour_twin_on()
    monkeypatch.setenv('SCOUT_TENNIS_UD_TOUR_TWIN', '0')
    assert not history.ud_tour_twin_on()


# ---------------------------------------------------------------- admin links report (ST-2 / ST-4 / ST-5 / ST-6 / ST-10)
def _offer(platform, event, player, start, rev='r1', oid=None, teams=('A', 'B'), stat='shots'):
    return dict(sport='soccer', platform=platform, event_id=event, player_id=f'{platform}:{player}', player=player,
                stat=stat, scope='full_game', start=start, offer_id=oid or f'{platform}-{player}-{stat}', revision=rev,
                teams=list(teams), line=1.5)


def test_links_report_lists_each_gap_class():
    from sports import api_expansion_links as L
    from sports.expansion_research import key
    from sports.expansion_forecasts import offer_key
    t = '2026-12-20T18:30:00Z'
    gl = [_offer('prizepicks', 'pp:206106', n, t, teams=("M'gladbach", 'Schalke 04')) for n in ('Joe Scally', 'Daniel Batz')]
    ud = [_offer('underdog', 'ud:1', n, t, teams=('SCH', 'BMG')) for n in ('Joe Scally', 'Kenan Karaman', 'Alieu X')]
    nc = [_offer('prizepicks', 'pp:205986', 'Max Burgess', '2026-12-20T06:00:00Z'),
          _offer('prizepicks', 'pp:205986', 'Joshua Smits', '2026-12-20T08:00:00Z')]
    offers = gl + ud + nc
    espn = 'soccer:espn:ger.1:401884693:401884693'
    research = {key(o): {'identity': {'event_id': espn, 'player_id': o['player'], 'competition': 'ger.1'}}
                for o in ud[:2]}
    moved = dict(ud[0], revision='r0')                       # the same Underdog offer, published at its old revision
    published = {offer_key(moved): {'platform': 'underdog', 'offer_id': ud[0]['offer_id']},
                 offer_key(ud[1]): {'platform': 'underdog', 'offer_id': ud[1]['offer_id']}}
    r = L.board_gaps(offers, research, published, 50, key, offer_key)
    zero = {z['event_id']: z for z in r['zero_link_fixtures']['rows']}
    assert set(zero) == {'pp:206106', 'pp:205986'}
    assert zero['pp:206106']['other_book_events'] == [espn] and zero['pp:206106']['offers'] == 2
    assert zero['pp:205986']['other_book_events'] == []
    part, = r['unresolved_players']['rows']
    assert part['event_id'] == 'ud:1' and part['unresolved'] == {'Alieu X': 1} and part['linked'] == 2
    multi, = r['multi_start_events']['rows']
    assert multi['event_id'] == 'pp:205986' and multi['starts'] == ['2026-12-20T06:00:00Z', '2026-12-20T08:00:00Z']
    gap = r['revision_gap']
    assert gap['total'] == 1 and gap['rows'][0]['player'] == 'Joe Scally' and gap['linked_offers'] == 2
    assert gap['share'] == round(1 / len(offers), 4)
    assert L.board_gaps(offers, research, published, 1, key, offer_key)['zero_link_fixtures']['total'] == 2


def test_links_route_is_admin_only_bounded_and_reads_worker_files(tmp_path, monkeypatch):
    import json
    from sports import web, api_expansion_links as L
    assert web.ROUTES['/api/sports/admin/expansion/links'] == ('sports.api_expansion_links:admin', web.ADMIN, ('GET',))
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    req = lambda **q: type('R', (), {'query': q})()
    assert L.admin(req(sport='nba'))[0] == 404
    (tmp_path / 'soccer').mkdir()
    rows = {str(i): {'name': f'P{i}', 'team_id': 'soccer:team:espn:359', 'competition': 'eng.1',
                     'last_seen': f'2026-12-{10 + i:02d}T00:00:00Z', 'events': ['e1', 'e2']} for i in range(5)}
    (tmp_path / 'soccer' / 'detail-unlinked.json').write_text(json.dumps(rows), encoding='utf-8')
    got = L.fotmob_unlinked('soccer', 2)
    assert got['state'] == 'ok' and got['total'] == 5 and [r['fotmob_id'] for r in got['rows']] == ['4', '3']
    assert L.fotmob_unlinked('tennis', 2) is None
    code, body = L.admin(req(sport='soccer', limit='2'))
    assert code == 200 and body['sports']['soccer']['fotmob_unlinked']['total'] == 5
    assert body['sports']['soccer']['board']['state'] == 'unavailable'      # no board on disk: reported, never a 5xx
    (tmp_path / 'soccer' / 'detail-unlinked.json').unlink()
    assert L.fotmob_unlinked('soccer', 2) == {'state': 'absent', 'rows': []}
    assert L._limit(req(limit='9999')) == 200 and L._limit(req(limit='x')) == 50


def test_st3_read_failure_keeps_the_last_identity():
    """Transient-failure rule (review of 54f84201a): a failed store read never moves a line. A line whose last research
    entry already held the tour-store twin keeps it; one that held the 365Scores identity keeps that; nothing is memoised."""
    class Broken(_History):
        def history_games(self, *a):
            raise self.sqlite3.OperationalError('locked')
    from sports.expansion_research import _tour_twin_identity
    memo = {}
    offer = dict(UD, start='2099-01-01T00:00:00Z')
    got = _tour_twin_identity(Broken({}), offer, [], LOW_ID, lambda comp: f'/{comp}.db', memo, dict(TOUR_ID))
    assert got == TOUR_ID and memo == {}
    assert _tour_twin_identity(Broken({}), offer, [], LOW_ID, lambda comp: f'/{comp}.db', memo, dict(LOW_ID)) == LOW_ID
    assert _tour_twin_identity(Broken({}), offer, [], LOW_ID, lambda comp: f'/{comp}.db', memo, None) == LOW_ID
    other = dict(TOUR_ID, player_id='wta:player:espn:77')                  # the opponent's twin: not this line's
    assert _tour_twin_identity(Broken({}), offer, [], LOW_ID, lambda comp: f'/{comp}.db', memo, other) == LOW_ID


def test_st3_publish_saves_the_tour_identity_flag_on_only(tmp_path, monkeypatch):
    """The research call site itself (expansion_research._publish): an Underdog WTA 125K games_played line of a player with
    2 readable 365Scores matches and 6 in the ESPN tour store is saved under the tour identity; flag off, as before."""
    from contextlib import closing
    from sports import expansion_research as r, store
    from sports.expansion import isolated_database
    from sports.contracts import Event, StatObservation
    now, start = '2026-12-20T10:00:00Z', '2026-12-20T14:30:00Z'
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(r, 'now_utc', lambda: now)
    root = tmp_path / 'tennis'
    root.mkdir()
    o = dict(UD, platform='underdog', variant='balanced', line=20.5, sides={'over': {}, 'under': {}},
             observed_at=now, event_id='tennis:underdog:1', player_id='tennis:underdog:a', offer_id='one', revision='v1')
    monkeypatch.setattr(r.boards, 'board', lambda q: (200, {'offers': [o]}))
    history.atomic_json(root / 'current-matches.json', [TOUR, LOW])

    def seed(comp, league, source, pid, n):
        with closing(store.connect(isolated_database(tmp_path, comp))) as c:
            rows = []
            for i in range(n):
                ev, day = f'wta:{source}:{comp}:past:{i}', f'2026-12-{i + 1:02d}T10:00:00Z'
                rows += [Event(ev, league, 2026, 'unknown', None, None, day, source, status='final',
                               observed_at=day, known_at=day),
                         StatObservation(ev, league, pid, 'player', 'full_game', 'no', 'games_played', 'count',
                                         20 + i, 'played', source, str(i), True, day, day)]
            rows.append(Event((TOUR if comp == 'wta' else LOW)['event_id'], league, 2026, 'unknown', None, None, start,
                              source, status='scheduled', observed_at=now, known_at=now))
            out = store.put_many(c, rows)
            assert not out.get('quarantined'), out
    seed('wta125', 'wta', '365scores', LOW_ID['player_id'], 2)
    seed('wta', 'wta', 'espn', TOUR_ID['player_id'], 6)

    def run():
        (root / 'research-carry.json').unlink(missing_ok=True)       # never carry the last pass: re-read every time
        r._publish('tennis', budget_s=8, results_at=now)
        return r.saved('tennis')['players'][r.key(o)]
    monkeypatch.setenv('SCOUT_TENNIS_UD_TOUR_TWIN', '0')
    off = run()
    assert off['identity'] == LOW_ID and len(off['games']) == 2
    monkeypatch.setenv('SCOUT_TENNIS_UD_TOUR_TWIN', '1')
    on = run()
    assert on['identity'] == TOUR_ID and len(on['games']) == 6
    # a break-points line of the same player keeps the 365Scores identity (its tour-store rows are theScore's)
    bp = dict(o, stat='breakpoints_won', line=2.5, offer_id='two')
    monkeypatch.setattr(r.boards, 'board', lambda q: (200, {'offers': [o, bp]}))
    r._publish('tennis', budget_s=8, results_at=now)
    assert r.saved('tennis')['players'][r.key(bp)]['identity'] == LOW_ID


def test_st3_draw_linked_line_is_never_rekeyed(tmp_path, monkeypatch):
    """Review of 54f84201a: a line resolve() cannot name but the current-draw link can (book 'Daniil Sarksian' v 365Scores
    'Sarksian D.') keeps its 365Scores draw identity even when the ESPN tour store lists the exact pair at the same time;
    the tour store answers a line with no identity only after the draw link found none."""
    from sports import expansion_research as r, tennis_draw_links as links
    from sports.tests.test_tennis_draw_links_1214 import NOW, START, game, quote
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(r, 'now_utc', lambda: NOW)
    (tmp_path / 'tennis').mkdir()
    o, m = quote(), game()
    atp = {'competition': 'atp', 'event_id': 'atp:espn:atp:1-2026:5', 'start': START, 'status': 'scheduled',
           'participants': [{'id': 'atp:player:espn:1', 'name': 'Daniil Sarksian'},
                            {'id': 'atp:player:espn:2', 'name': 'M Rifqi Fitriadi'}]}
    assert history.resolve(o, [m, atp]) is None
    assert history.tour_twin(o, [m, atp], None)['player_id'] == 'atp:player:espn:1'
    draw = links.checked([o], [m, atp], NOW).lookup(o, o)
    assert draw and draw['competition'] == 'atp_challenger'
    monkeypatch.setattr(r.boards, 'board', lambda q: (200, {'offers': [o]}))
    history.atomic_json(tmp_path / 'tennis' / 'current-matches.json', [m, atp])
    r._publish('tennis', budget_s=8, results_at=NOW)
    fact = r.saved('tennis')['players'][r.key(o)]
    assert fact['identity'] == draw and fact.get('current_draw_link')
    # without the draw link (switched off) the tour store is the only identity
    monkeypatch.setenv('SCOUT_TENNIS_CURRENT_DRAW', '0')
    (tmp_path / 'tennis' / 'research-carry.json').unlink(missing_ok=True)
    (tmp_path / 'tennis' / 'research.json').unlink(missing_ok=True)
    r._publish('tennis', budget_s=8, results_at=NOW)
    assert r.saved('tennis')['players'][r.key(o)]['identity']['player_id'] == 'atp:player:espn:1'
