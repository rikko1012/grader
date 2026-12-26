"""mw-1220 (sports/new_sports/mlbwnba.py): MLB / WNBA season filter, mw-1 projection, the SPORTS_MLB / SPORTS_WNBA switches,
the member snapshot hook (SHOWN markets only, never a letter). The web tab rule is tests/test_mlbwnba_tabs_1220.py (isolation:
sports tests import no web module)."""
import json
from pathlib import Path
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from sports.new_sports import forecast as fc
from sports.new_sports import history, member, mlbwnba as mw, store

NOW = datetime(2027, 6, 20, 15, 30, tzinfo=timezone.utc)


def iso(d):
    return d.isoformat()


def wrow(pid, eid, start, *, team="AAA", opp="BBB", pts=10, reb=4, ast=3, mins=30, pos="G"):
    return history._row("wnba", "espn", eid, pid, None, team, opp, iso(start), iso(start + timedelta(hours=3)),
                        {"min": mins, "pts": pts, "reb": reb, "ast": ast, "fg3m": 1}, position=pos, starter=True,
                        completed=True)


def mrow(pid, pk, start, *, team=147, opp=111, order="300", pa=4, hits=1, sp=False, bf=None, k=None, home=True):
    stats = {"plate_appearances": pa, "hits": hits, "total_bases": hits, "runs": 0, "rbi": 0, "home_runs": 0} if not sp else \
        {"batters_faced": bf, "pitcher_strikeouts": k, "hits_allowed": 5, "earned_runs": 2, "walks_allowed": 1}
    ctx = {"batting_order": order, "home": home, "completed": True}
    if sp:
        ctx = {"pitcher_started": True, "pitcher_started_source": "x", "home": home, "completed": True}
    return history._row("mlb", "mlb", pk, pid, None, team, opp, iso(start), iso(start + timedelta(hours=4)), stats, **ctx)


# ---------------------------------------------------------------- season filter + switches

def test_spring_training_and_preseason_never_feed_mw1():
    reg = {"event_id": "mlb:mlb:823244", "start": "2026-04-02T23:05:00+00:00"}
    spring_pk = {"event_id": "mlb:mlb:831752", "start": "2026-04-02T23:05:00+00:00"}
    spring_date = {"event_id": "mlb:mlb:823000", "start": "2026-03-10T18:05:00+00:00"}
    post = {"event_id": "mlb:mlb:849799", "start": "2026-10-29T00:00:00+00:00"}
    assert mw.in_season("mlb", reg, {}) and mw.in_season("mlb", post, {})
    assert not mw.in_season("mlb", spring_pk, {}) and not mw.in_season("mlb", spring_date, {})
    # the 2026 spring gamePk range never removes another year's regular-season game
    assert mw.in_season("mlb", {"event_id": "mlb:mlb:831752", "start": "2027-04-10T23:05:00+00:00"}, {})
    assert not mw.in_season("wnba", {"event_id": "wnba:espn:1", "start": "2026-04-28T23:00:00+00:00"}, {})
    assert mw.in_season("wnba", {"event_id": "wnba:espn:1", "start": "2026-05-20T23:00:00+00:00"}, {})
    # an unlisted year: the env names the opening day, else the default month-day
    row = {"event_id": "wnba:espn:1", "start": "2028-05-03T23:00:00+00:00"}
    assert not mw.in_season("wnba", row, {})
    assert mw.in_season("wnba", row, {"SPORTS_WNBA_OPENING": "2028-05-01"})


def test_switches_default_on_and_zero_is_rollback():
    assert mw.on("mlb", {}) and mw.on("wnba", {})
    assert not mw.on("mlb", {"SPORTS_MLB": "0"}) and not mw.on("wnba", {"SPORTS_WNBA": " 0 "})
    assert not mw.on("nba", {})


# ---------------------------------------------------------------- the projection

def _wnba_population(n_players=12, games=10, start=NOW - timedelta(days=30)):
    rows = []
    for p in range(n_players):
        for g in range(games):
            rows.append(wrow(f"P{p}", f"E{g}-{p // 2}", start + timedelta(days=g), team=f"T{p % 4}", opp=f"T{(p + 1) % 4}",
                             pts=8 + p, reb=3 + p % 3, ast=2 + p % 2, mins=24 + p % 6))
    return rows


def test_thin_history_and_missing_minutes_give_no_projection():
    rows = _wnba_population()
    tab = mw.tables("wnba", rows, iso(NOW), {})
    mine = [r for r in rows if r["player_id"] == "wnba:espn:P1"][:4]
    assert mw.project("wnba", "points", mine, tab, at=iso(NOW), env={}) is None
    bad = [dict(r, stats={k: v for k, v in r["stats"].items() if k != "min"}) for r in rows
           if r["player_id"] == "wnba:espn:P1"]
    assert mw.project("wnba", "points", bad, tab, at=iso(NOW), env={}) is None   # missing exposure is never zero
    good = mw.project("wnba", "points", [r for r in rows if r["player_id"] == "wnba:espn:P1"], tab, at=iso(NOW), env={})
    assert good and good["games"] == 10 and abs(sum(good["pmf"]) - 1) < 1e-6 and good["mean"] > 0


