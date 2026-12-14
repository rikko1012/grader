"""Archive access requires fresh proof for the exact series or ESPN game."""
import json

import pytest
from requests.exceptions import SSLError

from scripts import github_sport_backfill as worker
from sports import expansion_exchanges, net
from sports.new_sports import automatic, collect
from sports.tests.test_cod_tournament_evidence_1214 import qualifier, verify
from sports.tests.test_kalshi_pace_1213 import clock


def winter(code, length=3):
    c = qualifier("EMEA")
    start, end, name = {
        181: ("2026-01-30", "2026-02-01", "CDC Dallas Open"),
        208: ("2026-01-24", "2026-01-26", "COD CLASH 1")}[code]
    c.tournament.update(id=code, name=name, start_date=start, end_date=end)
    c.detail["events"] = dict(c.tournament)
    for row in (c.detail, c.scheduled):
        row.update(event_id=code, datetime=start+"T23:00:00Z", best_of=length,
                   team_2_score=length//2+1)
    return c


@pytest.mark.parametrize("code, length", [(181, 3), (181, 5), (208, 3)])
def test_no_player_grade_implied(tmp_path, code, length):
    c = winter(code, length)
    score = verify(tmp_path, c)
    assert score["reason"] == "series_score_without_map_boxes"
    assert score["scores"] == [0, length//2+1] and "players" not in score
    c.detail["games"] = [dict(id=5)]
    assert verify(tmp_path, c) is None
    c.detail["games"] = []
    c.scheduled.pop("loser_next_match_id")
    assert verify(tmp_path, c) is None


def test_calendar_and_event_identity(tmp_path):
    for code, length in ((181,7), (208,5), (208,7)):
        assert verify(tmp_path, winter(code, length)) is None
    c = winter(181)
    c.tournament["start_date"] = "2026-01-31"
    assert verify(tmp_path, c) is None
    c = winter(208)
    c.detail["events"]["name"] += " New"
    assert verify(tmp_path, c) is None
    c = winter(208)
    c.detail["winner_id"] = c.detail["team_1_id"]
    assert verify(tmp_path, c) is None
    c.scheduled["winner_id"] = c.detail["winner_id"]
    result = verify(tmp_path, c)
    assert result["reason"] == "series_winner_conflict"
    assert result["reported_scores"] == [0,2] and "scores" not in result
    c.detail["winner_id"] = c.scheduled["winner_id"] = 999999
    assert verify(tmp_path, c) is None


def test_short_final_kept_as_unresolved_conflict(tmp_path):
    c = winter(208, 7)
    for row in (c.scheduled, c.detail):
        row.update(winner_next_match_id=None, loser_next_match_id=None,
                   team_2_score=1, round=dict(id=3, name="Grand Finals", stage="playoffs",
                                             bracket_side="grand_final"))
    result = verify(tmp_path, c)
    assert result["reason"] == "series_format_conflict"
    assert result["reported_scores"] == [0,1] and "scores" not in result
    c.scheduled["round"]["name"] = "Finals"
    assert verify(tmp_path, c) is None


def test_history_starts_with_a_shared_cap(clock, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS","true")
    monkeypatch.setenv("SCOUT_HISTORY_PACE_1214","1")
    first = clock.t
    for _ in range(4):
        clock.call()
    with pytest.raises(net.HttpError) as err:
        clock.call()
    assert err.value.held and err.value.not_before == first+60
    assert len(clock.sent) == 4
    clock.t = first+60
    clock.call()
    assert len(clock.sent) == 5


def exchange(series, error=0, held=False):
    errors = ["HttpError"] if error else []
    data = (dict(failures=[dict(venue="kalshi",series=series,error="HttpError",held=held,status=error)])
            if error else dict(verified_series=[series]))
    return dict(storage="ok",records=4,errors=errors,source_errors=[],
                sources=dict(exchanges=dict(errors=errors,ok=1,detail=data)))


def update(tracker, sport, record):
    tracker.update(sport, record, worker.outcome(sport, record))


def test_exchange_must_be_reached_on_same_sport_and_series():
    t = worker.SourceRetries()
    update(t,"soccer",exchange("KXJLEAGUEGAME",429))
    update(t,"soccer",exchange("KXJLEAGUEGAME",429))
    update(t,"tennis",exchange("KXJLEAGUEGAME"))
    update(t,"soccer",exchange("KXLALIGAGAME"))
    update(t,"soccer",exchange("KXJLEAGUEGAME",429,True))
    update(t,"soccer",dict(exchange("KXJLEAGUEGAME"),storage="backfill_paused"))
    assert t.recovered == 0 and t.pending()[0]["batches"] == 2
    update(t,"soccer",exchange("KXJLEAGUEGAME"))
    update(t,"soccer",exchange("KXJLEAGUEGAME"))
    assert t.recovered == 2 and not t.pending()


def test_unrelated_errors_are_never_forgiven():
    t = worker.SourceRetries()
    for report in (dict(exchange("KX",429),errors=["HttpError","ValueError"]),
                   dict(exchange("KX",429),source_errors=["summary"]),
                   exchange("KX",403), exchange("KX",429,True)):
        update(t,"soccer",report)
    update(t,"soccer",exchange("KX"))
    assert not t.recovered and not t.pending()


@pytest.mark.parametrize("body", [None,{},{"error":"oops"},{"events":[None]}])
def test_missing_series_is_no_receipt(tmp_path,monkeypatch,body):
    monkeypatch.setattr(expansion_exchanges,"KALSHI_SERIES",{"soccer":{"KX":"esp.1"}})
    monkeypatch.setattr(expansion_exchanges,"POLY_TAGS",{})
    monkeypatch.setattr(expansion_exchanges,"POLY_SERIES",{})
    report=expansion_exchanges.collect("soccer",lambda *a:body,tmp_path,{})
    assert report["errors"] == ["ValueError"] and not report.get("verified_series")
    report=expansion_exchanges.collect("soccer",lambda *a:{"events":[]},tmp_path,{})
    assert report["verified_series"] == ["KX"] and report["events"] == 0
    assert not expansion_exchanges.load(tmp_path)


class CbbSource:
    def __init__(self, target):
        self.target=target

    def get(self,url):
        index="scoreboard" in url
        if self.target==("index" if index else "123"):
            raise SSLError("sensitive value in failed URL")
        if index:
            return json.dumps({"events":[dict(id="123",status=dict(type=dict(completed=True)))]})
        return "{}"


@pytest.mark.parametrize("target",["123","index"])
def test_tls_retry_requires_matching_date_game_and_saved_stats(tmp_path,monkeypatch,target):
    t=worker.SourceRetries()
    at=1797220000
    def run(*args,**kwargs):
        return collect.collect(*args,**kwargs,client=CbbSource(target))
    retry=automatic.tick(tmp_path,now=at,sport="cbb",kind="backfill",collector=run)
    assert retry["failed_target"]==target and retry["error"]=="SSLError"
    assert "sensitive" not in str(retry) and retry["retry_at"]==at+300
    update(t,"cbb",retry)
    assert automatic.tick(tmp_path,now=at+60,sport="cbb",kind="backfill",collector=run)=={"status":"idle"}
    target=None
    stats=[dict(event_id="cbb:espn:123",start="2026-11-10T00:00:00Z",stats={"points":0})]
    monkeypatch.setattr(collect.history,"espn_box",lambda *a:stats)
    stored=[]
    def save(path,rows):
        stored.extend(rows)
        return 0  # an idempotent repeat is still checked
    monkeypatch.setattr(collect.store,"append",save)
    monkeypatch.setattr(collect.store,"coverage",lambda *a:None)
    ok=automatic.tick(tmp_path,now=at+301,sport="cbb",kind="backfill",collector=run)
    assert ok["verified_events"]==["123"] and stored==stats
    for wrong in (dict(ok,date="2020-01-02"),dict(ok,kind="recent"),dict(ok,index_read=False),
                  dict(ok,verified_events=[]),dict(ok,errors=["failed"])):
        update(t,"cbb",wrong)
    if retry["failed_target"]=="123":
        update(t,"cbb",dict(ok,verified_events=["124"]))
    assert not t.recovered
    update(t,"cbb",ok)
    assert t.recovered==1 and not t.pending()


def test_different_box_must_not_be_saved(tmp_path,monkeypatch):
    from datetime import date
    monkeypatch.setattr(collect.history,"espn_box",lambda *a:[dict(event_id="cbb:espn:234")])
    with pytest.raises(ValueError,match="scheduled game"):
        collect.collect("cbb",date(2026,11,10),tmp_path,client=CbbSource(None))
