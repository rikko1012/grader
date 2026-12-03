"""Codex F (2026-12-03) tennis record repair: expansion_record_links (appended corrections) + expansion_settle.record.

- A relinked offer (same platform offer id graded under two identities) counts once, under its newest identity.
- One real match listed by the ESPN tour store and the 365Scores WTA 125 store is one (event, player) only with exact
  evidence: same exact player pair, starts within 30 min, one answer each way, one-to-one tournament pairing. Names alone,
  a start outside the window, one shared name, two candidate listings or a conflicting tournament pairing link nothing.
- Corrections are appended with a reason; forecasts and reviews are never changed or deleted.
- Unique props are the band denominator; quotes (platform + prop + line) are reported beside them with their own side.
- Rollback SOCCER_TENNIS_RECORD_DEDUPE=0; a failed catalog read writes and revokes nothing.
"""
import json
import sqlite3
from pathlib import Path

import pytest

from sports import expansion_forecasts as forecasts, expansion_record_links as rl, expansion_settle as es

NOW = '2026-11-30T12:00:00Z'
LOW = 'wta:365scores:wta125:7786:4898843'          # 365Scores WTA 125 listing (Underdog resolves here)
TOUR = 'wta:espn:wta:867-2026:186819'              # ESPN WTA listing of the same match (PrizePicks resolves here)
P_LOW, Q_LOW = 'wta:player:365scores:1', 'wta:player:365scores:2'
P_TOUR, Q_TOUR = 'wta:player:espn:11', 'wta:player:espn:12'


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ('SOCCER_TENNIS_RECORD_VISIBLE', 'SOCCER_TENNIS_RECORD_DEDUPE'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path / 'expansion'))
    return tmp_path


def _f(fid, ev, pl, platform, oid, p, side, grade='A', line=5.5, made='2026-11-24T10:00:00Z', comp=None, **kw):
    return {'id': fid, 'identity': {'competition': comp or ev.split(':')[2], 'event_id': ev, 'player_id': pl},
            'platform': platform, 'offer_id': oid, 'p_side': p, 'side': side, 'grade': grade, 'line': line,
            'stat': 'games_won', 'scope': 'set1', 'made_at': made, 'start': '2026-11-24T14:00:00Z', **kw}


def _seed(rows):
    with forecasts.connect('tennis') as c:
        for f, actual in rows:
            c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', (f['id'], 'k-' + f['id'], f['identity']['competition'],
                      f['identity']['event_id'], f['start'], json.dumps(f)))
            if actual is not None:
                o = 'push' if actual == f['line'] else 'over' if actual > f['line'] else 'under'
                c.execute('INSERT INTO reviews VALUES (?,?,?,?)', (f['id'] + '-r', f['id'], NOW,
                          json.dumps({'actual': actual, 'outcome': o})))
        c.commit()


def _match(eid, start, names, ids, name='T'):
    return {'event_id': eid, 'start': start, 'name': name, 'status': 'final',
            'participants': [{'id': i, 'name': n} for i, n in zip(ids, names)]}


def _catalogs(tmp_path, low=None, tour=None, extra_low=(), extra_tour=()):
    root = tmp_path / 'expansion' / 'tennis'
    cats = {'wta125': {}, 'wta': {}, 'atp': {}, 'atp_challenger': {}}
    if low is not False:
        cats['wta125'][LOW] = low or _match(LOW, '2026-11-24T14:00:00Z', ['Ana One', 'Bea Two'], [P_LOW, Q_LOW], 'Colina')
    if tour is not False:
        cats['wta'][TOUR] = tour or _match(TOUR, '2026-11-24T14:20:00Z', ['Bea Two', 'Ana One'], [Q_TOUR, P_TOUR], 'LP Open')
    for m in extra_low:
        cats['wta125'][m['event_id']] = m
    for m in extra_tour:
        cats['wta'][m['event_id']] = m
    for comp, cat in cats.items():
        d = root / comp
        d.mkdir(parents=True, exist_ok=True)
        (d / 'matches.json').write_text(json.dumps(cat), encoding='utf-8')