def test_inputs_must_start_12h_before_the_forecast():
    rows = _wnba_population()
    late = wrow("P1", "LATE", NOW - timedelta(hours=6), pts=60)
    mine = [r for r in rows if r["player_id"] == "wnba:espn:P1"]
    tab = mw.tables("wnba", rows + [late], iso(NOW), {})
    a = mw.project("wnba", "points", mine, tab, at=iso(NOW), env={})
    b = mw.project("wnba", "points", mine + [late], tab, at=iso(NOW), env={})
    assert a["mean"] == b["mean"]


def test_hitters_count_starts_only_and_a_hittable_starter_raises_hits():
    start = NOW - timedelta(days=60)
    rows = []
    for g in range(40):
        for h in range(12):
            rows.append(mrow(f"H{h}", 822000 + g * 10 + h // 6, start + timedelta(days=g), team=147 if h < 6 else 111,
                             opp=111 if h < 6 else 147, hits=int((g + h) % 3 == 0), home=h < 6))
        rows.append(mrow("SPA", 822000 + g * 10, start + timedelta(days=g), team=111, opp=147, sp=True, bf=25, k=6,
                         home=False))
    # one weak starter who allowed many hits, one stingy
    weak = [mrow("WEAK", 822900 + g, start + timedelta(days=g), team=111, opp=147, sp=True, bf=25, k=4) for g in range(8)]
    tough = [mrow("TOUGH", 822950 + g, start + timedelta(days=g), team=111, opp=147, sp=True, bf=25, k=9) for g in range(8)]
    for r in weak:
        r["stats"]["hits_allowed"] = 12
    for r in tough:
        r["stats"]["hits_allowed"] = 1
    allrows = rows + weak + tough
    tab = mw.tables("mlb", allrows, iso(NOW), {})
    mine = [r for r in rows if r["player_id"] == "mlb:mlb:H1"]
    sub = [mrow("H1", 829000 + g, start + timedelta(days=g, hours=1), order="301", pa=1, hits=0) for g in range(30)]
    p_a = mw.project("mlb", "hits", mine, tab, at=iso(NOW), opp_sp="mlb:mlb:WEAK", home_team=147, env={})
    p_b = mw.project("mlb", "hits", mine + sub, tab, at=iso(NOW), opp_sp="mlb:mlb:WEAK", home_team=147, env={})
    assert p_a["games"] == p_b["games"] == 40                       # pinch-hit cameos (slot 301) are not starts
    assert p_a["mean"] == p_b["mean"]
    p_tough = mw.project("mlb", "hits", mine, tab, at=iso(NOW), opp_sp="mlb:mlb:TOUGH", home_team=147, env={})
    assert p_a["mean"] > p_tough["mean"]
    k = mw.project("mlb", "pitcher_strikeouts", [r for r in rows if r["player_id"] == "mlb:mlb:SPA"], tab, at=iso(NOW),
                   opp_team=147, home_team=147, env={})
    assert k and 0 < k["mean"] < 25


# ---------------------------------------------------------------- the member snapshot hook

def _receipts(root, fid, ident, sport="wnba", stat="pra", line=25.5):
    con = fc._connect(root / fc.DB_NAME)
    with con:
        con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (fid, fc.VERSION, sport, "prizepicks", "o1", ident["event_id"], ident["player_id"], stat,
                     "full_game", line, iso(NOW), iso(NOW + timedelta(hours=4)), "h", "ok",
                     json.dumps({"identity": ident})))
    con.close()


def _doc(stat="pra", letters=False, sport="wnba", line=25.5, fid="nsf-" + "b" * 32):
    pol = {"policy": "ns-gp-1", "letters": letters, "letter": "B" if letters else None, "stake_units": 1.0 if letters else 0,
           "slip_ok": letters, "chosen_side": "over", "chosen_p": 0.6, "label": "B" if letters else "Lean Over", "chances": {}}
    return {"sport": sport, "counts": {}, "rows": [{
        "row_id": "n-" + "a" * 24,
        "offer": {"sport": sport, "platform": "prizepicks", "offer_id": "o1", "stat": stat, "scope": "full_game",
                  "line": line, "variant": "standard", "sides": {"over": {}, "under": {}}},
        "forecast": {"id": fid, "version": fc.VERSION, "artifact_sha256": fc.ARTIFACT_SHA256,
                     "p_over": 0.6, "p_under": 0.4, "p_push": 0.0, "projection": 27.0},
        "policy": pol}]}


def _event_facts(sport_dir, event_id, at, teams=(("1", "T1"), ("2", "T2"))):
    """The pregame schedule fact matchup() reads (the WNBA opponent's history tag)."""
    from sports.new_sports import facts
    facts.append(sport_dir, "wnba", "event", event_id,
                 {"id": event_id, "teams": [{"id": i, "history_tag": t} for i, t in teams]}, at)


IDENT = {"event_id": "wnba:espn:NEXT", "player_id": "wnba:espn:P3", "team_id": "1", "opponent_id": "2",
         "source_start": iso(NOW + timedelta(hours=4))}


