"""lc-3 (owner 2026-11-29, item 2): event-status eligibility of the soccer / tennis usual line, and (item 5) the closing
comparison's own record. A prior closing counts only when its event has a definite final status at the stored start and the
player was not voided as did-not-play; everything else does not count, with a reason code (fail closed). Closings rows are
never changed; statuses are their own append-only record. Every name / number is a TEST FIXTURE."""
import json
import sqlite3
import time

import pytest

from sports import expansion_line_usual as X, expansion_research as research, store
from sports.contracts import Event, SourceId

COMP = 'eng.1'
PID = 'soccer:player:fotmob:1'


def eid(n):
    return f'soccer:espn:{COMP}:{n}:{n}'


def start_of(i):
    return f'2026-11-{2 * i:02d}T15:00:00Z'


def put_event(root, n, status, start, known=None):
    known = known or start[:10] + 'T20:00:00Z'                  # the result is known the evening of the match
    path = root / COMP / 'canonical.db'
    con = store.connect(path)
    try:
        r = store.put_many(con, [Event(eid(n), 'soccer', 2026, 'unknown', None, None, start, 'espn', status=status,
                                       source_ids=(SourceId('espn', str(n)),), observed_at=known, known_at=known)])
        assert r['invalid'] == 0
    finally:
        con.close()


def catalog(root, rows):
    (root / COMP).mkdir(parents=True, exist_ok=True)
    (root / COMP / 'matches.json').write_text(json.dumps({eid(n): {'event_id': eid(n), 'source_status': s} for n, s in rows.items()}),
                                              encoding='utf-8')


def offer(n, line, observed, start=None):
    return {'sport': 'soccer', 'platform': 'prizepicks', 'event_id': f'soccer:pp:{n}', 'player_id': 'soccer:pp:3',
            'stat': 'shots', 'scope': 'full_game', 'line': line, 'variant': 'standard', 'start': start or start_of(n),
            'observed_at': observed, 'sides': {'over': {}, 'under': {}}}       # lc-6: a board offer lists its sides


def entry(n):
    return {'identity': {'competition': COMP, 'event_id': eid(n), 'player_id': PID}, 'games': []}


def closing(root, n, line, start=None):
    o = offer(n, line, f'{(start or start_of(n))[:10]}T10:00:00Z', start)
    X.annotate('soccer', [o], {research.key(o): entry(n)}, research.key, root, now=f'{(start or start_of(n))[:10]}T11:00:00Z')


def tonight(root, line=4.5, now='2026-11-24T09:00:00Z'):
    o = offer(9, line, '2026-11-24T08:00:00Z', start='2026-11-25T15:00:00Z')
    blocks, st = X.annotate('soccer', [o], {research.key(o): entry(9)}, research.key, root, now=now)
    return blocks.get(research.key(o)), st


def five_priors(root):
    for i, line in enumerate((2.5, 2.5, 2.5, 3.5, 3.5), 1):
        closing(root, i, line)


# ------------------------------------------------------------------------------------------------ the exact rules (pure)

@pytest.mark.parametrize('state,raw,sport,want', [
    ('final', 'STATUS_FULL_TIME', 'soccer', 'final'),
    ('final', None, 'tennis', 'final'),
    ('scheduled', None, 'soccer', 'not_final'),
    ('in_progress', None, 'tennis', 'not_final'),
    ('unknown', 'STATUS_POSTPONED', 'soccer', 'postponed'),
    ('unknown', 'STATUS_CANCELED', 'soccer', 'cancelled'),
    ('unknown', 'STATUS_ABANDONED', 'soccer', 'abandoned'),
    ('unknown', 'STATUS_SUSPENDED', 'tennis', 'suspended'),
    ('unknown', 'STATUS_RETIRED', 'tennis', 'retired'),
    ('unknown', 'STATUS_WALKOVER', 'tennis', 'walkover'),
    ('unknown', 'STATUS_DEFAULT', 'tennis', 'defaulted'),
    ('unknown', 'STATUS_FORFEIT', 'soccer', 'forfeit'),
    ('unknown', 'STATUS_FINAL_AET', 'soccer', 'final'),       # played: extra time
    ('unknown', 'STATUS_FINAL_PEN', 'soccer', 'final'),       # played: penalties
    ('unknown', 'STATUS_FINAL_AET', 'tennis', 'abnormal'),    # not a tennis status: never counted
    ('unknown', 'STATUS_FINAL', 'tennis', 'abnormal'),        # final name + a retired / walkover note = ESPN's "unknown"
    ('unknown', None, 'soccer', 'abnormal'),
    ('postponed', None, 'soccer', 'postponed'),
    ('cancelled', None, 'soccer', 'cancelled'),
])
def test_status_of_maps_every_source_state(state, raw, sport, want):
    assert X.status_of(state, raw, sport)[0] == want