def _bands(doc=None):
    doc = doc or es.record('tennis')
    return {b['name']: (b['wins'], b['losses']) for b in doc['bands'] if b['wins'] + b['losses']}


def _raw_counts():
    with forecasts.connect('tennis') as c:
        return (c.execute('SELECT COUNT(*), group_concat(payload) FROM forecasts').fetchone(),
                c.execute('SELECT COUNT(*), group_concat(payload) FROM reviews').fetchone())


def _split_match():
    """Underdog under the 365Scores identity, PrizePicks under ESPN: the same player's set-1 games won, same line."""
    _seed([(_f('ud1', LOW, P_LOW, 'underdog', 'u-1', .62, 'over'), 6),
           (_f('pp1', TOUR, P_TOUR, 'prizepicks', 'p-1', .67, 'over', made='2026-11-24T11:00:00Z'), 6)])


# ---------------------------------------------------------------- relinked offers

def test_relinked_offer_counts_once_under_its_newest_identity(tmp_path):
    # the PrizePicks offer was graded under the 365Scores listing first, then under ESPN's (a different player id, too)
    _seed([(_f('a', LOW, 'offer-player', 'prizepicks', '17338487', .673, 'over', made='2026-11-23T04:29:13Z'), 6),
           (_f('b', TOUR, P_TOUR, 'prizepicks', '17338487', .658, 'over', made='2026-11-23T16:17:20Z'), 6)])
    assert _bands() == {'65%+': (2, 0)}                          # before: one quote in the band twice
    raw = _raw_counts()
    got = rl.append_corrections('tennis', NOW)
    assert got['added']['offer_relink'] == 1
    doc = es.record('tennis')
    assert _bands(doc) == {'65%+': (1, 0)} and doc['forecasts'] == 1 and doc['quotes'] == 1
    assert doc['corrections']['offer_relinks'] == 1 and doc['corrections']['relinked_rekeyed'] == 1
    with forecasts.connect('tennis') as c:
        (kind, payload), = c.execute('SELECT kind, payload FROM record_corrections').fetchall()
    p = json.loads(payload)
    assert kind == 'offer_relink' and p['kept'] == {'event_id': TOUR, 'player_id': P_TOUR, 'last_made': '2026-11-23T16:17:20Z'}
    assert p['superseded'][0]['event_id'] == LOW and 'counted once' in p['reason']
    assert _raw_counts() == raw                                  # raw forecasts and reviews untouched
    assert rl.append_corrections('tennis', NOW, force=True)['added']['offer_relink'] == 0    # appended once, not per run


def test_relinked_offer_settled_only_under_its_old_identity_still_counts_once():
    # the ESPN-side forecast is the newest but has no review: the 365Scores-side settled forecast is the offer's answer
    _seed([(_f('a', LOW, 'offer-player', 'prizepicks', '17338482', .67, 'over', made='2026-11-23T04:29:13Z'), 6),
           (_f('b', TOUR, P_TOUR, 'prizepicks', '17338482', .66, 'over', made='2026-11-23T22:56:38Z'), None)])
    assert rl.append_corrections('tennis', NOW)['added']['offer_relink'] == 1
    doc = es.record('tennis')
    assert _bands(doc) == {'65%+': (1, 0)} and doc['forecasts'] == 1 and doc['quotes'] == 1


def test_two_offers_of_one_platform_are_not_a_relink():
    _seed([(_f('a', LOW, P_LOW, 'underdog', 'u-1', .62, 'over'), 6),
           (_f('b', LOW, P_LOW, 'underdog', 'u-2', .66, 'over', line=4.5), 6)])
    assert rl.append_corrections('tennis', NOW)['added']['offer_relink'] == 0


# ---------------------------------------------------------------- identity links (exact evidence only)