@pytest.fixture
def wnba_root(tmp_path, monkeypatch):
    rows = _wnba_population(start=NOW - timedelta(days=40))
    store.append(tmp_path / "wnba" / "history.db", rows)
    _receipts(tmp_path, "nsf-" + "b" * 32, IDENT)
    _event_facts(tmp_path / "wnba", "wnba:espn:NEXT", iso(NOW - timedelta(hours=2)))
    monkeypatch.setattr(mw, "SHOWN", {"mlb": frozenset(), "wnba": frozenset({"pra"})})
    assert mw.refit(tmp_path, NOW, env={}, sports=("wnba",)) == {"wnba": "refit"}       # member.main's spare-time refit
    return tmp_path


def test_shown_market_gets_mw1_chance_and_never_a_letter(wnba_root):
    doc = _doc(letters=True)
    n = mw.attach(wnba_root, "wnba", doc, NOW, env={})
    assert n == 1
    row = doc["rows"][0]
    f = row["forecast"]
    assert f["shown_model"] == "mw-1" and f["base"] == {"p_over": 0.6, "p_under": 0.4, "p_push": 0.0, "projection": 27.0,
                                                        "sample": None}
    assert f["sample"] == 10                                    # review 5: mw-1's own sample (P3's 10 games), not ns-base-3's
    assert set(f["matchup"]) == {"opp", "opp_factor"} and f["matchup"]["opp"] == "T2" and f["matchup"]["opp_factor"] > 0
    assert abs(f["p_over"] + f["p_under"] + f["p_push"] - 1) < 1e-9 and f["p_over"] != 0.6
    assert f["id"] == "nsf-" + "b" * 32 and f["version"] == fc.VERSION          # the join proof is unchanged
    assert row["policy"]["letter"] is None and not row["policy"]["slip_ok"] and row["policy"]["stake_units"] == 0
    assert doc["counts"]["mw1"] == 1 and (wnba_root / "wnba" / mw.TABLES_FILE).is_file()


