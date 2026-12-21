"""lines-holds-1204 (R9; SPORTS_PP_SHARED_HOLDS, default ON, rollback =0): the NBA / NFL PrizePicks read goes through the
shared request holds + cross-process pace the soccer / tennis jobs use, records its 429s as 'nba_nfl', waits out a hold /
429 pause that fits its 60 s budget, never re-sends into a 429 (at most one more read, after the Retry-After or the shared
60 s pause), and a held / failed read keeps the last stored lines (the ingest writes nothing for PrizePicks that cycle). Every transport here is a FAKE: no request leaves the test."""
import sqlite3
import time

import pytest

from sports import adapters, expansion_sources as sources, lines, net, worker

LG = {'pp': 7, 'key': 'nba'}
NFL = {'pp': 9, 'key': 'nfl'}


class R:
    def __init__(self, code, body=None, headers=None):
        self.status_code, self._b, self.headers, self.text = code, body, headers or {}, ''

    def json(self):
        return self._b


@pytest.fixture
def pp(tmp_path, monkeypatch):
    """A fake PrizePicks: `answers` is the queue of responses, `sent` the league ids of the requests that went out,
    `slept` every sleep asked for (nothing really sleeps)."""
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path / 'exp'))
    monkeypatch.setenv('SCOUT_SOCCER_ENABLED', '1')                     # the shared 429 log is on (as live)
    for k in ('SCOUT_SOCCER_PP_LEAGUES', 'SCOUT_PP_GAP_S', 'SPORTS_PP_SHARED_HOLDS'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(lines, '_PP_COOL', [0.0])
    monkeypatch.setattr(net, 'backoff', lambda attempt, **k: 0.25)
    monkeypatch.setattr(net, '_GAPS', {})
    monkeypatch.setattr(net, 'DEFAULT_GAP', 0)
    w = {'answers': [], 'sent': [], 'slept': [], 'on_sleep': None}
    clock = [time.time()]

    def fake_time():
        return clock[0]

    def fake_sleep(s):
        w['slept'].append(round(s, 2))
        clock[0] += max(0.0, s)
        if w['on_sleep']:
            w['on_sleep'](s)
    monkeypatch.setattr(time, 'time', fake_time)
    monkeypatch.setattr(time, 'sleep', fake_sleep)
    w['clock'] = clock

    class S:
        def get(self, url, params=None, **kw):
            w['sent'].append((params or {}).get('league_id'))
            return w['answers'].pop(0)
    monkeypatch.setattr(net, 'session', lambda: S())
    monkeypatch.setattr(net, 'get', lambda url, params=None, headers=None, timeout=30, tries=3, ok=(200,), max_bytes=None:
                        net._request(url, params, headers, timeout, tries, ok,
                                     lambda: net.session().get(url, params=params)))    # the real get (conftest: offline)
    return w


def events():
    return [(e['consumer'], e['n']) for e in sources.pp_events_since(0)]


def shared_hold():
    with sqlite3.connect(sources._path('soccer')) as con:
        con.execute('CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)')
        row = con.execute('SELECT until FROM holds WHERE host=?', (sources.PP_HOST,)).fetchone()
    return row[0] if row else None


def test_normal_path_one_request_per_league_same_answer_and_the_shared_pace(pp):
    pp['answers'] += [R(200, {'data': [1]}), R(200, {'data': [2]})]
    assert lines._fetch_pp(LG) == {'data': [1]}
    assert lines._fetch_pp(NFL) == {'data': [2]}
    assert pp['sent'] == [7, 9]                                  # one request each, nothing retried
    assert 3.0 in pp['slept']                                    # the second waited the shared 3 s PrizePicks pace
    assert events() == [] and shared_hold() is None              # no 429, nothing held, nothing logged


def set_shared_hold(until):
    with sqlite3.connect(sources._path('soccer')) as con:
        con.execute('CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)')
        con.execute('INSERT INTO holds VALUES (?, ?) ON CONFLICT(host) DO UPDATE SET until=excluded.until',
                    (sources.PP_HOST, until))


def test_a_429_without_retry_after_waits_the_shared_60s_pause_reads_once_more_then_stops(pp, monkeypatch):
    # reviewer finding 1: one more read once the 60 s pause has run out (before the fix: the cycle was given up);
    # before lines-holds-1204: 3 sends ~3 s / ~6 s apart into the 429
    pp['answers'] += [R(429), R(429), R(429)]
    with pytest.raises(net.HttpError) as e:
        lines._fetch_pp(LG)
    assert e.value.status == 429 and not e.value.held             # the real 429, never a made-up hold
    assert pp['sent'] == [7, 7]                                   # two sends at most, 60 s apart
    assert any(59 <= s <= 60.1 for s in pp['slept'])
    assert events() == [('nba_nfl', 1), ('nba_nfl', 1)]           # its own consumer, one 429 each
    assert shared_hold() is None                                  # no Retry-After: nothing written to the shared holds
    # reviewer finding 2: a NEW process (the next ingest-nfl job) honours that pause through the shared 429 log
    monkeypatch.setattr(net, '_HOLD', {})
    monkeypatch.setattr(lines, '_PP_COOL', [0.0])
    pp['slept'].clear()
    pp['answers'][:] = [R(200, {'ok': 1})]
    assert lines._fetch_pp(NFL) == {'ok': 1} and pp['sent'] == [7, 7, 9]
    assert any(59 <= s <= 60.1 for s in pp['slept'])              # waited the pause out first, then one send


def test_a_soccer_429_without_retry_after_pauses_the_nba_read_60s_and_writes_no_hold(pp):
    sources.record_429('soccer', 1)                               # soccer's own 429 (no Retry-After) just now
    pp['answers'] += [R(200, {'data': [9]})]
    assert lines._fetch_pp(LG) == {'data': [9]} and pp['sent'] == [7]
    assert any(59 <= s <= 60.1 for s in pp['slept'])
    assert shared_hold() is None and events() == [('soccer', 1)]  # soccer / tennis see nothing new


def test_a_short_shared_hold_is_waited_out_then_one_send(pp):
    set_shared_hold(pp['clock'][0] + 5)                           # reviewer finding 3: 5 s left - wait, do not skip
    pp['answers'] += [R(200, {'data': [10]})]
    assert lines._fetch_pp(LG) == {'data': [10]} and pp['sent'] == [7]
    assert any(4.9 <= s <= 5.1 for s in pp['slept']) and events() == []


def test_a_long_hold_written_during_the_pace_wait_is_honoured(pp):
    pp['answers'] += [R(200, {'data': [1]})]
    assert lines._fetch_pp(LG) == {'data': [1]}                   # takes the pace slot: the next read waits 3 s

    def soccer_sets_a_hold(s):
        if abs(s - 3.0) < 0.01:
            set_shared_hold(pp['clock'][0] + 300)
    pp['on_sleep'] = soccer_sets_a_hold
    with pytest.raises(net.HttpError) as e:                       # reviewer finding 4: re-read after the pace
        lines._fetch_pp(NFL)
    assert e.value.held and pp['sent'] == [7] and 3.0 in pp['slept']


def test_a_long_retry_after_becomes_the_shared_hold_soccer_honours_and_no_request_until_it_ends(pp, monkeypatch):
    pp['answers'] += [R(429, headers={'Retry-After': '120'})]
    with pytest.raises(net.HttpError) as e:
        lines._fetch_pp(LG)
    now = pp['clock'][0]
    assert e.value.status == 429 and 119 <= e.value.not_before - now <= 121
    assert pp['sent'] == [7] and events() == [('nba_nfl', 1)]
    assert shared_hold() == pytest.approx(e.value.not_before)    # in the shared store at once
    assert sources.held_until('soccer', 'https://partner-api.prizepicks.com/projections')   # the soccer job sees it
    monkeypatch.setattr(net, '_HOLD', {})                        # a new process (the next ingest-nfl job)
    with pytest.raises(net.HttpError) as e2:
        lines._fetch_pp(NFL)
    assert e2.value.held and pp['sent'] == [7]                   # held: nothing sent, no 429 logged
    assert events() == [('nba_nfl', 1)]
    pp['clock'][0] = e.value.not_before + 1
    pp['answers'][:] = [R(200, {'ok': 2})]
    assert lines._fetch_pp(NFL) == {'ok': 2} and pp['sent'] == [7, 9]


def test_a_hold_soccer_or_tennis_set_is_honoured_without_a_request_or_a_pace_slot(pp):
    with sqlite3.connect(sources._path('soccer')) as con:
        con.execute('CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)')
        con.execute('INSERT INTO holds VALUES (?, ?)', (sources.PP_HOST, pp['clock'][0] + 300))
    with pytest.raises(net.HttpError) as e:
        lines._fetch_pp(LG)
    assert e.value.held and pp['sent'] == [] and pp['slept'] == [] and events() == []


def test_a_short_explicit_retry_after_is_waited_out_in_full_once(pp):
    pp['answers'] += [R(429, headers={'Retry-After': '5'}), R(200, {'data': [3]})]
    assert lines._fetch_pp(LG) == {'data': [3]}
    assert pp['sent'] == [7, 7] and any(s >= 5 for s in pp['slept'])
    assert max(pp['slept']) < 10                                 # an explicit Retry-After governs: no 60 s pause
    pp['answers'] += [R(429, headers={'Retry-After': '5'}), R(429, headers={'Retry-After': '5'})]
    pp['clock'][0] += 10
    with pytest.raises(net.HttpError):                           # a second 429 in the same read: stop
        lines._fetch_pp(LG)
    assert pp['sent'] == [7, 7, 7, 7]


def test_5xx_and_dropped_connections_keep_their_retries(pp):
    pp['answers'] += [R(502), R(200, {'data': [4]})]
    assert lines._fetch_pp(LG) == {'data': [4]} and pp['sent'] == [7, 7]
    pp['answers'] += [R(500), R(500), R(500)]
    with pytest.raises(net.HttpError) as e:
        lines._fetch_pp(LG)
    assert e.value.status == 500 and pp['sent'] == [7, 7, 7, 7, 7]
    pp['answers'] += [R(404)]
    with pytest.raises(net.HttpError):
        lines._fetch_pp(LG)
    assert len(pp['sent']) == 6                                  # a 404 is not retried (as net.get)
    assert events() == []


def test_a_broken_holds_store_never_stops_or_changes_the_read(pp, monkeypatch, tmp_path):
    bad = tmp_path / 'exp'
    bad.mkdir(parents=True, exist_ok=True)
    (bad / 'request-holds.db').mkdir()                           # a directory where the db should be: sqlite fails
    pp['answers'] += [R(200, {'data': [5]})]
    assert lines._fetch_pp(LG) == {'data': [5]}

    def boom(sport):
        raise OSError('disk full')
    monkeypatch.setattr(sources, '_path', boom)
    pp['answers'] += [R(200, {'data': [6]})]
    assert lines._fetch_pp(LG) == {'data': [6]}
    monkeypatch.setattr(sources, 'record_429', lambda *a, **k: 1 / 0)
    pp['answers'] += [R(200, {'data': [7]})]
    assert lines._fetch_pp(LG) == {'data': [7]}


def test_rollback_is_the_read_before(pp, monkeypatch):
    # SPORTS_PP_SHARED_HOLDS=0 with the shared feed gate at its live default (ON, feeds-noblock-1221): the plain net read,
    # but a 429 with no Retry-After holds PrizePicks for the whole sports service - it is raised at once, never re-sent
    monkeypatch.setenv('SPORTS_PP_SHARED_HOLDS', '0')
    pp['answers'] += [R(429), R(200, {'data': [8]})]
    with pytest.raises(net.HttpError) as e:
        lines._fetch_pp(LG)
    assert e.value.status == 429 and not e.value.held            # the provider's own 429
    assert pp['sent'] == [7] and events() == [('nba_nfl', 1)]    # one send, reported afterwards
    with pytest.raises(net.HttpError) as e:                      # the next read inside the gate's 60 s hold
        lines._fetch_pp(LG)
    assert e.value.held and pp['sent'] == [7]                    # nothing sent into the hold
    assert 3.0 not in pp['slept']                                # no shared pace


def test_rollback_with_the_feed_gate_off_is_exactly_the_read_before(pp, monkeypatch):
    monkeypatch.setenv('SPORTS_PP_SHARED_HOLDS', '0')
    monkeypatch.setenv('FEEDGATE', '0')                          # feeds-noblock-1221 rollback: no gate at all
    pp['answers'] += [R(429), R(200, {'data': [8]})]
    assert lines._fetch_pp(LG) == {'data': [8]}
    assert pp['sent'] == [7, 7] and events() == [('nba_nfl', 1)]   # net's own retry, reported afterwards
    assert 3.0 not in pp['slept']                                # no shared pace


def test_a_held_read_keeps_the_last_lines_and_the_rest_of_the_cycle_runs(pp, monkeypatch):
    stored = []
    monkeypatch.setattr(worker, '_check_budget', lambda: None)
    monkeypatch.setattr(worker, 'build_resolver', lambda con, lg, at, out: None)
    monkeypatch.setattr(adapters, 'pp_offers', lambda body, lg, at, res: ('pp', body))
    monkeypatch.setattr(adapters, 'ud_offers', lambda body, lg, at, res: ('ud', body))
    monkeypatch.setattr(lines, '_fetch_ud', lambda lg: {'ud': 1})
    monkeypatch.setattr(worker, '_store_offers', lambda con, plat, league, batch, at, ok: stored.append(plat) or {'ok': 1})
    lines._PP_COOL[0] = pp['clock'][0] + 600                     # PrizePicks held this cycle (longer than the budget)
    out = worker.ingest_league(None, 'nba', sources=('pp', 'ud'))
    assert out['prizepicks']['ok'] is False and 'no request sent' in out['prizepicks']['error']
    assert stored == ['underdog'] and pp['sent'] == []           # no PrizePicks write = no 'removed', lines kept
    lines._PP_COOL[0] = 0.0
    pp['answers'] += [R(200, {'data': []})]
    out = worker.ingest_league(None, 'nba', sources=('pp', 'ud'))
    assert stored == ['underdog', 'prizepicks', 'underdog'] and out['prizepicks'] == {'ok': 1}


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_shared_pause_at_stream_dispatch(pp, monkeypatch, sport):
    # A simultaneous worker gets a 429 while this consumer waits for its slot.
    sources._held(sport, lines.PP_URL, lambda: None)
    pp["on_sleep"] = lambda _: sources.record_429("nba_nfl")
    with pytest.raises(net.HttpError) as exc:
        sources._held(sport, lines.PP_URL, lambda: pytest.fail("sent into shared pause"))
    assert exc.value.held and events() == [("nba_nfl", 1)]
    pp["clock"][0] += 61
    assert sources._held(sport, lines.PP_URL, lambda: 42) == 42


def test_soccer_stream_uses_common_headers_and_keeps_reader(pp, monkeypatch):
    sent=[]
    class Stream:
        def iter_content(self, size):
            yield b"one"
            yield b"two"
        def close(self):
            sent.append("closed")
    def stream(url, **kw):
        sent.append(kw)
        return Stream()
    monkeypatch.setattr(net,"get_stream",stream)
    assert sources.get_json("soccer",lines.PP_URL,reader=list,tries=1)==[b"one",b"two"]
    assert sent==[{"headers":lines.PP_HEADERS,"tries":1},"closed"]


def test_cross_consumer_throttle_releases_and_deferrals_do_not_burn_slots(pp):
    for consumer in ("new_sports_nhl", "tennis"):
        assert sources.record_429(consumer)
    pp["clock"][0] += 61
    send = lambda: pp["clock"][0]
    first = sources.pp_consumer_read("tennis", lines.PP_URL, send, budget=[0])
    for name in ("new_sports_cbb", "soccer"):
        with pytest.raises(net.HttpError) as exc:
            sources.pp_consumer_read(name, lines.PP_URL, send, budget=[0])
        assert exc.value.held and exc.value.not_before == first + 12
    assert len(events()) == 2
    pp["clock"][0] += 12
    assert sources.pp_consumer_read("soccer", lines.PP_URL, send) == first + 12
    assert sources.record_429("new_sports_cod", 2)
    pp["clock"][0] += 61
    early = sources.pp_consumer_read("nba_nfl", lines.PP_URL, send)
    assert sources.pp_consumer_read("nba_nfl", lines.PP_URL, send) == early + 20
    pp["clock"][0] += 601
    clear = sources.pp_consumer_read("tennis", lines.PP_URL, send)
    assert sources.pp_consumer_read("soccer", lines.PP_URL, send) == clear + 3


def test_longer_prizepicks_hold_still_wins_after_throttling(pp):
    sources.record_429("soccer", 4)
    net.hold(sources.PP_HOST, pp["clock"][0] + 180)
    with pytest.raises(net.HttpError) as exc:
        sources.pp_consumer_read("new_sports_cbb", lines.PP_URL, lambda: pytest.fail("early"), budget=[5])
    assert exc.value.held and exc.value.not_before == pp["clock"][0] + 180