def test_exact_two_store_pair_links_the_identity_and_keeps_both_quotes(tmp_path):
    _split_match()
    _catalogs(tmp_path)
    before = es.record('tennis')
    assert before['forecasts'] == 2 and _bands(before) == {'60-65%': (1, 0), '65%+': (1, 0)}
    got = rl.append_corrections('tennis', NOW)
    assert got['added']['identity_link'] == 1 and got['catalogs']['wta'] == 1
    doc = es.record('tennis')
    # one real prop (the PrizePicks forecast was made last) - two quotes, each in its own band with its own side
    assert doc['forecasts'] == 1 and _bands(doc) == {'65%+': (1, 0)}
    assert doc['quotes'] == 2 and doc['basis'] == 'unique_prop'
    q = {b['name']: (b['quotes']['wins'], b['quotes']['losses']) for b in doc['bands']}
    assert q['60-65%'] == (1, 0) and q['65%+'] == (1, 0)
    with forecasts.connect('tennis') as c:
        (payload,) = c.execute("SELECT payload FROM record_corrections WHERE kind='identity_link'").fetchone()
    p = json.loads(payload)
    assert p['alias'] == {'event_id': LOW, 'player_id': P_LOW} and p['canonical'] == {'event_id': TOUR, 'player_id': P_TOUR}
    ev = p['evidence']
    assert ev['start_gap_s'] == 1200 and ev['tournament_one_to_one'] and ev['unique_pair']
    assert ev['low_tournament']['key'] == '7786' and ev['tour_tournament']['key'] == '867-2026'
    assert [x['matched_on'] for x in ev['pair']] == [['ana one'], ['bea two']]


def test_linked_platforms_with_differing_lines_and_sides_stay_two_quotes(tmp_path):
    _seed([(_f('ud1', LOW, P_LOW, 'underdog', 'u-1', .62, 'over', line=5.5), 6),
           (_f('pp1', TOUR, P_TOUR, 'prizepicks', 'p-1', .61, 'under', line=6.5, made='2026-11-24T11:00:00Z'), 6)])
    _catalogs(tmp_path)
    assert rl.append_corrections('tennis', NOW)['added']['identity_link'] == 1
    doc = es.record('tennis')
    assert doc['forecasts'] == 1 and _bands(doc) == {'60-65%': (1, 0)}      # the prop's last forecast (PrizePicks Under 6.5)
    assert doc['quotes'] == 2
    q = {b['name']: (b['quotes']['wins'], b['quotes']['losses']) for b in doc['bands']}
    assert q['60-65%'] == (2, 0)          # Over 5.5 won, Under 6.5 won: each quote keeps its own line and side


@pytest.mark.parametrize('case', ['start_outside_window', 'one_name_only', 'names_only_other_tour'])
def test_no_link_without_the_full_exact_evidence(tmp_path, case):
    _split_match()
    if case == 'start_outside_window':        # same pair, 45 min apart: names alone never link
        _catalogs(tmp_path, tour=_match(TOUR, '2026-11-24T14:45:00Z', ['Bea Two', 'Ana One'], [Q_TOUR, P_TOUR]))
    elif case == 'one_name_only':             # the same player, another opponent
        _catalogs(tmp_path, tour=_match(TOUR, '2026-11-24T14:00:00Z', ['Cara Three', 'Ana One'], [Q_TOUR, P_TOUR]))
    else:                                     # the pair under ATP Challenger is another tour family
        _catalogs(tmp_path, tour=False)
        d = tmp_path / 'expansion' / 'tennis' / 'atp'
        (d / 'matches.json').write_text(json.dumps({'atp:espn:atp:1-2026:9': _match(
            'atp:espn:atp:1-2026:9', '2026-11-24T14:00:00Z', ['Ana One', 'Bea Two'], ['x', 'y'])}), encoding='utf-8')
    assert rl.append_corrections('tennis', NOW)['added']['identity_link'] == 0
    assert es.record('tennis')['forecasts'] == 2


def test_two_candidate_listings_link_nothing(tmp_path):
    _split_match()
    other = 'wta:espn:wta:867-2026:186899'
    _catalogs(tmp_path, extra_tour=[_match(other, '2026-11-24T14:10:00Z', ['Ana One', 'Bea Two'], ['e1', 'e2'])])
    got = rl.append_corrections('tennis', NOW)
    assert got['added']['identity_link'] == 0 and got['refused_low_events'] == 1