def test_projection_reused_across_builds_until_ttl(wnba_root, monkeypatch):
    """The member job is a new process every 60 s: the reuse cache is a file beside the tables."""
    assert mw.attach(wnba_root, "wnba", _doc(), NOW, env={}) == 1
    assert (wnba_root / "wnba" / mw.PROJ_FILE).is_file()
    calls = []
    real = mw.project
    monkeypatch.setattr(mw, "project", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert mw.attach(wnba_root, "wnba", _doc(), NOW + timedelta(seconds=60), env={}) == 1 and calls == []
    assert mw.attach(wnba_root, "wnba", _doc(), NOW + timedelta(seconds=mw.PROJ_TTL_S + 61), env={}) == 1 and calls == [1]


def test_first_shown_chance_is_recorded_once_per_line(wnba_root):
    doc = _doc()
    assert mw.attach(wnba_root, "wnba", doc, NOW, env={}) == 1 and doc["counts"]["mw1_shown_new"] == 1
    doc2 = _doc()
    assert mw.attach(wnba_root, "wnba", doc2, NOW + timedelta(seconds=60), env={}) == 1
    assert doc2["counts"]["mw1_shown_new"] == 0
    con = sqlite3.connect(wnba_root / "wnba" / mw.SHOWN_DB)
    rows = con.execute("SELECT forecast_id, stat, line, p_over, base_p_over, model, first_seen FROM shown").fetchall()
    con.close()
    assert len(rows) == 1 and rows[0][:3] == ("nsf-" + "b" * 32, "pra", 25.5) and rows[0][4] == 0.6
    assert rows[0][3] == doc["rows"][0]["forecast"]["p_over"] and rows[0][5] == "mw-1" and rows[0][6] == iso(NOW)


class Clock:
    def __init__(self, t=0.0, step=0.0):
        self.t, self.step = t, step

    def __call__(self):
        self.t += self.step
        return self.t


def test_refit_job_stops_at_its_deadline_keeps_the_last_file_and_cools_down(wnba_root):
    """Review 1: a refit that runs past its deadline stops (row loop / SQLite progress handler), keeps the old file, leaves
    the attempt marker (cool-down doubles per attempt) and no other sport starts in that run."""
    built = json.loads((wnba_root / "wnba" / mw.TABLES_FILE).read_text())["built_at"]
    later = NOW + timedelta(hours=7)                        # past 6 h: a refit is due
    clk = Clock()
    real_view = mw.rows_view

    class Slow:                                             # the archive open succeeds, then the clock jumps past the deadline
        def __init__(self, *a):
            self.cm = real_view(*a)

        def __enter__(self):
            out = self.cm.__enter__()
            clk.t += 100
            return out

        def __exit__(self, *e):
            return self.cm.__exit__(*e)
    mw.rows_view, saved = Slow, mw.rows_view
    try:
        out = mw.refit(wnba_root, later, env={}, deadline=60, clock=clk, sports=("wnba", "mlb"))
    finally:
        mw.rows_view = saved
    assert out == {"wnba": "timeout", "mlb": "no_history"}
    assert json.loads((wnba_root / "wnba" / mw.TABLES_FILE).read_text())["built_at"] == built
    mark = json.loads((wnba_root / "wnba" / "mw1-refit-timeout.json").read_text())
    assert mark["attempts"] == 1
    assert mw.refit(wnba_root, later + timedelta(minutes=5), env={}, sports=("wnba",)) == {"wnba": "cooldown"}
    assert mw.refit(wnba_root, later + timedelta(minutes=20), env={}, sports=("wnba",)) == {"wnba": "refit"}
    assert not (wnba_root / "wnba" / "mw1-refit-timeout.json").exists()            # cleared on success
    assert mw.refit(wnba_root, later + timedelta(hours=1), env={}, sports=("wnba",)) == {"wnba": "fresh"}
    assert mw.refit(wnba_root, later, env={"SPORTS_WNBA": "0"}, sports=("wnba",)) == {"wnba": "off"}


def test_a_killed_refit_also_cools_down_and_backs_off(wnba_root):
    """The marker is written BEFORE the refit: a run the scheduler kills mid-refit leaves it, so the next runs wait
    (15 min, then 30 min after a second unfinished attempt)."""
    later = NOW + timedelta(hours=7)
    d = wnba_root / "wnba"

    def killed(*a, **k):
        assert json.loads((d / "mw1-refit-timeout.json").read_text())["attempts"] == 1
        raise KeyboardInterrupt                             # stands in for the kill: nothing after this line runs
    saved = mw.tables_cached
    mw.tables_cached = killed
    try:
        with pytest.raises(KeyboardInterrupt):
            mw.refit(wnba_root, later, env={}, sports=("wnba",))
    finally:
        mw.tables_cached = saved
    assert mw.refit(wnba_root, later + timedelta(minutes=10), env={}, sports=("wnba",)) == {"wnba": "cooldown"}
    (d / "mw1-refit-timeout.json").write_text(json.dumps({"at": iso(later), "attempts": 2}))
    assert mw.refit(wnba_root, later + timedelta(minutes=20), env={}, sports=("wnba",)) == {"wnba": "cooldown"}
    assert mw.refit(wnba_root, later + timedelta(minutes=31), env={}, sports=("wnba",)) == {"wnba": "refit"}


def test_refit_starts_only_when_the_last_measured_length_fits(wnba_root):
    """Review 1: the uninterruptible archive open is never started late - REFIT_EST_X x the last measured refit
    (REFIT_EST_S before one) must fit before the deadline, else 'deferred' and nothing is written."""
    d = wnba_root / "wnba"
    doc = json.loads((d / mw.TABLES_FILE).read_text())
    assert mw._num(doc["refit_s"])                          # measured on every refit
    later = NOW + timedelta(hours=7)
    doc["refit_s"] = 40.0
    (d / mw.TABLES_FILE).write_text(json.dumps(doc))
    assert mw.refit(wnba_root, later, env={}, deadline=49.0, clock=Clock(0.0), sports=("wnba",)) == {"wnba": "deferred"}
    assert not (d / "mw1-refit-timeout.json").exists() and json.loads((d / mw.TABLES_FILE).read_text())["refit_s"] == 40.0
    assert mw.refit(wnba_root, later, env={}, deadline=51.0, clock=Clock(0.0), sports=("wnba",)) == {"wnba": "refit"}
    # past the deadline before the open: nothing is opened (tables_cached guard)
    counts = {}
    assert mw.tables_cached(d, "wnba", later + timedelta(hours=7), counts, {}, deadline=1.0, clock=Clock(5.0)) is not None
    assert counts == {"mw1_refit_timeout": 1}


def test_job_deadline_ends_before_the_scheduler_kill():
    assert mw.job_deadline(100.0, {}) == 100.0 + 90 - mw.JOB_KILL_MARGIN_S
    assert mw.job_deadline(100.0, {"SPORTS_JOB_NEW_SPORTS_MEMBER_TIMEOUT_S": "60"}) == 140.0
    assert mw.job_deadline(100.0, {"SPORTS_JOB_NEW_SPORTS_MEMBER_TIMEOUT_S": "600"}) == 170.0   # never longer than 90


def test_sqlite_query_stops_at_the_deadline(tmp_path, monkeypatch):
    """The window query itself is interruptible: with the Python row checks out of the way (tables() replaced by a bare
    read of the rows), only the SQLite progress handler can stop it - and it does, once the clock passes the deadline."""
    rows = _wnba_population(n_players=40, games=30)
    store.append(tmp_path / "wnba" / "history.db", rows)
    reads = []

    def bare(sport, src, at, env=None, **k):
        for _ in range(200):
            reads.append(sum(1 for _ in src()))
        return {"prior": {"x": 1}, "rows": 0}
    monkeypatch.setattr(mw, "tables", bare)
    clk = Clock(step=1.0)                                   # every clock read = 1 s later
    counts = {}
    assert mw.tables_cached(tmp_path / "wnba", "wnba", NOW, counts, {}, deadline=3.0, clock=clk) is None
    assert counts.get("mw1_refit_timeout") == 1 and not (tmp_path / "wnba" / mw.TABLES_FILE).exists()
    assert len(reads) < 200
    n, counts = len(reads), {}                              # no deadline: the same reads all finish
    assert mw.tables_cached(tmp_path / "wnba", "wnba", NOW, counts, {}, clock=Clock(step=1.0)) is not None
    assert len(reads) == n + 200 and set(reads) == {len(rows)} and counts.get("mw1_tables_refit") == 0


def test_matchup_reads_the_real_schedule_facts(tmp_path):
    from sports.new_sports import entities, facts
    at = iso(NOW - timedelta(hours=3))
    mlb_body = {"dates": [{"games": [{"gamePk": 900001, "gameDate": iso(NOW + timedelta(hours=4)),
                                      "status": {"abstractGameState": "Preview"}, "gameNumber": 1, "doubleHeader": "N",
                                      "venue": {"id": 1, "name": "Park"},
                                      "teams": {"away": {"team": {"id": 147, "name": "New York Yankees", "abbreviation": "NYY"},
                                                         "probablePitcher": {"id": 543037, "fullName": "A"}},
                                                "home": {"team": {"id": 111, "name": "Boston Red Sox", "abbreviation": "BOS"},
                                                         "probablePitcher": {"id": 605400, "fullName": "B"}}}}]}]}
    ev = entities.schedule(mlb_body, "mlb", at)[0]
    facts.append(tmp_path / "mlb", "mlb", "event", ev["id"], ev, at)
    ident = {"event_id": "mlb:mlb:900001", "team_id": 147, "opponent_id": 111}
    assert mw.matchup("mlb", tmp_path / "mlb", ident, NOW) == (111, "mlb:mlb:605400", 111)
    assert mw.matchup("mlb", tmp_path / "mlb", ident, NOW, detail=True) == (111, "mlb:mlb:605400", 111, "B")
    ident_home = {"event_id": "mlb:mlb:900001", "team_id": 111, "opponent_id": 147}
    assert mw.matchup("mlb", tmp_path / "mlb", ident_home, NOW) == (147, "mlb:mlb:543037", 111)
    espn = {"events": [{"id": "401", "date": iso(NOW + timedelta(hours=4)), "season": {"year": 2027},
                        "competitions": [{"id": "401", "date": iso(NOW + timedelta(hours=4)), "status": {"type": {"state": "pre"}},
                                          "competitors": [
                                              {"homeAway": "home", "team": {"id": "3", "abbreviation": "DAL", "displayName": "Dallas Wings"}},
                                              {"homeAway": "away", "team": {"id": "20", "abbreviation": "ATL", "displayName": "Atlanta Dream"}}]}]}]}
    ev = entities.schedule(espn, "wnba", at)[0]
    facts.append(tmp_path / "wnba", "wnba", "event", ev["id"], ev, at)
    assert mw.matchup("wnba", tmp_path / "wnba", {"event_id": ev["id"], "team_id": "3", "opponent_id": "20"}, NOW)[0] == "ATL"
    # unknown event: no factor input (never a guess)
    assert mw.matchup("mlb", tmp_path / "mlb", {"event_id": "mlb:mlb:1", "team_id": 147, "opponent_id": 111}, NOW)[1:] == (None, None)


def test_shown_markets_are_the_walk_forward_passes():
    assert mw.SHOWN["mlb"] == {"hits", "hits_runs_rbi", "runs", "rbi", "home_runs", "pitcher_strikeouts", "hits_allowed"}
    assert mw.SHOWN["wnba"] == {"assists", "pa", "pr", "pra"}
    assert not ({"total_bases", "earned_runs", "walks_allowed", "pitcher_outs"} & mw.SHOWN["mlb"])


def test_rollback_and_unlisted_markets_keep_the_ns_base_3_row(wnba_root):
    for env, stat in (({"SPORTS_WNBA": "0"}, "pra"), ({}, "points")):
        doc = _doc(stat=stat, letters=True)
        before = json.dumps(doc, sort_keys=True)
        assert mw.attach(wnba_root, "wnba", doc, NOW, env=env) == 0
        assert json.dumps(doc, sort_keys=True) == before


def test_no_history_or_no_time_keeps_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "SHOWN", {"mlb": frozenset(), "wnba": frozenset({"pra"})})
    doc = _doc()
    before = json.dumps(doc["rows"], sort_keys=True)
    assert mw.attach(tmp_path, "wnba", doc, NOW, env={}) == 0
    assert json.dumps(doc["rows"], sort_keys=True) == before
    assert doc["counts"]["mw1_unavailable"] == "no_tables"


