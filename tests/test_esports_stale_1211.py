"""es-stale-1211: no stale esports data is ever shown as actionable (owner rule).

Stale = the row's SOURCE / FORECAST time (never a file mtime, never the read time) is older than its stage limit
(esports_stale.py). A stale row keeps its true timestamps and its computed numbers; its letter and stake are hidden and it is never an
Auto-build leg, a recommended slip leg, a POTD candidate or an accepted re-check. A fresh row is byte-identical to before.
The lc-1 and LoL export retries are tested in lol/tests/test_esports_stale_1211_lol.py (this folder never imports lol)."""
import copy
import json
import time
from datetime import datetime, timedelta, timezone

import dota_estimates as est
import dota_forecast_worker as w
import server
import slip_quality as sq
import workspace_dota as d
import workspace_game_books
from tests.test_dota_forecast_show import journal, loaded_index, show  # noqa: F401 (fixtures)
from tests.test_dota_grades_on import OWNER, mv, wire
from tests.test_workspace_all_sports import check, env, fresh, get, problems, recs  # noqa: F401 (env is the fixture)
from tests.test_workspace_dota_ud import isolated, join_ud_threads, ud_loaded  # noqa: F401 (autouse fixture)
from tests.workspace_other_fixture import leg

BANNED = ("stale", "unconfirmed", "updating", "hit rate")


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def ago(**kw):
    return iso(datetime.now(timezone.utc) - timedelta(**kw))


def _board(fx):
    return json.loads((fx.lol.dir / "board.json").read_text(encoding="utf-8"))


def _rewrite_board(fx, **top):
    """Rewrite board.json with these top-level fields (the worker's own board, unchanged otherwise) and forget every cache."""
    b = _board(fx)
    for k, v in top.items():
        if v is _DROP:
            b.pop(k, None)
        else:
            b[k] = v
    p = fx.lol.dir / "board.json"
    p.write_text(json.dumps(b), encoding="utf-8")
    fx.lol.mtime_bump(p)
    server._LOL_MEMBER.update(mtime=None, body=None)
    fresh()


_DROP = object()


def _graded_rows(view):
    return [x for x in view["rows"] if x.get("grade") in ("A+", "A", "A-", "B+", "B", "B-")]


def _member_text_clean(raw):
    low = raw.lower()
    return not any(w in low for w in BANNED)


# ------------------------------------------------------------------------------------------------------------- LoL board

def test_lol_outage_rows_are_not_stakeable_and_not_slipable(env):
    """The worker stopped 3 h ago: board.json is as it was (true times 3 h old). Rows stay visible as research, never actionable."""
    fx = env
    assert _graded_rows(json.loads(server.lol_member_board()))          # the fixture board has graded rows while fresh
    fx.lol.write(checked=ago(hours=3))
    _rewrite_board(fx, at=ago(hours=3), forecasts_at=ago(hours=3))
    raw = server.lol_member_board()
    view = json.loads(raw)
    assert view["rows"] and not _graded_rows(view)
    for x in view["rows"]:
        assert x["grade"] is None and x["units"] is None and "units_model" not in x
        assert x["line_checked"] == _board(fx)["rows"][0]["quote_checked_at"]           # the true time, never refreshed
    assert any(x["p_over"] is not None for x in view["rows"])                           # research numbers stay
    assert all(ln["grade"] is None for t in view["match_tables"] for m in t["markets"] for ln in m["lines"])
    assert _member_text_clean(raw.decode())
    # workspace board: no letter, no stake; Auto-build pool: nothing; re-check: refused
    r = recs(fx, "lol")
    assert r and all(x["scout"]["grade"] is None and x["scout"]["units"] is None for x in r.values())
    st, board = get(fx, "board?sport=lol")
    legs, why = sq.pool(board["records"], research_ok=True)
    assert legs == [] and why
    rec = r[("Harky", "underdog")]
    lg = leg(rec, rec["scout"]["side"] or "under")
    st, doc = check(fx, [lg])
    assert st == 200 and not doc["legs"][lg["id"]]["ok"] and "stale" in problems(doc, lg)