def test_tournament_pairing_must_be_one_to_one(tmp_path):
    _split_match()
    # another exact pair of the same 365Scores tournament matches an ESPN match of a DIFFERENT ESPN tournament
    lo2, to2 = 'wta:365scores:wta125:7786:4898999', 'wta:espn:wta:999-2026:1'
    _catalogs(tmp_path, extra_low=[_match(lo2, '2026-11-25T10:00:00Z', ['Dee Four', 'Eve Five'], ['l4', 'l5'])],
              extra_tour=[_match(to2, '2026-11-25T10:00:00Z', ['Dee Four', 'Eve Five'], ['t4', 't5'])])
    got = rl.append_corrections('tennis', NOW)
    assert got['added']['identity_link'] == 0 and got['refused_low_events'] == 1
    assert es.record('tennis')['forecasts'] == 2


def test_missing_catalog_writes_and_revokes_nothing_then_contradiction_unlinks(tmp_path):
    _split_match()
    _catalogs(tmp_path, tour=False)                               # ESPN catalog without the match: no link yet
    assert rl.append_corrections('tennis', NOW)['added']['identity_link'] == 0
    _catalogs(tmp_path)
    assert rl.append_corrections('tennis', '2026-11-30T13:00:00Z')['added']['identity_link'] == 1
    assert es.record('tennis')['forecasts'] == 1
    # a failed read (catalog gone / unreadable): nothing revoked
    (tmp_path / 'expansion' / 'tennis' / 'wta' / 'matches.json').write_text('{not json', encoding='utf-8')
    got = rl.append_corrections('tennis', '2026-11-30T14:00:00Z')
    assert got['catalogs']['wta'] is None and got['added']['identity_unlink'] == 0
    assert es.record('tennis')['forecasts'] == 1
    # positive contradiction: a second ESPN listing with the exact pair appears -> appended unlink, link no longer applied
    other = 'wta:espn:wta:867-2026:186899'
    _catalogs(tmp_path, extra_tour=[_match(other, '2026-11-24T14:10:00Z', ['Ana One', 'Bea Two'], ['e1', 'e2'])])
    got = rl.append_corrections('tennis', '2026-11-30T15:00:00Z')
    assert got['added']['identity_unlink'] == 1
    assert es.record('tennis')['forecasts'] == 2
    with forecasts.connect('tennis') as c:
        kinds = [r[0] for r in c.execute('SELECT kind FROM record_corrections ORDER BY rowid')]
    assert kinds == ['identity_link', 'identity_unlink']           # appended, nothing deleted


def test_dedupe_rollback_and_run_throttle(tmp_path, monkeypatch):
    _split_match()
    _catalogs(tmp_path)
    assert rl.append_corrections('tennis', NOW)['state'] == 'ok'
    assert rl.append_corrections('tennis', '2026-11-30T12:10:00Z')['state'] == 'not_due'
    assert es.record('tennis')['forecasts'] == 1
    monkeypatch.setenv('SOCCER_TENNIS_RECORD_DEDUPE', '0')
    doc = es.record('tennis')
    assert doc['forecasts'] == 2 and doc['corrections']['applied'] is False
    assert rl.append_corrections('soccer', NOW) == {'state': 'not_tennis'}


def test_record_reader_without_the_corrections_table_and_hidden_rows_out_by_default():
    _seed([(_f('s1', TOUR, P_TOUR, 'prizepicks', 'p-1', .58, 'over', grade='B+'), 6),
           (_f('g1', TOUR, P_TOUR, 'prizepicks', 'p-2', .80, 'over', grade='A+', line=1.5, made='2026-11-24T11:00:00Z',
               letter_basis='chance_payout_unknown'), 6)])
    doc = es.record('tennis')                                      # no record_corrections table yet: plain record
    assert _bands(doc) == {'55-60%': (1, 0)} and doc['corrections']['left_out_hidden'] == 1
    assert doc['corrections']['identity_links'] == 0


