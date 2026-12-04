"""R7 fm-pages-1204: FotMob's /api/data JSON answers 401 to unsigned requests (every soccer history pass logged
fotmob 1 request 0 ok, squads 6 requests 0 ok, 7 bare 'HttpError's). The same documents are read from FotMob's public
pages. Fixtures: real pages captured 2026-12-04 (Premier League fixtures, Liverpool squad, Tottenham v Fulham 5795544),
trimmed to a few rows; the page wrapper (Next.js data script) is FotMob's own."""
import json
import time
from pathlib import Path

import pytest

from sports import expansion_collect as phases, expansion_fotmob as fm, expansion_soccer_detail as detail
from sports import expansion_squads as squads, net

FIX = Path(__file__).parent / 'fixtures' / 'fotmob_pages_1204'
TOT, FUL = 'soccer:team:espn:367', 'soccer:team:espn:370'


def page(name):
    return (FIX / name).read_text(encoding='utf-8')


def espn_match(event_id='soccer:espn:eng.1:1:1', start='2026-12-03T20:00:00Z'):
    """The ESPN side of Tottenham 1-1 Fulham, with ESPN ids and the same exact player names."""
    body = fm.extract_match(page('match_5795544.html'), '5795544')
    team = {9879: FUL, 8586: TOT}
    players = [{'id': f"soccer:player:espn:{p['id']}", 'name': p['name'], 'team_id': team[p['teamId']]}
               for p in body['content']['playerStats'].values()]
    return {'event_id': event_id, 'competition': 'eng.1', 'start': start, 'status': 'final',
            'participants': [{'id': TOT, 'name': 'Tottenham Hotspur', 'short_name': 'Tottenham'},
                             {'id': FUL, 'name': 'Fulham'}],
            'players': players, 'scores': {TOT: 1.0, FUL: 1.0}}


def serve(calls, pages=None, fail=None, json_docs=None):
    """A capped-GET fake, recording each URL: FotMob pages (fixture name or raw HTML) through the page route, other
    (ESPN) URLs as JSON from json_docs."""
    pages = pages or {'/leagues/47/fixtures': 'league_47.html', '/match/5795544': 'match_5795544.html',
                      '/teams/8650/squad': 'team_8650.html'}

    def get(url, params, timeout=10, page=None):
        calls.append(url)
        if fail:
            raise net.HttpError(fail, url, '')
        assert 'api/data' not in url                                 # never the 401 API again
        if page is None:
            if url in (json_docs or {}):
                return json_docs[url]
            raise net.HttpError(404, url, '')
        for tail, name in pages.items():
            if url.endswith(tail):
                return page(name if name.startswith('<') else globals()['page'](name))
        raise net.HttpError(404, url, '')
    return get


def test_match_page_is_the_match_details_document_parse_detail_reads():
    body = fm.extract_match(page('match_5795544.html'), 5795544)
    assert set(body) == {'general', 'header', 'content'} and body['general']['parentLeagueId'] == 47
    feed = detail.parse_detail(body, 'eng.1', [espn_match()], '2026-12-04T07:00:00Z')
    by = {(r.participant_id, r.stat): r.value for r in feed.records}
    stats = {s for _, s in by}
    assert {'minutes', 'passes_attempted', 'tackles', 'clearances', 'touches'} <= stats
    assert len({p for p, _ in by}) == 3                              # Cairney, Leno, Robertson: all three joined
    assert all(r.source == 'fotmob' and r.source_ref == '5795544' for r in feed.records)


def test_team_page_is_the_teams_document_squad_member_reads():
    doc = fm.extract_team(page('team_8650.html'), 8650)
    assert squads.squad_member(doc, 'Alisson Becker') == {'id': '319784', 'name': 'Alisson Becker', 'shirt': 1,
                                                          'dob': '1992-10-02'}
    assert squads.squad_member(doc, 'Alisson') is None              # exact names only, as before