def test_lol_forecast_cycle_too_old_is_not_actionable_even_with_fresh_quotes(env):
    """Market polls still run (quotes re-read a minute ago) but the forecast cycle last succeeded 3 h ago."""
    fx = env
    _rewrite_board(fx, forecasts_at=ago(hours=3))
    view = json.loads(server.lol_member_board())
    assert view["rows"] and not _graded_rows(view) and all(x["units"] is None for x in view["rows"])
    r = recs(fx, "lol")
    rec = r[("Harky", "underdog")]
    assert rec["scout"]["grade"] is None
    lg = leg(rec, "under")
    st, doc = check(fx, [lg])
    assert st == 200 and not doc["legs"][lg["id"]]["ok"] and "forecast_old" in problems(doc, lg)
    texts = " ".join(p["text"] for p in doc["legs"][lg["id"]]["problems"]).lower()
    assert "stale" not in texts and "updating" not in texts
    # a cycle that never succeeded in this worker's life (key written, None) is not actionable either - missing is not fresh
    _rewrite_board(fx, forecasts_at=None)
    assert not _graded_rows(json.loads(server.lol_member_board()))


def test_lol_fresh_rows_are_unchanged(env):
    """Identity: a fresh board with the new forecasts_at field gives the member body byte for byte as the same board without it."""
    fx = env
    _rewrite_board(fx, forecasts_at=ago(minutes=2))
    with_field = server.lol_member_board()
    ws_with = get(fx, "board?sport=lol")[1]
    _rewrite_board(fx, forecasts_at=_DROP)
    without = server.lol_member_board()
    ws_without = get(fx, "board?sport=lol")[1]
    assert with_field == without and _graded_rows(json.loads(with_field))
    assert ws_with["records"] == ws_without["records"]
    legs, _ = sq.pool(ws_with["records"], research_ok=True)
    assert legs                                                               # fresh graded rows are still pool legs


def test_lol_rows_go_stale_on_their_own_clock_without_any_file_change(env, monkeypatch):
    """The outage case: board.json is never rewritten. The cached member body and workspace snapshot expire at the row's limit."""
    import esports_stale
    fx = env
    _rewrite_board(fx, forecasts_at=ago(minutes=1))
    body1 = server.lol_member_board()
    assert _graded_rows(json.loads(body1))
    assert server.lol_member_board() is body1                                 # cached while every row is fresh
    r1 = recs(fx, "lol")[("Harky", "underdog")]
    lg = leg(r1, "under")
    mtime = (fx.lol.dir / "board.json").stat().st_mtime
    later = esports_stale.clock() + esports_stale.LOL_QUOTE_MAX_AGE_S + 5
    monkeypatch.setattr(esports_stale, "clock", lambda: later)
    body2 = server.lol_member_board()
    assert body2 is not body1 and not _graded_rows(json.loads(body2))
    assert (fx.lol.dir / "board.json").stat().st_mtime == mtime              # nothing was written
    fresh()
    r2 = recs(fx, "lol")[("Harky", "underdog")]
    assert r2["scout"]["grade"] is None and r2["scout"]["units"] is None
    st, board = get(fx, "board?sport=lol")
    assert sq.pool(board["records"], research_ok=True)[0] == []
    st, doc = check(fx, [lg])
    assert st == 200 and not doc["legs"][lg["id"]]["ok"]


def test_lol_recommended_slip_with_a_stale_leg_is_not_offered(env):
    fx = env
    ud = [r for r in _board(fx)["rows"] if r["platform"] == "underdog" and r.get("forecast")][:2]
    sm = {"platforms": {"underdog": {"recommended": [{"size": 2, "model_chance_all_hit": 0.3, "legs": [
        {"market_key": r["market_key"], "side": "over", "line": r["line"]} for r in ud]}], "upcoming_series": 2}}}
    _rewrite_board(fx, slips_member=sm, forecasts_at=ago(minutes=1))
    assert len(json.loads(server.lol_member_board())["slips"]["Underdog"]["recommended"]) == 1      # fresh: offered as today
    fx.lol.write(checked=ago(hours=3))
    _rewrite_board(fx, slips_member=sm, forecasts_at=ago(minutes=1))
    assert json.loads(server.lol_member_board())["slips"]["Underdog"]["recommended"] == []