def test_member_build_never_refits_and_reuses_a_file_up_to_24h(wnba_root):
    (wnba_root / "wnba" / mw.TABLES_FILE).unlink()
    doc = _doc()
    assert mw.attach(wnba_root, "wnba", doc, NOW, env={}) == 0                      # no file: no refit inside the build
    assert doc["counts"]["mw1_refit_deferred"] == 1 and not (wnba_root / "wnba" / mw.TABLES_FILE).exists()
    assert mw.refit(wnba_root, NOW, env={}, sports=("wnba",)) == {"wnba": "refit"}
    later = NOW + timedelta(hours=8)                                                 # past 6 h, inside 24 h
    # Keep the same upcoming fixture valid for both population cache checks.
    fid = "nsf-" + "e" * 32
    _receipts(wnba_root, fid, dict(IDENT, event_id="wnba:espn:LATER", source_start=iso(NOW + timedelta(hours=36))))
    _event_facts(wnba_root / "wnba", "wnba:espn:LATER", iso(NOW))
    doc = _doc(fid=fid)
    assert mw.attach(wnba_root, "wnba", doc, later, env={}) == 1 and "mw1_tables_refit" not in doc["counts"]
    doc = _doc(fid=fid)
    assert mw.attach(wnba_root, "wnba", doc, NOW + timedelta(hours=25), env={}) == 0      # older than 24 h: not served