def test_league_page_is_a_listing_with_int_team_ids():
    listing = fm.extract_league(page('league_47.html'), 47)
    (league,) = listing['leagues']
    assert detail.league_of_listing(league) == 'eng.1'
    row = next(r for r in league['matches'] if r['id'] == '5795544')
    assert row['home'] == {'name': 'Tottenham Hotspur', 'shortName': 'Tottenham', 'id': 8586}   # str "8586" -> int
    m = espn_match()
    assert detail.resolve_match(row, 'eng.1', [m])[0] is m
    assert squads._fotmob_team(listing, 'eng.1', m, m['participants'][1]) == 9879


@pytest.mark.parametrize('call', [lambda: fm.extract_match(page('match_5795544.html'), 1),
                                  lambda: fm.extract_team(page('team_8650.html'), 8651),
                                  lambda: fm.extract_league(page('league_47.html'), 48),
                                  lambda: fm.extract_match('<html>no data</html>', 5795544),
                                  lambda: fm.page_props('<script id="__NEXT_DATA__">{bad</script>')])
def test_a_wrong_or_missing_document_is_a_failed_read(call):
    with pytest.raises(ValueError):
        call()


def test_detail_collector_reads_pages_and_stores_rows(tmp_path):
    calls, stored = [], []
    m = espn_match()
    errors = detail.collect_details({'eng.1': {'e': m}}, serve(calls), lambda feed, comp: stored.extend(feed.records),
                                    tmp_path, recent={})
    assert errors == [] and stored and {r.event_id for r in stored} == {m['event_id']}
    assert calls == ['https://www.fotmob.com/leagues/47/fixtures', 'https://www.fotmob.com/match/5795544']
    assert m['event_id'] in json.loads((tmp_path / 'detail-history-state.json').read_text())


def test_a_401_names_status_and_url_class_and_keeps_the_state(tmp_path):
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({'older': '2026-11-17T00:00:00Z'}))
    calls = []
    errors = detail.collect_details({'eng.1': {'e': espn_match()}}, serve(calls, fail=401), lambda *a: None, tmp_path,
                                    recent={})
    assert errors == ['HttpError:401:www.fotmob.com/leagues/{id}/fixtures'] and len(calls) == 1
    assert json.loads((tmp_path / 'detail-history-state.json').read_text()) == {'older': '2026-11-17T00:00:00Z'}


def test_another_leagues_match_that_day_is_never_stamped_as_read(tmp_path):
    """One league page per run: a same-date final of another competition was not looked up, so it stays due."""
    m = espn_match()
    other = dict(espn_match(event_id='soccer:espn:esp.1:9:9'), competition='esp.1')
    detail.collect_details({'eng.1': {'e': m}, 'esp.1': {'o': other}}, serve([]), lambda *a: None, tmp_path, recent={})
    state = json.loads((tmp_path / 'detail-history-state.json').read_text())
    assert m['event_id'] in state and other['event_id'] not in state


def _offers_setup(tmp_path, names):
    match = {'event_id': 'soccer:espn:eng.1:5:5', 'competition': 'eng.1', 'start': '2026-12-06T15:00:00Z',
             'status': 'scheduled',
             'participants': [{'id': TOT, 'name': 'Tottenham Hotspur', 'short_name': 'Tottenham'},
                              {'id': FUL, 'name': 'Fulham'}],
             'players': [{'id': 'soccer:player:espn:1', 'name': 'Someone Else', 'team_id': TOT,
                          'identity_source': 'espn_team_roster'}]}
    offers = [{'sport': 'soccer', 'platform': 'prizepicks', 'start': match['start'], 'teams': ['Tottenham', 'Fulham'],
               'team': 'Tottenham', 'player': n, 'stat': 'passes_attempted', 'scope': 'full_game',
               'competition_code': 'eng.1'} for n in names]
    (tmp_path / 'board.json').write_text(json.dumps({'offers': offers}), encoding='utf-8')
    return match


def test_squads_one_failed_fotmob_read_stops_fotmob_for_the_pass_and_is_never_cached(tmp_path):
    match = _offers_setup(tmp_path, ['Player One', 'Player Two', 'Player Three'])
    calls = []
    out = squads.collect({'eng.1': {}}, serve(calls, fail=401), tmp_path, [match])
    assert out['checked'] == 3 and out['errors'] == ['HttpError:401:www.fotmob.com/leagues/{id}/fixtures']
    assert len(calls) == 1                                           # was one failed request per unresolved player
    doc = json.loads((tmp_path / squads.PATH).read_text(encoding='utf-8'))
    assert doc['links'] == {} and doc['misses'] == {}
    calls.clear()
    squads.collect({'eng.1': {}}, serve(calls, fail=401), tmp_path, [match])
    assert len(calls) == 1                                           # asked again next pass: the failure is not cached


