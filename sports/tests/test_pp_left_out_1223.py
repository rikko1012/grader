"""pp-left-out-1223 (owner 2026-12-23: "PrizePicks 100% has lines up" / "NHL"): a league the one PrizePicks list leaves out
is read on its own, inside the same send budget, and a league listed under a new number is followed by its exact name."""
import copy
import json
import sqlite3

import pytest

from sports import net, pp_slate as pp
from sports.new_sports import capture_health, offers, quotes
from sports.tests.test_combined_slate_1213 import NOW, chunks, prize


def others():
    """The one list with college basketball only: hockey is left out."""
    from sports.tests.test_combined_slate_1213 import FIX
    data = json.loads((FIX/'pp_cbb.json').read_text())
    data['meta'] = dict(current_page=1, total_pages=1)
    return data


class Feed:
    """A stand-in for PrizePicks: counts what is asked, answers the list or one league."""
    def __init__(self, full, one=None):
        self.full, self.one, self.asked, self.now = full, one, [], NOW

    def all(self, path):
        self.asked.append('list')
        return pp.save_stream(path, chunks(self.full), self.now)

    def league(self, path, league):
        self.asked.append(league)
        if isinstance(self.one, Exception):
            raise self.one
        return pp.save_stream(path, chunks(self.one), self.now, {league})

    def tick(self, root, at):
        self.now = at
        return quotes.combined(root, clock=lambda: at, reader=self.all, own_reader=self.league)


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(quotes, "record_quote_history", lambda *a, **k: {"state": "ok"})
    monkeypatch.setenv("SCOUT_NEW_SPORTS_OWN_READ", "1")


def underdog_lists(root, sport, at, rows=531):
    (root/sport).mkdir(parents=True, exist_ok=True)
    (root/sport/'underdog-quote-status.json').write_text(json.dumps(
        dict(status='captured', sport=sport, platform='underdog', received=rows, offers=rows, checked_at=at)))


def board(root, sport='nhl'):
    return json.loads((root/sport/'offers.json').read_text())


def test_hockey_left_out_of_the_list_is_read_on_its_own_and_stays_on_the_board(tmp_path):
    feed = Feed(others(), prize())
    underdog_lists(tmp_path, 'nhl', NOW)
    assert feed.tick(tmp_path, NOW)['status'] == 'captured'
    assert board(tmp_path)['offers'] == []                      # the list alone: nothing, as on Dec 23
    assert feed.tick(tmp_path, NOW+20)['status'] == 'paced'     # one send per 30 s, own reads included
    r = feed.tick(tmp_path, NOW+40)
    assert (r['status'], r['sport'], r['source']) == ('captured', 'nhl', 'own') and feed.asked == ['list', 8]
    rows = board(tmp_path)['offers']
    assert rows and rows == offers.prizepicks(prize(), 'nhl', board(tmp_path)['built_at'])['offers']
    # the next list is silent about hockey again: its own read is still in force
    assert feed.tick(tmp_path, NOW+125)['status'] == 'captured' and feed.asked == ['list', 8, 'list']
    assert board(tmp_path)['offers'] == rows
    health = {r['sport']: r for r in capture_health.status(tmp_path, env={'SCOUT_NEW_SPORTS_PRIZEPICKS': '1'}, now=NOW+126)
              if r['platform'] == 'prizepicks'}
    assert health['nhl']['state'] == 'fresh' and health['nhl']['source'] == 'own'
    # read again before the member's 300 s run out, and no sooner than 180 s
    assert feed.tick(tmp_path, NOW+200)['status'] == 'paced'
    assert feed.tick(tmp_path, NOW+221)['sport'] == 'nhl' and feed.asked == ['list', 8, 'list', 8]


def test_the_list_takes_over_again_when_it_has_the_league(tmp_path):
    feed = Feed(others(), prize())
    underdog_lists(tmp_path, 'nhl', NOW)
    feed.tick(tmp_path, NOW); feed.tick(tmp_path, NOW+40)
    feed.full = prize()
    feed.tick(tmp_path, NOW+125)
    assert board(tmp_path)['offers'] and json.loads((tmp_path/'nhl'/'quote-status.json').read_text())['source'] == 'combined'
    assert feed.tick(tmp_path, NOW+230)['status'] == 'paced' and feed.asked == ['list', 8, 'list']


def test_nothing_is_asked_for_a_league_no_other_app_lists_or_with_the_switch_off(tmp_path, monkeypatch):
    feed = Feed(others(), prize())
    feed.tick(tmp_path, NOW)
    assert feed.tick(tmp_path, NOW+40)['status'] == 'paced' and feed.asked == ['list']
    monkeypatch.setenv("SCOUT_NEW_SPORTS_OWN_READ", "0")
    underdog_lists(tmp_path, 'nhl', NOW)
    feed.tick(tmp_path, NOW+125)
    assert feed.tick(tmp_path, NOW+165)['status'] == 'paced' and feed.asked == ['list', 'list']