def test_link_module_never_reads_a_forecast_input():
    """Model inputs are F1 (separately tested): the corrections are read by the record only."""
    import inspect
    from sports import expansion_research, expansion_history
    for mod in (forecasts, expansion_research, expansion_history):
        assert 'record_corrections' not in inspect.getsource(mod) and 'expansion_record_links' not in inspect.getsource(mod)


# ---------------------------------------------------------------- fix round (reviews of 00794510)

def record_before_branch(sport, hide):
    """origin/main's record() (ab6dd905) verbatim, as an oracle: hide = its SOCCER_TENNIS_RECORD_VISIBLE == '1' test.
    -> {"bands": [{name, wins, losses, pushes, printed}], "forecasts": n}."""
    c = es._reader(sport)
    if c is None:
        return {"bands": [], "forecasts": 0}
    with c:
        outcome = {r["forecast_id"]: r["o"] for r in c.execute(
            "SELECT forecast_id, json_extract(payload, '$.outcome') AS o FROM reviews ORDER BY rowid")}
        last = {}
        for f in c.execute("SELECT id, json_extract(payload, '$.grade') AS grade, json_extract(payload, '$.p_side') AS p, "
                           "json_extract(payload, '$.side') AS side, json_extract(payload, '$.made_at') AS made, "
                           "json_extract(payload, '$.identity.event_id') AS ev, json_extract(payload, '$.identity.player_id') AS pl, "
                           "json_extract(payload, '$.stat') AS stat, json_extract(payload, '$.scope') AS scope, "
                           "json_extract(payload, '$.letter_basis') AS basis, json_extract(payload, '$.platform') AS platform "
                           "FROM forecasts"):
            if f["id"] not in outcome or (f["basis"] in es.MEMBER_HIDDEN_BASIS and f["platform"] == "prizepicks" and hide):
                continue
            k = (f["ev"], f["pl"], f["stat"], f["scope"])
            if k not in last or (f["made"] or "") >= (last[k]["made"] or ""):
                last[k] = dict(f)
    c.close()
    tally = {name: {"name": name, "wins": 0, "losses": 0, "pushes": 0, "_p": 0.0} for _, _, name in es.BANDS}
    n = 0
    for f in last.values():
        p, o = f["p"], outcome[f["id"]]
        if f["grade"] in es.NO_LETTER or not es._num(p) or o not in ("over", "under", "push"):
            continue
        band = next((name for lo, hi, name in es.BANDS if lo <= p < hi), None)
        if band is None:
            continue
        t, n = tally[band], n + 1
        if o == "push":
            t["pushes"] += 1
            continue
        t["wins" if o == f["side"] else "losses"] += 1
        t["_p"] += p
    bands = [{"name": t["name"], "wins": t["wins"], "losses": t["losses"], "pushes": t["pushes"],
              "printed": round(t["_p"] / (t["wins"] + t["losses"]), 4) if t["wins"] + t["losses"] else None}
             for t in tally.values()]
    return {"bands": bands, "forecasts": n}


def old_fields(doc):
    """The fields origin/main returned (the branch only adds quotes / basis / corrections)."""
    return {"bands": [{k: b[k] for k in ("name", "wins", "losses", "pushes", "printed")} for b in doc["bands"]],
            "forecasts": doc["forecasts"]}


def _falkowska(ud_grade='Lean', ud_p=.55, ud_line=3.5, ud_actual=6, pp_line=3.5, pp_actual=6):
    """live_board_tennis_1203 shape: PrizePicks (ESPN identity) A 67.9% Over 3.5, Underdog (365Scores identity) reprinted
    30 min later at Lean 55%."""
    _seed([(_f('pp1', TOUR, P_TOUR, 'prizepicks', 'p-1', .679, 'over', line=pp_line, made='2026-11-24T10:00:00Z'), pp_actual),
           (_f('ud1', LOW, P_LOW, 'underdog', 'u-1', ud_p, 'over', grade=ud_grade, line=ud_line,
               made='2026-11-24T10:30:00Z'), ud_actual)])