def test_squads_reads_the_league_and_team_pages(tmp_path):
    """The fixture's FotMob team (8586) from the league page, its squad from team 8586's page, then the unchanged ESPN
    roster read: shirt + birth date agree -> the ESPN id. A page of another team is refused (identity check)."""
    match = _offers_setup(tmp_path, ['Alisson Becker'])
    match.update(start='2026-12-03T20:00:00Z')
    off = json.loads((tmp_path / 'board.json').read_text(encoding='utf-8'))
    off['offers'][0]['start'] = match['start']
    (tmp_path / 'board.json').write_text(json.dumps(off), encoding='utf-8')
    calls = []
    wrong = {'/leagues/47/fixtures': 'league_47.html', '/teams/8586/squad': 'team_8650.html'}
    out = squads.collect({'eng.1': {}}, serve(calls, pages=wrong), tmp_path, [match])
    assert calls == ['https://www.fotmob.com/leagues/47/fixtures', 'https://www.fotmob.com/teams/8586/squad']
    assert out['errors'] == ['PageError:id-mismatch:www.fotmob.com/teams/{id}/squad'] and out['linked'] == 0   # not 8586
    spurs = page('team_8650.html').replace('"team-8650"', '"team-8586"').replace('"id": 8650', '"id": 8586')
    roster = 'https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/teams/367/roster'
    docs = {roster: {'team': {'id': '367'}, 'athletes': [{'id': '99', 'displayName': 'Alisson', 'jersey': '1',
                                                          'dateOfBirth': '1992-10-02T07:00Z'}]}}
    calls.clear()
    out = squads.collect({'eng.1': {}}, serve(calls, pages={'/leagues/47/fixtures': 'league_47.html',
                                                             '/teams/8586/squad': spurs}, json_docs=docs),
                         tmp_path, [match])
    assert out['errors'] == [] and out['linked'] == 1 and calls[-1] == roster
    link = json.loads((tmp_path / squads.PATH).read_text(encoding='utf-8'))['links'][
        squads.key('eng.1', TOT, 'Alisson Becker')]
    assert link['player_id'] == 'soccer:player:espn:99' and link['basis'] == 'fotmob_squad_shirt_dob'
    assert link['fotmob_id'] == '319784'


def test_error_label():
    assert net.error_label(net.HttpError(401, 'https://www.fotmob.com/api/data/teams?id=8650')) == \
        'HttpError:401:www.fotmob.com/api/data/teams'
    assert net.error_label(net.HttpError(None, 'https://www.fotmob.com/match/5795544', 'x')) == \
        'HttpError:conn:www.fotmob.com/match/{id}'
    assert net.error_label(net.HttpError(429, 'https://a.test/x', '', not_before=time.time() + 60, held=True)) == \
        'HttpError:held:a.test/x'
    assert net.error_label(ValueError('x')) == 'ValueError'
    assert len(net.error_label(net.HttpError(500, 'https://h.test/' + 'a' * 500))) <= len('HttpError:500:') + 80


def test_phase_page_get_goes_through_the_cap_and_retries_a_5xx_once(monkeypatch, tmp_path):
    seen = []

    def fake_page(sport, url, extract, **kw):
        seen.append(url)
        if len(seen) == 1:
            raise net.HttpError(503, url, '')
        return extract('<script id="__NEXT_DATA__">{"props":{"pageProps":{"general":{"matchId":7}}}}</script>')

    def phase(name, sport, catalogs, persist, directory, get, text):
        body = fm.match_details(get, 7)
        assert body['general']['matchId'] == 7
        with pytest.raises(StopIteration):
            fm.match_details(get, 8)                                 # the phase cap (2) counts the retry
        return {'errors': []}
    monkeypatch.setattr('sports.expansion_sources.get_page', fake_page)
    monkeypatch.setattr(phases, '_phase', phase)
    monkeypatch.setattr(phases, 'PHASES', {'soccer': (('fotmob', 2, 30),)})
    out = phases.run('soccer', {}, lambda *a: True, tmp_path, time.monotonic() + 60)
    assert out['fotmob']['requests'] == 2 and out['fotmob']['ok'] == 1 and len(seen) == 2


