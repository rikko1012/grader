"""Private, bounded replay. Exact apps stay separate. A late correction never rewrites the first receipt."""
import json
import sqlite3

import pytest

from sports import paired_evidence as pe
from sports.model import shown
from sports.tests.test_paired_evidence import request


FID = "fc-" + "a" * 24
T = "2026-12-18T19:12:00Z"
W = "2026-12-18T19:13:00Z"


def _seed():
    p = shown.path()
    p.parent.mkdir(exist_ok=True, parents=True)
    with sqlite3.connect(p) as db:
        db.execute(shown.SCHEMA)
        db.execute("INSERT INTO shown VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (FID, "nba", "points", 20.5, .58, .42, 0, None, None, None, "v", "x", T))
    row = dict(forecast_id=FID, record_id="rec1", platform="underdog", league="nba", stat="points",
               line=20.5, side="over", grade="B", chance=.58, p_win=.58, p_loss=.42,
               p_over=.58, p_under=.42, p_push=0, offered=[True, True], detail="PRIVATE",
               versions={"as": "sh-2", "cal": "v", "private": "PRIVATE"}, shown_at=T)
    shown.record_as_shown([row, dict(row, record_id="rec2", platform="prizepicks"),
                           dict(row, record_id="rec3", source="other")], W)
    shown.append_correction(FID, "rec1", dict(row, chance=.91), "PRIVATE", "2026-12-19T01:00:00Z")
    return p


def test_displays_are_exact_private_bounded_and_read_only():
    p = _seed()
    before = p.read_bytes()
    assert request("member", display_ids=FID)[0] == 403
    code, data = request(display_ids=FID)
    assert code == 200 and data["saved"][FID]["shown_at"] == T
    assert [(r["record_id"], r["platform"], r["corrected"]) for r in data["firsts"]] == [
        ("rec1", "underdog", True), ("rec2", "prizepicks", False)]
    for r in data["firsts"]:
        assert r["shown_at"] == T and r["written_at"] == W and r["chance"] == .58
        assert r["offered"] == [True, True] and r["versions"]["as"] == "sh-2"
    assert "PRIVATE" not in json.dumps(data)
    _, other = request(league="nfl", display_ids=FID)
    assert other["saved"] == {} and other["firsts"] == []
    assert before == p.read_bytes()


@pytest.mark.parametrize("value", ["", "anything", FID + "a", FID + ",", FID + "," + FID,
                                   FID.upper(), FID + "'", FID + "\n", [FID], None,
                                   ",".join("fc-%024x" % i for i in range(49))])
def test_bad_request(value):
    assert request(display_ids=value)[0] == 400


def test_failure_is_distinct_from_an_empty_result(monkeypatch):
    assert request(display_ids=FID, pmf="1")[0] == 400
    assert request(league="nhl", display_ids=FID)[0] == 400
    assert request(display_ids=FID)[0] == 503
    assert not shown.path().exists()
    _seed()
    with monkeypatch.context() as m:
        m.setattr(pe, "MAX_ROWS", 2)
        assert request(display_ids=FID)[0] == 400
    monkeypatch.setattr(pe, "TIME_BUDGET", 0)
    assert request(display_ids=FID)[0] == 503