def test_linked_lean_quote_never_displaces_a_lettered_quote_of_the_other_store(tmp_path):
    _falkowska()
    _catalogs(tmp_path)
    assert _bands() == {'65%+': (1, 0)}                           # before the link: the PrizePicks A counts
    assert rl.append_corrections('tennis', NOW)['added']['identity_link'] == 1
    doc = es.record('tennis')
    assert _bands(doc) == {'65%+': (1, 0)} and doc['forecasts'] == 1      # the link removes a double count, never a pick
    assert doc['corrections']['linked_props'] == 1


def test_linked_lettered_quote_of_the_low_store_survives_a_newer_tour_store_lean(tmp_path):
    _seed([(_f('ud1', LOW, P_LOW, 'underdog', 'u-1', .66, 'over', made='2026-11-24T10:00:00Z'), 6),
           (_f('pp1', TOUR, P_TOUR, 'prizepicks', 'p-1', .55, 'over', grade='Lean', made='2026-11-24T10:30:00Z'), 6)])
    _catalogs(tmp_path)
    rl.append_corrections('tennis', NOW)
    assert _bands() == {'65%+': (1, 0)}


def test_linked_differing_lines_keep_the_newest_lettered_quote_and_both_quotes(tmp_path, monkeypatch):
    # PrizePicks A 68% Over 3.5 won; Underdog A 66% Over 4.5 (made later) lost: one real prop, two bets
    _falkowska(ud_grade='A', ud_p=.66, ud_line=4.5, ud_actual=4, pp_actual=4)
    _catalogs(tmp_path)
    rl.append_corrections('tennis', NOW)
    doc = es.record('tennis')
    # unique-prop denominator: the newest lettered quote represents the prop (chosen by made_at, never by its result)
    assert _bands(doc) == {'65%+': (0, 1)} and doc['forecasts'] == 1
    q = {b['name']: (b['quotes']['wins'], b['quotes']['losses']) for b in doc['bands']}
    assert q['65%+'] == (1, 1) and doc['quotes'] == 2                     # both bets stay visible as quotes
    monkeypatch.setenv('SOCCER_TENNIS_RECORD_DEDUPE', '0')
    assert _bands() == {'65%+': (1, 1)} and es.record('tennis')['forecasts'] == 2


def test_one_identity_keeps_main_last_forecast_rule(tmp_path):
    # no link involved: a newer Lean of the same (event, player, stat, period) displaces the A exactly as on main
    _seed([(_f('a', TOUR, P_TOUR, 'prizepicks', 'p-1', .68, 'over', made='2026-11-24T10:00:00Z'), 6),
           (_f('b', TOUR, P_TOUR, 'underdog', 'u-1', .55, 'over', grade='Lean', made='2026-11-24T10:30:00Z'), 6)])
    _catalogs(tmp_path)
    rl.append_corrections('tennis', NOW)
    assert _bands() == {} and old_fields(es.record('tennis')) == record_before_branch('tennis', hide=True)


def test_same_platform_two_lines_are_two_quotes_of_one_prop():
    _seed([(_f('a', TOUR, P_TOUR, 'prizepicks', 'p-1', .66, 'over', line=5.5, made='2026-11-24T10:00:00Z'), 6),
           (_f('b', TOUR, P_TOUR, 'prizepicks', 'p-2', .61, 'over', line=4.5, made='2026-11-24T10:30:00Z'), 6)])
    doc = es.record('tennis')
    assert doc['forecasts'] == 1 and doc['quotes'] == 2


def test_underdog_chance_payout_unknown_stays_in_the_tennis_bands():
    _seed([(_f('u', TOUR, P_TOUR, 'underdog', 'u-1', .66, 'over', letter_basis='chance_payout_unknown'), 6)])
    doc = es.record('tennis')
    assert doc['corrections']['hidden_filter'] and _bands(doc) == {'65%+': (1, 0)}
    assert doc['corrections']['left_out_hidden'] == 0