def test_phase_never_retries_a_401_and_labels_it(monkeypatch, tmp_path):
    seen = []

    def fake_page(sport, url, extract, **kw):
        seen.append(url)
        raise net.HttpError(401, url, '')

    def phase(name, sport, catalogs, persist, directory, get, text):
        fm.league(get, 47)
    monkeypatch.setattr('sports.expansion_sources.get_page', fake_page)
    monkeypatch.setattr(phases, '_phase', phase)
    monkeypatch.setattr(phases, 'PHASES', {'soccer': (('fotmob', 6, 30),)})
    out = phases.run('soccer', {}, lambda *a: True, tmp_path, time.monotonic() + 60)
    assert len(seen) == 1 and out['fotmob']['state'] == 'failed'
    assert out['fotmob']['errors'] == ['HttpError:401:www.fotmob.com/leagues/{id}/fixtures']


def test_get_page_keeps_only_the_extracted_slice_and_passes_the_page_cap_to_net(monkeypatch, tmp_path):
    from sports import expansion_sources as sources
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))

    class R:
        content = page('team_8650.html').encode('utf-8')
    sent = []
    monkeypatch.setattr(net, 'get', lambda url, **kw: sent.append(kw) or R())
    doc = sources.get_page('soccer', 'https://www.fotmob.com/teams/8650/squad',
                           lambda html: fm.extract_team(html, 8650), timeout=5, tries=1)
    assert doc['details']['id'] == 8650 and sent[0]['max_bytes'] == fm.PAGE_MAX_BYTES
    assert sent[0]['headers'] == {'Accept': 'text/html'}


# --- R7 review fixes (2026-12-04) ---------------------------------------------------------------------------------

def test_error_label_names_a_page_that_answered_but_could_not_be_read():
    assert net.error_label(net.PageError('https://www.fotmob.com/teams/8650/squad?x=1', 'no-data')) == \
        'PageError:no-data:www.fotmob.com/teams/{id}/squad'
    assert isinstance(net.PageError('https://a.test/', 'shape'), ValueError)   # every existing ValueError catch holds


@pytest.mark.parametrize('html,reason', [('<html>Just a moment...</html>', 'no-data'),
                                         ('<script id="__NEXT_DATA__">{bad</script>', 'bad-json'),
                                         ('<script id="__NEXT_DATA__">{"props":{"pageProps":{"details":{"id":48}}}}'
                                          '</script>', 'id-mismatch'),
                                         ('<script id="__NEXT_DATA__">{"props":{"pageProps":{"details":{"id":47}}}}'
                                          '</script>', 'no-fixtures')])
def test_a_200_page_that_cannot_be_read_is_labelled_with_its_reason_and_url_class(tmp_path, html, reason):
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({'older': '2026-11-17T00:00:00Z'}))
    errors = detail.collect_details({'eng.1': {'e': espn_match()}}, serve([], pages={'/leagues/47/fixtures': html}),
                                    lambda *a: None, tmp_path, recent={})
    assert errors == [f'PageError:{reason}:www.fotmob.com/leagues/{{id}}/fixtures']
    assert json.loads((tmp_path / 'detail-history-state.json').read_text()) == {'older': '2026-11-17T00:00:00Z'}


def test_get_page_over_the_cap_is_a_labelled_page_error(monkeypatch, tmp_path):
    from sports import expansion_sources as sources
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))

    def too_large(url, **kw):
        raise ValueError('response too large')
    monkeypatch.setattr(net, 'get', too_large)
    with pytest.raises(net.PageError) as e:
        sources.get_page('soccer', 'https://www.fotmob.com/leagues/47/fixtures', lambda html: html, timeout=5, tries=1)
    assert net.error_label(e.value) == 'PageError:too-large:www.fotmob.com/leagues/{id}/fixtures'