# ------------------------------------------------------------------------------------------------------------- Dota

def _set_pass(ok_at):
    with est._LOCK:
        est._S['pass'] = {'ok_at': ok_at, 'read_at': time.time()}


def _live_index(show):
    """The real loader's index installed in memory as the background loader leaves it (no load pending)."""
    index = loaded_index(show)
    with est._LOCK:
        est._S.update(index=index, loaded_at=time.time(), checked=time.time(), busy=0.0)
    return index


def _body(show):
    body = copy.deepcopy(show['body'])
    for ln in body['over_under_lines']:
        ln['over_under']['appearance_stat']['graded_by'] = 'high_score'     # settleable on Underdog (tests/test_dota_grades_on.lettered)
    return body


def _build_real(monkeypatch, body):
    import dota_history
    monkeypatch.setattr(dota_history, 'board', lambda max_age=0: (_ for _ in ()).throw(OSError('pp down')))
    monkeypatch.setattr(dota_history, 'read', lambda rows: {})
    ud_loaded(body)
    st, raw = d._build()
    join_ud_threads()
    return json.loads(raw)


def test_dota_stale_estimate_is_not_stakeable_or_slipable(show, monkeypatch):
    """The forecast worker's last successful pass was 3 h ago: the board, card and pool get no estimate, no letter, no stake."""
    monkeypatch.setenv(OWNER, mv())
    # these rows carry no past games, and dota_funding alone would already refuse them: here the age of the estimate is on trial
    monkeypatch.setattr("dota_funding.missing", lambda rec: False)
    _live_index(show)
    _set_pass(ago(minutes=2))
    b = _build_real(monkeypatch, _body(show))
    graded = [r for r in b['records'] if r['scout'].get('grade')]
    assert graded and all(r['slip_ok'] for r in graded)                       # fresh: lettered, slip legs (as today)
    lg = wire(graded[0], graded[0]['scout']['side'])
    snap = dict(d._SNAP, at=time.time())
    with monkeypatch.context() as m:
        m.setattr(d, 'snapshot', lambda srv, sport='dota': snap)
        assert d.check_leg(server, lg, 'dota', datetime.now(timezone.utc))['ok']                 # fresh: accepted (as today)
        _set_pass(ago(hours=3))
        # the slip re-check refuses at once, even on the snapshot built before the limit passed
        res = d.check_leg(server, lg, 'dota', datetime.now(timezone.utc))
    assert not res['ok'] and 'forecast_old' in [p['code'] for p in res['problems']]
    assert all(w_ not in json.dumps(res['problems']).lower() for w_ in BANNED)
    b2 = _build_real(monkeypatch, _body(show))
    for r in b2['records']:
        assert 'dota_estimate' not in r and r['scout']['grade'] is None and r['scout']['units'] is None and r['slip_ok'] is False
    now = datetime.now(timezone.utc)
    assert sq.pool(b2['records'], now=now, research_ok=True)[0] == []
    st, doc = d.line_doc(None, 'dota', 'underdog', b2['records'][0]['offer']['offer_id'])
    assert st == 200 and 'dota' not in doc
    # a worker that never recorded a successful pass: nothing is handed out either (missing is not fresh)
    _set_pass(None)
    assert est.current()[0] == {}