def test_eligible_rules_exactly():
    row = {'start': '2026-11-02T15:00:00Z'}
    fin = {'status': 'final', 'start': '2026-11-02T15:00:00Z'}
    assert X.eligible(row, fin) is None
    assert X.eligible(row, None) == 'no_status_source'
    for st in ('not_final', 'postponed', 'cancelled', 'abandoned', 'retired', 'walkover', 'no_record', 'abnormal'):
        assert X.eligible(row, {'status': st, 'start': fin['start']}) == st
    assert X.eligible(row, {'status': 'something_new', 'start': fin['start']}) == 'abnormal'
    assert X.eligible(row, dict(fin, start='2026-11-02T17:00:00Z')) is None              # 2 h: the same date
    assert X.eligible(row, dict(fin, start='2026-11-02T17:00:01Z')) == 'start_moved'     # postponed, played later
    assert X.eligible(row, dict(fin, start=None)) == 'start_unknown'
    assert X.eligible({'start': None}, fin) == 'start_unknown'
    assert X.eligible(row, fin, 'did_not_play') == 'player_did_not_play'
    assert X.eligible(row, fin, 'played') is None


# ------------------------------------------------------------------------------------------------ against real stores

def test_only_definite_finals_count_and_originals_are_kept(tmp_path):
    five_priors(tmp_path)
    before = sqlite3.connect(tmp_path / X.DB_NAME).execute('SELECT * FROM closings ORDER BY id').fetchall()
    put_event(tmp_path, 1, 'final', start_of(1))
    put_event(tmp_path, 2, 'final', start_of(2))
    put_event(tmp_path, 3, 'unknown', start_of(3))          # matches.json: extra time -> played, counts
    put_event(tmp_path, 4, 'unknown', start_of(4))          # matches.json: postponed -> never counts
    put_event(tmp_path, 5, 'final', '2026-11-12T15:00:00Z')  # played two days after the priced date -> start_moved
    catalog(tmp_path, {3: 'STATUS_FINAL_AET', 4: 'STATUS_POSTPONED'})
    b, st = tonight(tmp_path)
    assert b['n'] == 3 and b['usual'] == 2.5                    # events 1, 2, 3 only
    cov = st['coverage']
    assert cov['ineligible_events'] == {'postponed': 1, 'start_moved': 1}
    assert sum(cov[k] for k in X.COVERAGE) == cov['seen']         # the line buckets still sum to seen
    con = sqlite3.connect(tmp_path / X.DB_NAME)
    assert con.execute('SELECT * FROM closings WHERE event != ? ORDER BY id', (eid(9),)).fetchall() == before   # untouched
    rows = {r[0]: r[1:] for r in con.execute("SELECT event, status, detail, source FROM eligibility WHERE player = ''")}
    assert rows[eid(3)] == ('final', 'STATUS_FINAL_AET', 'canonical.db:espn')
    assert rows[eid(4)] == ('postponed', 'STATUS_POSTPONED', 'canonical.db:espn')
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE eligibility SET status = 'final'")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute('DELETE FROM eligibility')
    con.close()


def test_no_status_source_means_the_closing_does_not_count(tmp_path):
    five_priors(tmp_path)                                       # no competition store at all
    b, st = tonight(tmp_path)
    assert b is None and st['coverage']['ineligible_events'] == {'no_record': 5}
    assert st['coverage']['no_history_source'] == 1             # every prior excluded: no history source for this line


def test_cancelled_not_final_and_retired_events_never_count(tmp_path):
    five_priors(tmp_path)
    for n, state in ((1, 'final'), (2, 'final'), (3, 'scheduled'), (4, 'unknown'), (5, 'unknown')):
        put_event(tmp_path, n, state, start_of(n))
    catalog(tmp_path, {4: 'STATUS_CANCELED', 5: 'STATUS_ABANDONED'})
    b, st = tonight(tmp_path)
    assert b is None
    assert st['coverage']['ineligible_events'] == {'abandoned': 1, 'cancelled': 1, 'not_final': 1}
    assert st['coverage']['fewer_than_3_events'] == 1