def test_rollbacks_reproduce_main_exactly(tmp_path, monkeypatch):
    _split_match()
    _seed([(_f('g', TOUR, P_TOUR, 'prizepicks', 'p-9', .8, 'over', grade='A+', line=1.5, made='2026-11-24T12:00:00Z',
               letter_basis='chance_payout_unknown'), 6),
           (_f('x', TOUR, 'other-player', 'prizepicks', 'p-8', .57, 'under', grade='B', made='2026-11-24T12:00:00Z'), 5.5),
           (_f('y', LOW, 'third', 'underdog', 'u-8', .52, 'under', grade='C', made='2026-11-24T12:00:00Z'), 7)])
    _catalogs(tmp_path)
    rl.append_corrections('tennis', NOW)
    monkeypatch.setenv('SOCCER_TENNIS_RECORD_DEDUPE', '0')
    monkeypatch.setenv('SOCCER_TENNIS_RECORD_VISIBLE', '0')
    assert old_fields(es.record('tennis')) == record_before_branch('tennis', hide=False)


def test_one_name_in_the_same_position_links_nothing(tmp_path):
    _split_match()
    # the low listing's first player equals the tour listing's first player; the opponents differ
    _catalogs(tmp_path, tour=_match(TOUR, '2026-11-24T14:00:00Z', ['Ana One', 'Cara Three'], [P_TOUR, Q_TOUR]))
    assert rl.append_corrections('tennis', NOW)['added']['identity_link'] == 0
    assert rl._pairing(_match(LOW, 'x', ['Ana One', 'Bea Two'], ['1', '2']),
                       _match(TOUR, 'x', ['Ana One', 'Cara Three'], ['3', '4'])) is None


def test_budget_cut_run_is_not_stamped_and_the_next_run_links(tmp_path):
    _split_match()
    _catalogs(tmp_path)
    got = rl.append_corrections('tennis', NOW, budget_s=0)
    assert got['state'] == 'budget' and got['added']['identity_link'] == 0
    with forecasts.connect('tennis') as c:
        assert c.execute("SELECT COUNT(*) FROM record_corrections_runs").fetchone()[0] == 0
    got = rl.append_corrections('tennis', '2026-11-30T12:03:00Z')        # 3 minutes later: due again, links
    assert got['state'] == 'ok' and got['added']['identity_link'] == 1


def test_a_load_that_outlasts_the_budget_still_finishes_the_run(tmp_path, monkeypatch):
    # the budget is checked before the load only: a cut after the load would never stamp a run whose load alone
    # outlasts the budget (reload every cycle, never link). The load time is reported instead.
    _split_match()
    _catalogs(tmp_path)
    real = rl._catalog

    def slow(sport, comp, shared=None):
        rl.time.sleep(0.05)
        return real(sport, comp, shared)
    monkeypatch.setattr(rl, '_catalog', slow)
    got = rl.append_corrections('tennis', NOW, budget_s=0.1)              # the load (4 x 50 ms) runs past the budget
    assert got['state'] == 'ok' and got['added']['identity_link'] == 1 and got['catalog_load_s'] >= 0.2
    assert rl.append_corrections('tennis', '2026-11-30T12:03:00Z')['state'] == 'not_due'   # stamped


def test_a_reprinted_relinked_offer_appends_no_new_correction():
    _seed([(_f('a', LOW, 'offer-player', 'prizepicks', '17338487', .673, 'over', made='2026-11-23T04:29:13Z'), 6),
           (_f('b', TOUR, P_TOUR, 'prizepicks', '17338487', .658, 'over', made='2026-11-23T16:17:20Z'), 6)])
    assert rl.append_corrections('tennis', NOW)['added']['offer_relink'] == 1
    # the offer reprints under its kept identity (a new forecast, a later made_at): same identities, nothing appended
    _seed([(_f('c', TOUR, P_TOUR, 'prizepicks', '17338487', .661, 'over', made='2026-11-23T20:00:00Z'), 6)])
    assert rl.append_corrections('tennis', '2026-11-30T13:00:00Z')['added']['offer_relink'] == 0
    assert es.record('tennis')['forecasts'] == 1