def test_streaming_tables_accept_a_list_or_a_reader():
    rows = _wnba_population()
    a = mw.tables("wnba", rows, iso(NOW), {})
    b = mw.tables("wnba", lambda: iter(rows), iso(NOW), {})
    assert a == b and a["rows"] == len(rows) and a["prior"]["points|G"] > 0


def test_end_to_end_member_job_shows_mw1_and_reads_back(tmp_path, monkeypatch):
    """The real member job (member.run -> write -> read_snapshot) on a joined WNBA receipt: the written row carries mw-1's
    chance, the receipt's own numbers in forecast.base, the receipt id / version, and no letter / stake / slip."""
    from sports.tests import test_new_sports_member_1211 as M
    M.clock()
    member._READ.clear(); member._BOARD.clear()
    wall = M.NOW
    rows = [wrow(f"P{p}", f"E{g}-{p // 2}", wall - timedelta(days=30 - g), team=f"T{p % 4}", opp=f"T{(p + 1) % 4}",
                 pts=8 + p, reb=3 + p % 3, ast=2 + p % 2, mins=24 + p % 6) for p in range(12) for g in range(10)]
    store.append(tmp_path / "wnba" / "history.db", rows)
    assert mw.refit(tmp_path, wall, env={}, sports=("wnba",)) == {"wnba": "refit"}
    o = M.offer(stat="pra", line=25.5)
    ident = dict(M.proof(o), player_id="wnba:espn:P3", team_id="1", opponent_id="2")
    _event_facts(tmp_path / "wnba", ident["event_id"], iso(wall - timedelta(hours=1)))
    M.put(tmp_path, M.receipt(o, p_over=0.7, ident=ident))
    M.offers_file(tmp_path, "wnba", [o])
    out = member.run(tmp_path, env=M.on("wnba"), sports=["wnba"])
    assert out["sports"]["wnba"]["status"] == "ok" and out["sports"]["wnba"]["counts"].get("mw1") == 1, out
    doc = member.read_snapshot(tmp_path, "wnba", datetime.now(timezone.utc), cache=False)
    row = next(r for r in doc["rows"] if "forecast" in r)
    f = row["forecast"]
    assert f["shown_model"] == "mw-1" and f["base"]["p_over"] == 0.7 and f["p_over"] != 0.7
    assert f["version"] == fc.VERSION and f["id"] == row["join"]["forecast_receipt_id"]
    assert abs(f["p_over"] + f["p_under"] + f["p_push"] - 1) < 1e-9
    pol = row["policy"]
    assert pol["letter"] is None and pol["slip_ok"] is False and not pol.get("stake_units") and pol["label"] == "Model estimate"
    with sqlite3.connect(tmp_path / "wnba" / mw.SHOWN_DB) as con:
        assert con.execute("SELECT p_over, base_p_over FROM shown").fetchall() == [(f["p_over"], 0.7)]
    member._READ.clear(); member._BOARD.clear()


def test_archived_rows_feed_the_tables_like_live_rows(tmp_path, monkeypatch):
    """store_rows reads through source_archive.view: the forced union copy gives the same tables as the plain live read."""
    from sports.new_sports import source_archive as sa
    rows = _wnba_population()
    store.append(tmp_path / "wnba" / "history.db", rows)
    path = tmp_path / "wnba" / "history.db"
    plain = mw.tables("wnba", mw.store_rows(path, "wnba", "2026-01-01", iso(NOW + timedelta(days=1))), iso(NOW), {})
    monkeypatch.setattr(sa, "FORCE_COPY", True)
    forced = mw.tables("wnba", mw.store_rows(path, "wnba", "2026-01-01", iso(NOW + timedelta(days=1))), iso(NOW), {})
    plain.pop("built_at", None); forced.pop("built_at", None)
    assert plain == forced and plain["prior"]


def test_member_build_hook_is_delimited_and_optional():
    src = (member.__file__)
    text = open(src, encoding="utf-8").read()
    assert text.count("# mw-1220 (mlb-wnba-1220)") == 2 and text.count("# /mw-1220") == 2      # the build hook + the refit
    refit = text[text.index("# mw-1220 (mlb-wnba-1220) refit"):text.index("# /mw-1220 refit")]
    # review 1: after publication and the unguarded listed_research step (11 s budget), before the spare-time steps,
    # with the kill-derived deadline and the gates
    assert text.index("listed_research.run") < text.index("# mw-1220 (mlb-wnba-1220) refit") < text.index("period_trials.run")
    assert "job_deadline(started)" in refit and "member_on(s)" in refit and '.get("rows")' in refit
    hunk = text[text.index("# mw-1220 (mlb-wnba-1220)"):text.index("# /mw-1220")]
    assert "except Exception" in hunk and 'sport in ("mlb", "wnba")' in hunk