def test_a_correction_is_appended_and_the_latest_status_wins(tmp_path, monkeypatch):
    five_priors(tmp_path)
    for n in range(1, 6):
        put_event(tmp_path, n, 'final', start_of(n))
    b, _ = tonight(tmp_path, now='2026-11-11T09:00:00Z')
    assert b['n'] == 5
    put_event(tmp_path, 5, 'unknown', start_of(5), known='2026-11-11T09:01:00Z')    # the provider corrects 5 to cancelled
    catalog(tmp_path, {5: 'STATUS_CANCELED'})
    b, st = tonight(tmp_path, now='2026-11-11T09:05:00Z')                         # inside RECHECK_DAYS: re-read
    assert b['n'] == 4 and st['coverage']['ineligible_events'] == {'cancelled': 1}
    con = sqlite3.connect(tmp_path / X.DB_NAME)
    assert [r[0] for r in con.execute('SELECT status FROM eligibility WHERE event = ? ORDER BY id', (eid(5),))] == ['final', 'cancelled']
    con.close()


def test_an_old_final_is_not_re_read_but_keeps_counting(tmp_path, monkeypatch):
    five_priors(tmp_path)
    for n in range(1, 6):
        put_event(tmp_path, n, 'final', start_of(n))
    tonight(tmp_path, now='2026-11-11T09:00:00Z')
    asked = []
    real = X.read_status
    monkeypatch.setattr(X, 'read_status', lambda d, s, evs, now, dl: asked.extend(evs) or real(d, s, evs, now, dl))
    (tmp_path / COMP / 'canonical.db').unlink()                 # the store is gone: stored finals still count
    b, st = tonight(tmp_path, now='2026-11-15T09:00:00Z')
    assert b['n'] == 5
    assert asked == [eid(n) for n in (4, 5)]                    # only finals inside RECHECK_DAYS are re-read (starts >= 11-08)
    asked.clear()
    b, st = tonight(tmp_path, now='2026-11-24T09:00:00Z')
    assert b['n'] == 5 and asked == []


def forecasts_db(root, reviews):
    c = sqlite3.connect(root / 'forecasts.db')
    c.execute('CREATE TABLE forecasts(id TEXT PRIMARY KEY, offer_key TEXT, competition TEXT, event_id TEXT, start TEXT, payload TEXT)')
    c.execute('CREATE TABLE reviews(id TEXT PRIMARY KEY, forecast_id TEXT, made_at TEXT, payload TEXT)')
    c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', ('f2', 'k', COMP, eid(2), start_of(2),
                                                             json.dumps({'identity': {'player_id': PID, 'event_id': eid(2)}})))
    for i, rv in enumerate(reviews):
        c.execute('INSERT INTO reviews VALUES (?,?,?,?)', (f'r{i}', 'f2', 'x', json.dumps(rv)))
    c.commit()
    c.close()


def add_review(root, rid, rv):
    c = sqlite3.connect(root / 'forecasts.db')
    c.execute('INSERT INTO reviews VALUES (?,?,?,?)', (rid, 'f2', 'x', json.dumps(rv)))
    c.commit()
    c.close()


def test_a_did_not_play_void_excludes_the_player_until_a_later_review_supersedes_it(tmp_path):
    five_priors(tmp_path)
    for n in range(1, 6):
        put_event(tmp_path, n, 'final', start_of(n))
    forecasts_db(tmp_path, [{'actual': None, 'participation': ['did_not_play']}])
    b, st = tonight(tmp_path, now='2026-11-11T09:00:00Z')                  # event 2 (11-04) inside RECHECK_DAYS
    assert b['n'] == 4 and st['coverage']['ineligible_events'] == {'player_did_not_play': 1}
    add_review(tmp_path, 'r9', {'actual': None, 'outcome': None, 'participation': ['played_unsettled']})
    b, st = tonight(tmp_path, now='2026-11-24T09:05:00Z')                  # outside it: a stored void is still re-read
    assert b['n'] == 5 and st['coverage']['ineligible_events'] == {}
    con = sqlite3.connect(tmp_path / X.DB_NAME)
    assert [r[0] for r in con.execute('SELECT status FROM eligibility WHERE player = ? ORDER BY id', (PID,))] == [
        'did_not_play', 'played']
    con.close()