def test_an_offer_moved_back_and_forth_keeps_its_newest_identity():
    _seed([(_f('a', LOW, 'lp', 'prizepicks', 'o-1', .67, 'over', made='2026-11-23T01:00:00Z'), 6),
           (_f('b', TOUR, P_TOUR, 'prizepicks', 'o-1', .66, 'over', made='2026-11-23T02:00:00Z'), 6)])
    assert rl.append_corrections('tennis', NOW)['added']['offer_relink'] == 1            # kept ESPN
    _seed([(_f('c', LOW, 'lp', 'prizepicks', 'o-1', .67, 'over', made='2026-11-23T03:00:00Z'), 6)])
    assert rl.append_corrections('tennis', '2026-11-30T13:00:00Z')['added']['offer_relink'] == 1   # kept 365Scores
    _seed([(_f('d', TOUR, P_TOUR, 'prizepicks', 'o-1', .66, 'over', made='2026-11-23T04:00:00Z'), 6)])
    assert rl.append_corrections('tennis', '2026-11-30T14:00:00Z')['added']['offer_relink'] == 1   # kept ESPN again
    with forecasts.connect('tennis') as c:
        _, relinked, _ = rl.load(c)
        assert c.execute("SELECT COUNT(*) FROM record_corrections").fetchone()[0] == 3
    assert relinked[('prizepicks', 'o-1')][1] == (TOUR, P_TOUR)
    doc = es.record('tennis')
    assert doc['forecasts'] == 1 and _bands(doc) == {'65%+': (1, 0)}


def test_a_malformed_participant_is_skipped_not_a_crash(tmp_path):
    _split_match()
    bad = {'event_id': 'wta:365scores:wta125:7786:1', 'start': '2026-11-24T14:00:00Z', 'name': 'x',
           'participants': ['Ana One', None]}
    _catalogs(tmp_path, extra_low=[bad], extra_tour=[{**bad, 'event_id': 'wta:espn:wta:867-2026:1', 'participants': [7, {'id': 1}]}])
    got = rl.append_corrections('tennis', NOW)
    assert got['state'] == 'ok' and got['added']['identity_link'] == 1    # the good match still links


def test_worker_cycle_runs_the_tennis_corrections_step_only(tmp_path):
    from sports import expansion_learning as learn, expansion_board as boards
    _seed([(_f('a', LOW, 'offer-player', 'prizepicks', '17338487', .673, 'over', made='2026-11-23T04:29:13Z'), 6),
           (_f('b', TOUR, P_TOUR, 'prizepicks', '17338487', .658, 'over', made='2026-11-23T16:17:20Z'), 6)])
    out = learn.cycle('tennis', NOW)
    assert out['upkeep']['record_corrections']['state'] == 'ok'
    assert out['upkeep']['record_corrections']['added']['offer_relink'] == 1
    status = json.loads((boards.root('tennis') / 'learning-status.json').read_text(encoding='utf-8'))
    assert status['upkeep']['record_corrections']['state'] == 'ok'
    with forecasts.connect('tennis') as c:
        assert [r[0] for r in c.execute('SELECT kind FROM record_corrections')] == ['offer_relink']
    assert es.record('tennis')['forecasts'] == 1
    boards.root('soccer').mkdir(parents=True, exist_ok=True)
    assert 'record_corrections' not in learn.cycle('soccer', NOW)['upkeep']


def test_700_members_on_the_record_route_share_one_computation(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from sports import web
    _split_match()
    monkeypatch.setenv('SCOUT_TENNIS_ENABLED', '1')
    monkeypatch.setattr(es, '_RECORD', {})
    monkeypatch.setattr(es, '_RECORD_BUSY', set())
    calls, real = [], es.record

    def counted(sport):
        calls.append(sport)
        return real(sport)
    monkeypatch.setattr(es, 'record', counted)

    def member(i):
        code, body, _ = web.dispatch(web.Request(path='/api/sports/expansion/record', query={'sport': 'tennis'},
                                                 role='member', member=f'm_{i}'))
        return code, body
    first = member(0)
    assert first[0] == 200 and calls == ['tennis']
    with ThreadPoolExecutor(max_workers=700) as ex:
        out = list(ex.map(member, range(700)))
    assert [c for c, _ in out if c != 200] == [] and calls == ['tennis']   # warm: no recomputation in 700 requests
    assert all(json.loads(b)['forecasts'] == 2 for _, b in out)