def _two_team_offers(tmp_path):
    """Spurs v Fulham (FotMob 8586 v 9879, on the league page): two Spurs players, then one Fulham player."""
    match = _offers_setup(tmp_path, [])
    match.update(start='2026-12-03T20:00:00Z')
    offers = [{'sport': 'soccer', 'platform': 'prizepicks', 'start': match['start'], 'teams': ['Tottenham', 'Fulham'],
               'team': team, 'player': n, 'stat': 'passes_attempted', 'scope': 'full_game',
               'competition_code': 'eng.1'}
              for team, n in (('Tottenham', 'Spurs One'), ('Tottenham', 'Spurs Two'), ('Fulham', 'Alisson Becker'))]
    (tmp_path / 'board.json').write_text(json.dumps({'offers': offers}), encoding='utf-8')
    return match


def test_squads_one_bad_team_page_skips_that_team_only(tmp_path):
    """A page of the wrong team (identity mismatch) is about that team: its other players are not asked again this
    pass (no repeat request), but the next team's players still get their FotMob lookup."""
    match = _two_team_offers(tmp_path)
    fulham = page('team_8650.html').replace('"team-8650"', '"team-9879"').replace('"id": 8650', '"id": 9879')
    roster = 'https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/teams/370/roster'
    calls = []
    out = squads.collect({'eng.1': {}}, serve(calls, pages={'/leagues/47/fixtures': 'league_47.html',
                                                             '/teams/8586/squad': 'team_8650.html',
                                                             '/teams/9879/squad': fulham},
                                              json_docs={roster: {'team': {'id': '370'}, 'athletes': []}}),
                         tmp_path, [match])
    assert calls == ['https://www.fotmob.com/leagues/47/fixtures', 'https://www.fotmob.com/teams/8586/squad',
                     'https://www.fotmob.com/teams/9879/squad', roster]
    assert out['errors'] == ['PageError:id-mismatch:www.fotmob.com/teams/{id}/squad']
    assert out['checked'] == 3 and out['linked'] == 1
    doc = json.loads((tmp_path / squads.PATH).read_text(encoding='utf-8'))
    assert list(doc['links']) == [squads.key('eng.1', FUL, 'Alisson Becker')]
    assert doc['links'][squads.key('eng.1', FUL, 'Alisson Becker')]['basis'] == 'fotmob_squad'
    assert doc['misses'] == {}                                       # the failed team is never cached as a miss


@pytest.mark.parametrize('failure', ['<html>Just a moment...</html>', 403, 429, 503, None])
def test_squads_an_outage_on_a_team_page_stops_fotmob_for_the_pass(tmp_path, failure):
    match = _two_team_offers(tmp_path)
    calls = []
    base = serve(calls, pages={'/leagues/47/fixtures': 'league_47.html', '/teams/8586/squad':
                               failure if isinstance(failure, str) else 'team_8650.html'})

    def get(url, params, timeout=10, page=None):
        if url.endswith('/teams/8586/squad') and not isinstance(failure, str):
            calls.append(url)
            raise net.HttpError(failure, url, '')
        return base(url, params, timeout, page)
    out = squads.collect({'eng.1': {}}, get, tmp_path, [match])
    assert calls == ['https://www.fotmob.com/leagues/47/fixtures', 'https://www.fotmob.com/teams/8586/squad']
    assert len(out['errors']) == 1 and out['linked'] == 0
    assert squads.fotmob_outage(net.HttpError(404, 'https://x.test/')) is False
    assert squads.fotmob_outage(net.PageError('https://x.test/', 'id-mismatch')) is False