def test_protocol_pin():
    assert "46c4932c" in mw.__doc__


def test_rows_outside_the_tested_games_keep_the_ns_base_3_row(wnba_root, monkeypatch):
    """Review 3: a preseason / spring line (the receipt's own start) and an opponent that is not a club in the tables
    (All-Star squad, unknown tag) keep their ns-base-3 row - mw-1 was never scored there."""
    _receipts(wnba_root, "nsf-" + "d" * 32, dict(IDENT, source_start="2027-04-28T23:00:00+00:00"))   # WNBA preseason
    doc = _doc(fid="nsf-" + "d" * 32)
    before = json.dumps(doc["rows"], sort_keys=True)
    assert mw.attach(wnba_root, "wnba", doc, NOW, env={}) == 0 and doc["counts"]["mw1_out_of_season"] == 1
    assert json.dumps(doc["rows"], sort_keys=True) == before
    _receipts(wnba_root, "nsf-" + "e" * 32, dict(IDENT, event_id="wnba:espn:ASG"))
    _event_facts(wnba_root / "wnba", "wnba:espn:ASG", iso(NOW - timedelta(hours=2)), teams=(("1", "T1"), ("2", "TEAMX")))
    doc = _doc(fid="nsf-" + "e" * 32)
    before = json.dumps(doc["rows"], sort_keys=True)
    assert mw.attach(wnba_root, "wnba", doc, NOW, env={}) == 0 and doc["counts"]["mw1_no_club_opponent"] == 1
    assert json.dumps(doc["rows"], sort_keys=True) == before