def test_dota_fresh_estimate_board_is_unchanged(show, monkeypatch):
    """Identity: with a recent successful pass the board is byte for byte the board built from the same index without the gate."""
    monkeypatch.setenv(OWNER, mv())
    T = time.time()
    monkeypatch.setattr(time, 'time', lambda: T)
    index = _live_index(show)
    _set_pass(iso(datetime.now(timezone.utc) - timedelta(minutes=3)))
    gated = _build_real(monkeypatch, _body(show))
    monkeypatch.setattr(est, 'current', lambda now=None: (index, False))
    plain = _build_real(monkeypatch, _body(show))
    assert gated == plain and any(r['scout'].get('grade') for r in gated['records'])


def test_dota_pass_ok_at_is_carried_across_failed_and_refused_passes():
    ok = {'finished_at': '2026-12-11T10:00:00Z'}
    assert w.pass_ok_at(ok, None) == '2026-12-11T10:00:00Z'
    prev = {'finished_at': '2026-12-11T10:00:00Z', 'ok_at': '2026-12-11T10:00:00Z'}
    assert w.pass_ok_at({'finished_at': '2026-12-11T10:05:00Z', 'failed': 'X'}, prev) == '2026-12-11T10:00:00Z'
    assert w.pass_ok_at({'finished_at': '2026-12-11T10:05:00Z', 'refused': 'memory_admission'}, prev) == '2026-12-11T10:00:00Z'
    # a status from before ok_at existed: its finished_at counts only when that pass succeeded
    assert w.pass_ok_at({'failed': 'X'}, {'finished_at': '2026-12-11T09:00:00Z'}) == '2026-12-11T09:00:00Z'
    assert w.pass_ok_at({'failed': 'X'}, {'finished_at': '2026-12-11T09:00:00Z', 'failed': 'Y'}) is None
    assert w.pass_ok_at({'failed': 'X'}, None) is None


def test_dota_pass_status_file_is_read_with_its_true_time(tmp_path, monkeypatch):
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path))
    est.reset()
    assert est.read_pass()['ok_at'] is None                                     # no file: no known success
    (tmp_path / 'pass_status.json').write_text(json.dumps({'finished_at': '2026-12-11T10:05:00Z', 'failed': 'X',
                                                           'ok_at': '2026-12-11T10:00:00Z'}))
    assert est.read_pass()['ok_at'] == '2026-12-11T10:00:00Z'
    (tmp_path / 'pass_status.json').write_text('{broken')
    _set_pass('2026-12-11T10:00:00Z')
    est._pass_refresh()
    assert est._S['pass']['ok_at'] == '2026-12-11T10:00:00Z'                     # unreadable now: the last good read stays
    est.reset()


# ------------------------------------------------------------------------------------------------------------- LoL moneylines

class _Srv:
    def __init__(self, folder):
        self.LOL_CENTER = folder

    def shared(self, key, fn, ttl=None):
        return fn()[:2]


def _ml(folder, observed, start):
    doc = {"league": "lol", "observed_at": observed, "games": [
        {"id": "m1", "teams": ["Alpha", "Beta"], "start": start, "seen_at": observed,
         "quotes": [{"source": "Polymarket", "kind": "midpoint", "prices": [0.6, 0.4]}]}]}
    (folder / "moneylines.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


def test_lol_moneylines_past_the_limit_are_hidden(tmp_path):
    soon = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    observed = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    _ml(tmp_path, observed, soon)
    st, body = workspace_game_books.moneylines(_Srv(tmp_path), "lol")
    doc = json.loads(body)
    assert st == 200 and doc["games"] == [] and doc["observed_at"] == observed      # true time kept, nothing offered


def test_lol_moneylines_fresh_are_unchanged_and_started_games_leave(tmp_path):
    soon = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    observed = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    _ml(tmp_path, observed, soon)
    st, body = workspace_game_books.moneylines(_Srv(tmp_path), "lol")
    doc = json.loads(body)
    assert st == 200 and [g["id"] for g in doc["games"]] == ["m1"] and "pick" in doc["games"][0]
    gone = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    _ml(tmp_path, observed, gone)
    assert json.loads(workspace_game_books.moneylines(_Srv(tmp_path), "lol")[1])["games"] == []