def test_participation_latest_review_wins_and_a_numeric_actual_means_played(tmp_path):
    forecasts_db(tmp_path, [{'actual': 3, 'outcome': 'over'}, {'actual': None, 'participation': ['did_not_play']}])
    got = X.read_participation(tmp_path, {(eid(2), PID)}, time.monotonic() + 5)
    assert got == {(eid(2), PID): 'did_not_play'}                  # the last-inserted review is the answer
    add_review(tmp_path, 'r9', {'actual': 2, 'outcome': 'under'})
    assert X.read_participation(tmp_path, {(eid(2), PID)}, time.monotonic() + 5) == {(eid(2), PID): 'played'}
    assert X.read_participation(tmp_path, {(eid(3), PID)}, time.monotonic() + 5) == {}      # no review: no answer


def test_eligibility_reads_stay_inside_their_budget(tmp_path, monkeypatch):
    five_priors(tmp_path)
    for n in range(1, 6):
        put_event(tmp_path, n, 'final', start_of(n))

    def slow(d, s, evs, now, deadline):
        assert deadline - time.monotonic() <= X.ELIG_BUDGET_S + 0.01
        return {}                                               # nothing read in time: nothing recorded, nothing counts
    monkeypatch.setattr(X, 'read_status', slow)
    b, st = tonight(tmp_path)
    # events 1-4 were recorded "no_record" by the setup passes (no store yet); event 5 has no record at all
    assert b is None and st['coverage']['ineligible_events'] == {'no_record': 4, 'no_status_source': 1}


# ------------------------------------------------------------------------------------------------ item 5: separate records

def test_report_keeps_the_two_comparisons_apart_with_their_own_records(tmp_path):
    five_priors(tmp_path)
    for n in range(1, 6):
        put_event(tmp_path, n, 'final', start_of(n))
    tonight(tmp_path)
    con = X.connect(tmp_path)
    X.maybe_report(con, tmp_path, 'soccer', '2026-11-24T09:10:00Z', force=True)
    con.close()
    rep = X.read_report(tmp_path, 'soccer')
    c = rep['comparisons']
    assert c['usual_line']['label'] == "current line versus prior games' closing lines"
    assert c['closing_comparison']['label'] == "this pick's original line versus this event's closing line"
    assert c['usual_line']['record'].startswith('side') and c['closing_comparison']['record'].startswith('closing_compare')
    assert rep['summary']['kind'] == 'usual_line' and rep['summary']['compares'] == c['usual_line']['label']
    cc = rep['closing_comparison']
    assert cc['kind'] == 'closing_comparison' and cc['compares'] == c['closing_comparison']['label']
    assert cc['compared_at'] == '2026-11-24T09:10:00Z'
    assert rep['eligibility']['by_status'] == {'final': 5} and rep['eligibility']['events'] == 5


def test_closing_compare_rows_are_append_on_change_and_separate_from_side(tmp_path):
    con = X.connect(tmp_path)
    r = {'key': 'prizepicks|p|shots|full_game', 'event': 'e', 'line_at_grade': 2.5, 'forecast_id': 'f1', 'side': 'over',
         'variant': 'standard', 'graded_at': '2026-11-24T09:00:00Z', 'start': '2026-11-25T15:00:00Z', 'status': 'available',
         'reason': None, 'closing': 3.5, 'closing_seen': '2026-11-25T14:00:00Z', 'last_seen': '2026-11-25T14:50:00Z',
         'movement': 1.0, 'toward_side': 1.0, 'event_status': 'final'}
    assert X.compare_write(con, 'soccer', [r], '2026-11-26T00:00:00Z') == 1
    assert X.compare_write(con, 'soccer', [r], '2026-11-26T00:05:00Z') == 0          # unchanged: no row
    assert X.compare_write(con, 'soccer', [dict(r, event_status='cancelled')], '2026-11-26T00:10:00Z') == 1
    rows = con.execute('SELECT event_status, graded_at, closing_seen, compared_at FROM closing_compare ORDER BY id').fetchall()
    assert rows == [('final', '2026-11-24T09:00:00Z', '2026-11-25T14:00:00Z', '2026-11-26T00:00:00Z'),
                    ('cancelled', '2026-11-24T09:00:00Z', '2026-11-25T14:00:00Z', '2026-11-26T00:10:00Z')]
    assert con.execute('SELECT COUNT(*) FROM side').fetchone()[0] == 0
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE closing_compare SET status = 'x'")
    con.close()
