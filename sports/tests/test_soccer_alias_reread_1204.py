"""fx1204-soccer (a): the fm-team-1204 aliases (FotMob 9866 'Deportivo Alavés' etc.) only joined a club's FotMob rows when
the daily rotation re-read each final it had skipped, so a final stamped shortly before the alias shipped waited up to
24 h (live 2026-12-04 15:25Z: Angel Perez, Alavés, still 'No player games' before Espanyol v Alavés 20:00Z).
SOCCER_FM_TEAM_REREAD (default on) re-reads each final of an aliased club once, queued with the never-read finals; 0 =
the previous rotation exactly. Fixture: Barcelona 6-1 Alavés, 2026-10-31 20:00Z (ESPN 401882822 / FotMob 5868115); the
player id below is a test id."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from sports import expansion_soccer_detail as detail

PEREZ = 'soccer:player:espn:test-perez'


def team(tid, name, short, abbr):
    return {'id': 'soccer:team:espn:' + tid, 'name': name, 'short_name': short, 'abbreviation': abbr}


BARCA = team('83', 'Barcelona', 'Barcelona', 'BAR')
ALAVES = team('96', 'Alavés', 'Alavés', 'ALA')
OSASUNA = team('97', 'Osasuna', 'Osasuna', 'OSA')
GETAFE = team('2922', 'Getafe', 'Getafe', 'GET')


def espn_match(eid='401882822', home=BARCA, away=ALAVES, start='2026-10-31T20:00:00Z', score=(6.0, 1.0)):
    return {'event_id': f'soccer:espn:esp.1:{eid}:{eid}', 'competition': 'esp.1', 'start': start, 'status': 'final',
            'scores': {home['id']: score[0], away['id']: score[1]}, 'participants': [dict(home), dict(away)],
            'players': [{'id': PEREZ, 'name': 'Ángel Pérez', 'team_id': away['id']}]}


def fm_row(mid=5868115, home=(8634, 'Barcelona'), away=(9866, 'Deportivo Alavés'), start='2026-10-31T20:00:00Z'):
    return {'id': mid, 'home': {'id': home[0], 'name': home[1]}, 'away': {'id': away[0], 'name': away[1]},
            'status': {'utcTime': start}}


def fm_detail(mid=5868115, home=(8634, 'Barcelona', 6), away=(9866, 'Deportivo Alavés', 1), start='2026-10-31T20:00:00Z'):
    status = {'utcTime': start, 'finished': True, 'reason': {'longKey': 'finished'}}
    values = {'minutes_played': {'value': 90}, 'dribbles_succeeded': {'value': 2, 'total': 4},
              'chances_created': {'value': 1}}
    return {'general': {'matchId': mid, 'leagueId': 87, 'parentLeagueId': 87, 'finished': True},
            'header': {'status': status, 'teams': [{'id': home[0], 'name': home[1], 'score': home[2]},
                                                   {'id': away[0], 'name': away[1], 'score': away[2]}]},
            'content': {'playerStats': {'1': {'id': 1, 'name': 'Ángel Pérez', 'teamId': away[0],
                                              'stats': [{'stats': {k: {'key': k, 'stat': v} for k, v in values.items()}}]}}}}


def stamp(hours_ago):
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime('%Y-%m-%dT%H:%M:%SZ')


def run(tmp_path, matches, rows, details, stored=None):
    calls = []

    def get(url, params, page=None):
        calls.append(url)
        if '/match/' in url:
            return details[url.rstrip('/').split('/')[-1]] if url.rstrip('/').split('/')[-1] in details else \
                next(iter(details.values()))
        return {'leagues': [{'ccode': 'ESP', 'name': 'LaLiga', 'primaryId': 87, 'matches': rows}]}
    out = [] if stored is None else stored
    errors = detail.collect_details({'esp.1': {m['event_id']: m for m in matches}}, get,
                                    lambda feed, comp: out.extend(feed.records), tmp_path)
    return errors, calls, out


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.delenv('SOCCER_FM_TEAM_REREAD', raising=False)
    monkeypatch.delenv('SOCCER_FM_LINK_1203', raising=False)


def test_flag_defaults_on_and_zero_rolls_back(monkeypatch):
    m = espn_match()
    assert detail.alias_reread_on() and detail.alias_match(m)
    monkeypatch.setenv('SOCCER_FM_TEAM_REREAD', '0')
    assert not detail.alias_reread_on() and not detail.alias_match(m)


def test_alias_teams_are_the_verified_espn_ids():
    assert detail.ALIAS_REREAD_TEAMS == {'soccer:team:espn:' + t for t in ('96', '90', '132', '2950', '127', '122')}
    assert 'soccer:team:espn:3458' not in detail.ALIAS_REREAD_TEAMS      # Bragantino keeps its own identity repair


def test_recently_stamped_alaves_final_is_reread_once_and_joins_fotmob(tmp_path):
    match = espn_match()
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({match['event_id']: stamp(1)}))
    errors, calls, stored = run(tmp_path, [match], [fm_row()], {'5868115': fm_detail()})
    assert errors == [] and len(calls) == 2
    assert {(r.participant_id, r.stat, r.value) for r in stored} >= {(PEREZ, 'minutes', 90), (PEREZ, 'attempted_dribbles', 4),
                                                                   (PEREZ, 'chances_created', 1)}
    marks = json.loads((tmp_path / detail.ALIAS_RECHECKS).read_text())
    assert marks == {match['event_id']: detail.ALIAS_REREAD}
    # done once: inside the next 24 h it is not requested again
    _, calls2, stored2 = run(tmp_path, [match], [fm_row()], {'5868115': fm_detail()})
    assert calls2 == [] and stored2 == []


def test_flag_off_keeps_the_daily_rotation_exactly(tmp_path, monkeypatch):
    monkeypatch.setenv('SOCCER_FM_TEAM_REREAD', '0')
    match = espn_match()
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({match['event_id']: stamp(1)}))
    errors, calls, stored = run(tmp_path, [match], [fm_row()], {'5868115': fm_detail()})
    assert errors == [] and calls == [] and stored == []
    assert not (tmp_path / detail.ALIAS_RECHECKS).exists()
    # ... and the existing 24 h rotation still re-reads it (the fm-team-1204 behaviour)
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({match['event_id']: stamp(25)}))
    _, calls, stored = run(tmp_path, [match], [fm_row()], {'5868115': fm_detail()})
    assert len(calls) == 2 and stored


def test_unaliased_club_with_a_fresh_stamp_is_not_reread(tmp_path):
    match = espn_match(eid='401882900', home=GETAFE, away=OSASUNA, score=(1.0, 0.0))
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({match['event_id']: stamp(1)}))
    row = fm_row(5868200, (8305, 'Getafe'), (8371, 'Osasuna'))
    _, calls, stored = run(tmp_path, [match], [row], {'5868200': fm_detail(5868200, (8305, 'Getafe', 1), (8371, 'Osasuna', 0))})
    assert calls == [] and stored == []


def test_unmatched_alias_reread_waits_a_day_like_identity_repairs(tmp_path):
    match = espn_match()
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({match['event_id']: stamp(1)}))
    for _ in range(2):
        _, calls, stored = run(tmp_path, [match], [], {})
        assert stored == []
    marks = json.loads((tmp_path / detail.ALIAS_RECHECKS).read_text())
    assert marks[match['event_id']]['version'] == detail.ALIAS_REREAD
    _, calls, _ = run(tmp_path, [match], [], {})
    assert calls == []                                    # inside the day: no league page read for it at all


def test_owed_reread_queues_with_never_read_finals_newest_first_after_identity_repairs(tmp_path):
    """Order only: a never-read newer final first, then the owed alias final; a fresh-stamped non-alias final never."""
    new = espn_match(eid='401882990', home=GETAFE, away=OSASUNA, start='2026-11-30T20:00:00Z', score=(1.0, 0.0))
    fresh = espn_match(eid='401882991', home=OSASUNA, away=GETAFE, start='2026-11-20T20:00:00Z', score=(0.0, 0.0))
    alias = espn_match()
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({alias['event_id']: stamp(1), fresh['event_id']: stamp(1)}))
    rows = [fm_row(5868115), fm_row(5868990, (8305, 'Getafe'), (8371, 'Osasuna'), '2026-11-30T20:00:00Z'),
            fm_row(5868991, (8371, 'Osasuna'), (8305, 'Getafe'), '2026-11-20T20:00:00Z')]
    details = {'5868115': fm_detail(), '5868990': fm_detail(5868990, (8305, 'Getafe', 1), (8371, 'Osasuna', 0),
                                                          '2026-11-30T20:00:00Z'),
               '5868991': fm_detail(5868991, (8371, 'Osasuna', 0), (8305, 'Getafe', 0), '2026-11-20T20:00:00Z')}
    _, calls, _ = run(tmp_path, [alias, new, fresh], rows, details)
    assert [c.rstrip('/').split('/')[-1] for c in calls if '/match/' in c] == ['5868990', '5868115']


def test_request_budget_ending_mid_queue_leaves_the_rest_owed_and_unstamped(tmp_path):
    """The phase budget stops a run by raising StopIteration from its get (expansion_collect.run gate(): 6 requests per
    run). Owed finals not yet requested keep no marker and their old stamp, and the next run reads them."""
    opp = [(BARCA, (8634, 'Barcelona'), '2026-10-31T20:00:00Z', 5868115, '401882822'),
           (OSASUNA, (8371, 'Osasuna'), '2026-11-08T15:15:00Z', 5868130, '401882830'),
           (GETAFE, (8305, 'Getafe'), '2026-11-22T17:30:00Z', 5868150, '401882850')]
    matches, rows, details = [], [], {}
    for espn, fm, start, mid, eid in opp:
        matches.append(espn_match(eid=eid, home=espn, start=start, score=(1.0, 1.0)))
        rows.append(fm_row(mid, fm, start=start))
        details[str(mid)] = fm_detail(mid, (fm[0], fm[1], 1), (9866, 'Deportivo Alavés', 1), start)
    old = stamp(1)
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({m['event_id']: old for m in matches}))
    calls = []

    def get(url, params, page=None):
        if len(calls) >= 2:                     # league page + one detail, then the phase budget is spent
            raise StopIteration
        calls.append(url)
        if '/match/' in url:
            return details[url.rstrip('/').split('/')[-1]]
        return {'leagues': [{'primaryId': 87, 'matches': rows}]}
    with pytest.raises(StopIteration):
        detail.collect_details({'esp.1': {m['event_id']: m for m in matches}}, get, lambda feed, comp: None, tmp_path)
    marks = json.loads((tmp_path / detail.ALIAS_RECHECKS).read_text())
    newest = matches[2]['event_id']                                    # newest first
    assert marks == {newest: detail.ALIAS_REREAD}
    state = json.loads((tmp_path / 'detail-history-state.json').read_text())
    assert state[matches[0]['event_id']] == old and state[matches[1]['event_id']] == old
    _, calls2, stored = run(tmp_path, matches, rows, details)
    assert sorted(c.rstrip('/').split('/')[-1] for c in calls2 if '/match/' in c) == ['5868115', '5868130']
    assert len(json.loads((tmp_path / detail.ALIAS_RECHECKS).read_text())) == 3 and stored