def test_an_empty_own_read_waits_15_minutes_and_a_refused_one_keeps_the_last_lines_for_their_300_s(tmp_path):
    empty = {**prize(), 'data': [], 'included': []}
    feed = Feed(others(), empty)
    underdog_lists(tmp_path, 'nhl', NOW)
    feed.tick(tmp_path, NOW)
    assert feed.tick(tmp_path, NOW+40)['status'] == 'retry_scheduled'
    for at in range(80, 900, 40):
        feed.tick(tmp_path, NOW+at)
    assert feed.asked.count(8) == 1
    underdog_lists(tmp_path, 'nhl', NOW+960)
    feed.one = prize()
    while feed.asked.count(8) < 2:
        at += 40; feed.tick(tmp_path, NOW+at); assert at < 1200
    lines, got = board(tmp_path)['offers'], at
    assert lines
    feed.one = net.HttpError(429, 'https://example.org', not_before=NOW+got+2000)
    for at in range(got+40, got+280, 20):
        feed.tick(tmp_path, NOW+at)
    assert feed.asked.count(8) == 3 and board(tmp_path)['offers'] == lines      # refused once, not asked again
    for at in range(got+300, got+460, 20):
        feed.tick(tmp_path, NOW+at)
    assert feed.asked.count(8) == 3 and board(tmp_path)['offers'] == []         # past 300 s nothing old is shown


def test_the_send_budget_is_never_passed(tmp_path):
    feed = Feed(others(), prize())
    for s in ('nhl', 'valorant', 'cod', 'mlb', 'wnba', 'cfb'):
        underdog_lists(tmp_path, s, NOW)
    for at in range(0, 1800, 20):
        for s in ('nhl', 'valorant', 'cod', 'mlb', 'wnba', 'cfb'):
            underdog_lists(tmp_path, s, NOW+at)
        feed.tick(tmp_path, NOW+at)
    own = [a for a in feed.asked if a != 'list']
    assert len(feed.asked) <= quotes.SEND_CAP and 0 < len(own) <= quotes.OWN_CAP
    assert feed.asked.count('list') >= 11                       # the list itself keeps its rhythm
    with sqlite3.connect(tmp_path/'quote-jobs.db') as con:
        assert con.execute('SELECT count(*) FROM sends').fetchone()[0] <= quotes.SEND_CAP


def test_every_league_in_the_list_is_named_and_a_moved_one_is_followed(tmp_path):
    new = json.loads(json.dumps(prize()).replace('"id": "8"', '"id": "1234"').replace('"league_id": 8', '"league_id": 1234'))
    assert any(x['type'] == 'league' and x['id'] == '1234' for x in new['included'])
    f = tmp_path/pp.FILE
    head = pp.save_stream(f, chunks(merged(others(), new)), NOW)
    assert head['listed']['1234'][0] == 'NHL' and head['listed']['20'][0] == 'CBB'
    assert pp.moved(head) == {'nhl': 1234} and pp.listed_now(f)['moved'] == {'nhl': 1234}
    head = pp.save_stream(f, chunks(merged(others(), new)), NOW+120)
    assert head['counts']['1234'] == len(new['data'])
    feed = Feed(merged(others(), new))
    feed.tick(tmp_path, NOW+240)
    got = board(tmp_path)
    assert len(got['offers']) == len(offers.prizepicks(prize(), 'nhl', got['built_at'])['offers']) > 0
    assert {o['offer_id'] for o in got['offers']} <= {p['id'] for p in new['data']}


def merged(a, b):
    out = copy.deepcopy(a)
    have = {(x['type'], x['id']) for x in out['included']}
    out['data'] += b['data']
    out['included'] += [x for x in b['included'] if (x['type'], x['id']) not in have]
    return out


def test_the_header_stays_readable_with_many_long_names(tmp_path):
    body = prize()
    base = body['data'][0]
    for i in range(300):
        row = copy.deepcopy(base); row['id'] = f'x{i}'; row['relationships']['league']['data']['id'] = str(5000+i)
        body['data'].append(row)
        body['included'].append({'type': 'league', 'id': str(5000+i), 'attributes': {'name': '\u00e9"\\' * 30 + 'LEAGUE NAME ' * 5}})
    f = tmp_path/pp.FILE
    pp.save_stream(f, chunks(body), NOW)
    with pp.Current(f, NOW+1) as snap:
        assert len(snap.header['listed']) == pp.LISTED_MAX and snap.league(8)['data']


def test_off_unless_turned_on(tmp_path, monkeypatch):
    """Dec 23, 2026: the list was right (PrizePicks had no hockey until 08:13Z), so no extra page is asked for."""
    monkeypatch.delenv("SCOUT_NEW_SPORTS_OWN_READ")
    feed = Feed(others(), prize())
    underdog_lists(tmp_path, 'nhl', NOW)
    for i in range(6):
        feed.tick(tmp_path, NOW + 130 * i)
    assert feed.asked and set(feed.asked) == {'list'}