def test_detail_stamps_this_competitions_finals_from_before_the_pages_season(tmp_path):
    """The league page lists the current season only (first fixture here moved to 2026-08-15): last season's due finals
    of the fetched competition cannot be on it and wait a day in the same run, instead of costing one run each, every
    day. Another competition's old final, and this competition's in-season unmatched final of another date, stay due."""
    m = espn_match()
    old = espn_match(event_id='soccer:espn:eng.1:2:2', start='2025-05-01T14:00:00Z')
    later = espn_match(event_id='soccer:espn:eng.1:3:3', start='2026-11-20T14:00:00Z')    # in season, not on the page
    other = dict(espn_match(event_id='soccer:espn:esp.1:9:9', start='2025-05-01T14:00:00Z'), competition='esp.1')
    season = page('league_47.html').replace('2026-12-05T12:30:00Z', '2026-08-15T12:30:00Z')
    calls, stored = [], []
    detail.collect_details({'eng.1': {'e': m, 'o': old, 'l': later}, 'esp.1': {'x': other}},
                           serve(calls, pages={'/leagues/47/fixtures': season, '/match/5795544': 'match_5795544.html'}),
                           lambda feed, comp: stored.extend(feed.records), tmp_path, recent={})
    assert calls == ['https://www.fotmob.com/leagues/47/fixtures', 'https://www.fotmob.com/match/5795544']
    state = json.loads((tmp_path / 'detail-history-state.json').read_text())
    assert m['event_id'] in state and old['event_id'] in state
    assert later['event_id'] not in state and other['event_id'] not in state
    assert {r.event_id for r in stored} == {m['event_id']}             # nothing stored for a match that was not read
    assert fm.first_fixture_day(fm.extract_league(season, 47)) == '2026-08-15'
    assert fm.first_fixture_day(fm.extract_league(page('league_47.html'), 47)) == '2026-12-03'
    assert fm.first_fixture_day({'leagues': [{'matches': [{'status': {}}]}]}) is None


def _two_leagues():
    m = espn_match()                                                             # eng.1, its page is served
    other = dict(espn_match(event_id='soccer:espn:esp.1:9:9', start='2026-12-04T20:00:00Z'), competition='esp.1')
    return m, other                                                              # esp.1 is newer: due[0]


@pytest.mark.parametrize('bad', [None, '<html><script id="__NEXT_DATA__">{"props":{"pageProps":{}}}</script></html>'])
def test_one_leagues_failing_page_never_holds_the_other_leagues_finals(tmp_path, bad):
    """Integration 2026-12-04: esp.1's page answers 404 (or a page without its fixtures) every pass; eng.1's final is
    still read in the same pass, and esp.1's final is never stamped (first again next pass)."""
    m, other = _two_leagues()
    calls, stored = [], []
    pages = {'/leagues/47/fixtures': 'league_47.html', '/match/5795544': 'match_5795544.html'}
    if bad:
        pages['/leagues/87/fixtures'] = bad
    errors = detail.collect_details({'eng.1': {'e': m}, 'esp.1': {'o': other}}, serve(calls, pages=pages),
                                    lambda feed, comp: stored.extend(feed.records), tmp_path, recent={})
    assert calls == ['https://www.fotmob.com/leagues/87/fixtures', 'https://www.fotmob.com/leagues/47/fixtures',
                     'https://www.fotmob.com/match/5795544']
    assert len(errors) == 1 and errors[0].endswith('www.fotmob.com/leagues/{id}/fixtures')
    assert stored and {r.event_id for r in stored} == {m['event_id']}
    state = json.loads((tmp_path / 'detail-history-state.json').read_text())
    assert m['event_id'] in state and other['event_id'] not in state


def test_a_fotmob_outage_on_the_first_league_page_still_stops_the_pass(tmp_path):
    m, other = _two_leagues()
    calls = []
    errors = detail.collect_details({'eng.1': {'e': m}, 'esp.1': {'o': other}}, serve(calls, fail=401),
                                    lambda *a: None, tmp_path, recent={})
    assert calls == ['https://www.fotmob.com/leagues/87/fixtures'] and errors == [
        'HttpError:401:www.fotmob.com/leagues/{id}/fixtures']
    assert json.loads((tmp_path / 'detail-history-state.json').read_text()) == {}


def test_league_page_tries_are_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(detail, 'LEAGUE_PAGE_TRIES', 1)
    m, other = _two_leagues()
    calls = []
    detail.collect_details({'eng.1': {'e': m}, 'esp.1': {'o': other}}, serve(calls), lambda *a: None, tmp_path,
                           recent={})
    assert calls == ['https://www.fotmob.com/leagues/87/fixtures']