def test_schedule_facts_are_read_once_per_event_not_per_row(wnba_root, monkeypatch):
    """Review 2: matchup() (a pregame.db view) runs once per (event, team, opponent) per build, however many rows."""
    monkeypatch.setattr(mw, "SHOWN", {"mlb": frozenset(), "wnba": frozenset({"pra", "pa", "pr"})})
    doc = _doc()
    base_row = doc["rows"][0]
    doc["rows"] = [json.loads(json.dumps(dict(base_row, offer=dict(base_row["offer"], stat=st, line=ln))))
                   for st in ("pra", "pa", "pr") for ln in (20.5, 25.5)]
    calls = []
    real = mw.matchup
    monkeypatch.setattr(mw, "matchup", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert mw.attach(wnba_root, "wnba", doc, NOW, env={}) == 6 and len(calls) == 1


def test_mlb_rows_with_real_format_ids_are_shown(tmp_path, monkeypatch):
    """MLB end to end through attach with the production id shapes: receipt event 'mlb:mlb:<gamePk>', StatsAPI team ids
    (the same space as the history rows' team), probable starters from the real schedule parser."""
    from sports.new_sports import entities, facts
    start = NOW - timedelta(days=41)                        # H1 started daily through 2 days ago: a regular starter
    rows = []
    for g in range(40):
        for h in range(12):
            rows.append(mrow(f"H{h}", 822000 + g * 10 + h // 6, start + timedelta(days=g), team=147 if h < 6 else 111,
                             opp=111 if h < 6 else 147, hits=int((g + h) % 3 == 0), home=h < 6))
        rows.append(mrow("SPA", 822000 + g * 10, start + timedelta(days=g), team=111, opp=147, sp=True, bf=25, k=6,
                         home=False))
    store.append(tmp_path / "mlb" / "history.db", rows)
    (tmp_path / "mlb" / "rosters").mkdir(parents=True)
    (tmp_path / "mlb" / "rosters" / "111.json").write_text(json.dumps({"players": [
        {"id": "mlb:mlb:SPA", "role": "P", "context": {"throws": "R"}},
        {"id": "mlb:mlb:605400", "role": "P", "context": {"throws": "L", "bats": "L"}},
        {"id": "mlb:mlb:H7", "role": "1B", "context": {"throws": "L"}}]}))
    assert mw.refit(tmp_path, NOW, env={}, sports=("mlb",)) == {"mlb": "refit"}
    body = {"dates": [{"games": [{"gamePk": 900001, "gameDate": iso(NOW + timedelta(hours=4)),
                                  "status": {"abstractGameState": "Preview"}, "gameNumber": 1, "doubleHeader": "N",
                                  "venue": {"id": 1, "name": "Park"},
                                  "teams": {"away": {"team": {"id": 147, "name": "New York Yankees", "abbreviation": "NYY"},
                                                     "probablePitcher": {"id": 543037, "fullName": "Away Starter"}},
                                            "home": {"team": {"id": 111, "name": "Boston Red Sox", "abbreviation": "BOS"},
                                                     "probablePitcher": {"id": 605400, "fullName": "Home Starter"}}}}]}]}
    ev = entities.schedule(body, "mlb", iso(NOW - timedelta(hours=3)))[0]
    facts.append(tmp_path / "mlb", "mlb", "event", ev["id"], ev, iso(NOW - timedelta(hours=3)))
    ident = {"event_id": "mlb:mlb:900001", "player_id": "mlb:mlb:H1", "team_id": 147, "opponent_id": 111,
             "source_start": iso(NOW + timedelta(hours=4))}
    _receipts(tmp_path, "nsf-" + "c" * 32, ident, sport="mlb", stat="hits", line=0.5)
    doc = _doc(stat="hits", sport="mlb", line=0.5, fid="nsf-" + "c" * 32)
    assert mw.attach(tmp_path, "mlb", doc, NOW, env={}) == 1, doc["counts"]
    f = doc["rows"][0]["forecast"]
    assert f["shown_model"] == "mw-1" and f["sample"] == 40
    mu = f["matchup"]
    assert mu["opp_sp"] == "mlb:mlb:605400" and mu["opp_sp_name"] == "Home Starter" and mu["home_team"] == "111"
    assert mu["opp_factor"] > 0 and mu["park_factor"] > 0
    # review 4: pitcher-hand split, research only (weight 0): H1 started all 40 games against SPA (throws R); today's
    # probable starter throws L; hands never guessed (no L games -> no L entry); a position player is not a pitcher hand
    assert mu["opp_sp_throws"] == "L" and set(mu["split"]) == {"R"} and mu["split"]["R"]["games"] == 40
    tab = json.loads((tmp_path / "mlb" / mw.TABLES_FILE).read_text())
    assert tab["throws"] == {"mlb:mlb:SPA": "R", "mlb:mlb:605400": "L"}
    no_split = dict(tab, throws={})
    hist = [r for r in rows if r["player_id"] == "mlb:mlb:H1"]
    assert mw.hand_split("mlb", "hits", hist, no_split, at=iso(NOW), env={}) is None
    with_split = mw.hand_split("mlb", "hits", hist, tab, at=iso(NOW), env={})
    assert with_split["R"]["avg"] == round(sum(r["stats"]["hits"] for r in hist) / 40, 3)
    p1 = mw.project("mlb", "hits", hist, tab, at=iso(NOW), opp_sp="mlb:mlb:605400", home_team=111, env={})
    p2 = mw.project("mlb", "hits", hist, dict(tab, throws={}, sp_of={}), at=iso(NOW), opp_sp="mlb:mlb:605400",
                    home_team=111, env={})
    assert p1["pmf"] == p2["pmf"]                                   # weight 0: the split never moves the chance
    # review 7: a hitter without >= 10 starts in the last 14 days keeps the ns-base-3 row
    assert mw.regular_starter("mlb", hist, iso(NOW), {})
    assert not mw.regular_starter("mlb", hist, iso(NOW + timedelta(days=10)), {})      # last start 12 days before
    assert mw.regular_starter("wnba", [], iso(NOW), {})
    for f_ in (tmp_path / "mlb").glob("mw1-proj*"):
        f_.unlink()
    assert mw.refit(tmp_path, NOW + timedelta(days=10), env={}, sports=("mlb",)) == {"mlb": "refit"}
    # The first fixture already started. Check the role gate on a fresh
    # pregame receipt for the same player and opponent ten days later.
    later = NOW + timedelta(days=10)
    body["dates"][0]["games"][0].update(gamePk=900002, gameDate=iso(later + timedelta(hours=4)))
    ev = entities.schedule(body, "mlb", iso(later - timedelta(hours=3)))[0]
    facts.append(tmp_path / "mlb", "mlb", "event", ev["id"], ev, iso(later - timedelta(hours=3)))
    _receipts(tmp_path, "nsf-" + "d" * 32, dict(ident, event_id=ev["id"], source_start=ev["start"]),
              sport="mlb", stat="hits", line=0.5)
    doc = _doc(stat="hits", sport="mlb", line=0.5, fid="nsf-" + "d" * 32)
    assert mw.attach(tmp_path, "mlb", doc, NOW + timedelta(days=10), env={}) == 0, doc["counts"]
    assert doc["counts"]["mw1_not_regular"] == 1 and "shown_model" not in doc["rows"][0]["forecast"]
    assert "mw1_no_matchup" not in doc["counts"] and "mw1_no_club_opponent" not in doc["counts"]
    # a spring-training gamePk (2026 range) on a regular-season date stays ns-base-3
    assert not mw.in_season("mlb", {"start": "2026-04-02T23:05:00+00:00", "event_id": "mlb:mlb:831752"}, {})


def test_mlb_roster_parse_keeps_handedness_when_hydrated():
    """review 4: the existing roster request hydrates person (batSide / pitchHand, shape checked on a real StatsAPI response
    2026-12-20); without it the player dict is unchanged (no key, never a guess)."""
    from sports.new_sports import entities
    body = {"roster": [{"person": {"id": 1, "fullName": "A P", "pitchHand": {"code": "L", "description": "Left"},
                                   "batSide": {"code": "S", "description": "Switch"}},
                        "position": {"abbreviation": "P"}, "status": {"code": "A"}, "jerseyNumber": "1"},
                       {"person": {"id": 2, "fullName": "B Q"}, "position": {"abbreviation": "C"}}]}
    a, b = entities.roster(body, "mlb", 111, iso(NOW))
    assert a["context"]["throws"] == "L" and a["context"]["bats"] == "S"
    assert "throws" not in b["context"] and "bats" not in b["context"]
    src = open(Path(entities.__file__).with_name("discover.py"), encoding="utf-8").read()
    assert "roster?rosterType=active&hydrate=person" in src
