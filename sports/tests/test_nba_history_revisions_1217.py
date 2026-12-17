"""Read the private NBA combination ledger through a fixed stat-correction watermark."""
from contextlib import closing
import json
import sqlite3

import pytest

from forecast_feedback import opportunity as op, recheck_results, workload_evidence as evidence
from scripts import opportunity_report
from sports.tests import test_nba_p1_receipt_1217 as p1


def _correct(db, stat, observed, value):
    with closing(sqlite3.connect(db)) as con, con:
        con.executescript(recheck_results.SCHEMA)
        update = dict(available=observed, actual=value, result_sources=[
            dict(stat=part, record_id=f"{part}-{value}", observed_at=observed)
            for part in p1.receipt.MARKETS[stat]])
        con.execute("INSERT INTO fwd_stat_observations(sport,event,player,stat,seen,payload)"
                    " VALUES (?,?,?,?,?,?)",
                    ("nba", p1.EVENT, p1.PLAYER, stat, observed, json.dumps(update)))


def _finish(tmp_path, first):
    pages = [first]
    while pages[-1]["next"]:
        assert len(pages) < 8
        status, page = evidence.response(tmp_path, "nba", dict(basis="history", cursor=pages[-1]["next"]))
        assert status == 200, page
        pages.append(page)
    now = op.ts("2026-12-16T01:00:00Z")
    facts = list(opportunity_report._verify(pages, now))
    assert len(facts) == len({(f['batch'], f['seq']) for f in facts}) == 8
    return {f["row"]["stat"]: opportunity_report._result(f, now) for f in facts}


def test_same_history_export_with_new_corrections_between_pages(tmp_path, monkeypatch):
    setup = p1._setup(tmp_path, monkeypatch)
    p1._files(tmp_path)
    assert p1._run(setup)["written"] == 8
    p1._settle(setup, monkeypatch)
    rows = p1._page(tmp_path)["rows"]
    stat = next(f["row"]["stat"] for f in rows[1:] if f["row"]["stat"] in p1.receipt.MARKETS)
    monkeypatch.setattr(evidence, "LIMIT", 1)
    original = p1._page(tmp_path)
    _correct(setup[2], stat, "2026-12-15T23:30:00Z", 22)
    first = p1._page(tmp_path)
    _correct(setup[2], stat, "2026-12-15T23:40:00Z", 23)
    assert _finish(tmp_path, original)[stat]["actual"] == 21
    frozen = _finish(tmp_path, first)
    assert frozen[stat]["actual"] == 22 and frozen[stat]["correction_seq"] == 1
    assert all(r["verified"] and (k == stat or r["actual"] == 21) for k, r in frozen.items())
    assert _finish(tmp_path, p1._page(tmp_path))[stat]["actual"] == 23


def test_nba_history_with_reserved_zero_and_corrections():
    token = evidence._next(["nba", "history", 13429, 19190, 48, 0, 13])
    assert evidence._cursor("nba", "history", token) == (13429, 19190, 48, 0, 13)
    for target in (("nfl", "line"), ("nba", "production"), ("nhl", "history")):
        with pytest.raises(ValueError):
            evidence._cursor(*target, token)


@pytest.mark.parametrize("sport,basis,extra", [
    ("nba", "history", [1, 13]), ("nba", "history", [0]), ("nba", "history", [0, 0]),
    ("nba", "history", [0, -1]), ("nba", "history", [False, 5]), ("nba", "history", [0, True]),
    ("nba", "history", [0, 1 << 63]), ("nba", "history", [0, 1, 1]), ("nfl", "line", [0, 13]),
    ("nfl", "history", [0, 13]), ("nba", "period", [0, 13]), ("nhl", "history", [0, 13]),
])
def test_history_cannot_enable_price_rechecks_or_cross_protocols(sport, basis, extra):
    token = evidence._next([sport, basis, 100, 100, 48, *extra])
    with pytest.raises(ValueError):
        evidence._cursor(sport, basis, token)
