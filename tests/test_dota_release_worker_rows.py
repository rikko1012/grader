"""dota-grading-1203 review fix (identity lens major 1, gate lens major 1): the DOTA-REL-1 release rows are read from the
capture-first journal the forecast worker really writes (forecasts.db `forecasts`, lines.db `offer_states` + `reads`), so a
saved Underdog forecast reaches selection as a listed leg. One real worker pass on the worker tests' synthetic data."""
import json
from datetime import timedelta

import dota_capture as cap
import dota_forecast_worker as w
import dota_release_export as X
from gradecore import dota_release as dr
from tests.test_dota_forecast_worker import START, capture, journal, run, state  # noqa: F401
from tests.test_dota_release_export import export, games, players


def _series():
    return {"series_id": "900", "status": "finished", "started_at": START.isoformat(), "ended_at": (START + timedelta(hours=2)).isoformat(),
            "best_of": "3", "score1": "2", "score2": "0"}


def test_a_real_worker_forecast_becomes_a_listed_underdog_leg(tmp_path, journal):  # noqa: F811
    s = state()
    capture([s, state(stat='MAPS 1-2 Fantasy Points', raw='L4', line=40.5)])
    assert run()['written'] == 1
    # the board is read again inside the final hour (same set: a digest-only read row), then the line is gone after the start
    con = cap.lines_db()
    _, listed = cap.listed_now(con, 'underdog', 600)
    cap.record_read(con, 'underdog', (START - timedelta(minutes=20)).isoformat(), [{k: v for k, v in x.items()
                    if k not in ('state_id', 'first_seen_at', 'listed_at')} for x in listed], prev_digest=cap.last_digest(con, 'underdog'))
    reads = con.execute("SELECT listed FROM reads ORDER BY id").fetchall()
    con.close()
    assert reads[-1][0] is None                                             # the final-hour read stored a digest only
    src = export(tmp_path, {"series": [_series()], "games": games(), "game_players": players(kills=(3, 4), others=True)})
    rows, info = X.build(None, src, journal)
    assert info["worker"]["worker_forecasts"] == 1 and info["forecasts"] == 1
    f = next(r for r in rows if r["kind"] == "forecast")
    assert f["platform"] == "underdog" and f["offered_sides"] == ["over"] and f["inputs_ok"] is True
    assert f["cohort"] == w.model_version() and f["cohort_registered"] is True and f["c1_mean"] is not None
    assert f["series_id"] == 900 and f["dltv_player_id"] == 11 and f["revision"] == s["revision"]
    assert sum(r["kind"] == "capture" for r in rows) == 2
    legs, excl = dr.select(rows)
    assert excl == {} and len(legs) == 1 and legs[0]["listing"] == "listed", (legs, excl)
    settled = dr.settle(legs, rows)
    assert settled[0]["status"] == "win" and settled[0]["side"] == "over"            # 3 + 4 = 7 kills over 4.5
    # coverage: the fantasy line was seen but is unsupported; nothing says the job did not run
    s2 = dr.run(rows, tmp_path / "rel", now=None)
    assert s2["coverage"]["excluded"] == {"unsupported_stat": 1} and "no_forecast" not in json.dumps(s2["coverage"])
    assert w.model_version() in s2["cohorts"]


def test_the_export_opens_the_worker_journal_read_only(tmp_path, journal):  # noqa: F811
    capture([state()])
    run()
    before = {p.name: p.read_bytes() for p in journal.glob('*.db')}
    X.worker_rows(journal)
    assert {p.name: p.read_bytes() for p in journal.glob('*.db')} == before
    assert X.worker_rows(tmp_path / 'absent')[0] == []
