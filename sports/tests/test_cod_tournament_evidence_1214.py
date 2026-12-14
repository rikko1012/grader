"""Never fill a player market or skip a source restriction to complete a bracket."""
from types import SimpleNamespace
import json

import pytest
from requests import HTTPError

from scripts import github_sport_backfill as worker
from sports.new_sports import archive, collect, history_capacity, cod_recovery
from sports.tests.test_cod_score_archive_1213 import Source, DAY, final


def qualifier(region):
    cid = {"North America":190, "EMEA":191}[region]
    c = Source()
    c.tournament.update(id=cid, name=f"CDC {region} Elite Stage 2 Qualifer",
                        start_date="2026-02-28", end_date="2026-03-01", season_id=2026)
    c.detail["events"] = dict(c.tournament)
    for v in (c.detail, c.scheduled):
        v.update(event_id=cid, datetime="2026-03-01T19:00:00+00:00", is_tiebreaker=False,
                 round_id=3, round=dict(id=3, name="Winners Round 1", stage="playoffs", bracket_side="winners"),
                 winner_next_match_id=500, loser_next_match_id=600)
    return c


def verify(directory, c):
    return cod_recovery.score_only(directory/"history.db", DAY, c.tournament,
        "event-"+str(c.tournament["id"]), c.scheduled, c.get("/match/1"), "2026-12-14T01:00:00Z")


@pytest.mark.parametrize("region", ["EMEA", "North America"])
def test_named_qualifier_never_a_player_result(tmp_path, region):
    c = qualifier(region)
    score = verify(tmp_path, c)
    assert score["reason"] == "series_score_without_map_boxes" and score["scores"] == [0, 3]
    c.detail["games"] = [dict(id=1)]
    assert verify(tmp_path, c) is None
    c.detail["games"] = []
    c.detail["round"]["id"] = 33
    assert verify(tmp_path, c) is None


@pytest.mark.parametrize("conflict", ["id", "date", "year", "format", "bracket", "opponent", "score", "round"])
def test_two_sources_or_nothing(tmp_path, conflict):
    c = qualifier("EMEA")
    if conflict == "id":
        c.tournament["id"] = c.detail["events"]["id"] = c.detail["event_id"] = c.scheduled["event_id"] = 192
    if conflict == "date":
        c.tournament["end_date"] = c.detail["events"]["end_date"] = "2026-03-02"
    if conflict == "year":
        c.tournament["season_id"] = c.detail["events"]["season_id"] = 2025
    if conflict == "format":
        c.detail["best_of"] = c.scheduled["best_of"] = 7
    if conflict == "bracket":
        c.detail["events"]["enable_bracket_games"] = True
    if conflict == "opponent":
        c.detail["team_2_id"] += 1
    if conflict == "score":
        c.detail["team_2_score"] += 1
    if conflict == "round":
        c.detail["winner_next_match_id"] = 799
    assert not verify(tmp_path, c)


def test_elimination_final_requires_winners_path_on_both_pages(tmp_path):
    c=final("Latin America", "2026-06-22T00:00:00+00:00", 5, 1)
    for v in (c.detail, c.scheduled):
        v.update(team_2_score=3, round_id=9, winner_next_match_id=3535,
                 round=dict(id=9, name="Elimination Finals", stage="playoffs", bracket_side="elimination"))
    assert verify(tmp_path, c)["reason"] == "series_score_without_map_boxes"
    c.detail["winner_next_match_id"] += 1
    assert not verify(tmp_path, c)


def test_impossible_apac_final_preserved_as_conflict(tmp_path):
    c=final("Asia Pacific", "2026-06-21T15:00:00+00:00", 7, 2)
    c.scheduled["team_2_score"] = c.detail["team_2_score"] = 5
    notice = verify(tmp_path, c)
    assert notice["reason"] == "series_format_conflict" and "scores" not in notice
    assert notice["declared_best_of"] == 7 and notice["reported_scores"] == [2,5]
    c.detail["is_tiebreaker"] = True
    assert verify(tmp_path,c) is None


def refused(status, headers=None):
    return HTTPError(response=SimpleNamespace(status_code=status, headers=headers or {}))


@pytest.mark.parametrize("wrong,status,headers,retry", [
    ("events/101", 404, {}, True), ("events/101", 410, {}, False),
    ("match/101", 404, {}, False), ("events/abc", 404, {}, False),
    ("events/101", 429, {}, False), ("events/101", 403, {}, False),
    ("events/101", 404, {"retry-after":"30"}, False)])
def test_only_one_spare_read_on_same_numbered_index(monkeypatch, wrong, status, headers, retry):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    sent = []
    def read(url):
        sent.append(url)
        raise refused(status,headers)
    monkeypatch.setattr(collect.time, "sleep", lambda t: None)
    c=collect.Client(6)
    c._read=read
    address = "https://breakingpoint.gg/"+wrong
    for _ in range(2):
        with pytest.raises(HTTPError):
            c.get(address)
    assert sent == [address]*(3 if retry else 2)


def test_dead_index_preserves_cursors_and_does_not_starve_next_event(tmp_path):
    class Client(Source):
        available = False
        def get(self,url):
            if url.endswith("/matches"):
                events=[self.tournament, dict(self.tournament, id=177)]
                return '<script id="__NEXT_DATA__">'+json.dumps({'props':{'pageProps':{'allEvents':events}}})+'</script>'
            if url.endswith("/events/178") and not self.available:
                raise refused(404)
            if url.endswith("/events/177"):
                return '<script id="__NEXT_DATA__">'+json.dumps({'props':{'pageProps':{'matches':[]}}})+'</script>'
            return super().get(url)
    c = Client()
    f=tmp_path/"cod"/"cursors"/"event-178.json"
    f.parent.mkdir(parents=True)
    f.write_text('{"offset":0,"series_only":{}}')
    original = f.read_bytes()
    r=archive.batch("cod",DAY,tmp_path,client=c)
    assert r["index_gaps"]==1 and r["errors"] and not r["year_cycle_complete"]
    assert worker.outcome("cod", dict(r, status="collected")) == "failed"
    r=archive.batch("cod",DAY,tmp_path,client=c)
    assert r["archive_event"] == 177 and not r["year_cycle_complete"] and f.read_bytes()==original
    c.available=True
    r=archive.batch("cod",DAY,tmp_path,client=c)
    assert r["archive_event"]==178 and r["series_only"] and not r.get("index_gaps")


def test_capacity_advisory_tracks_the_same_cbb_limit(tmp_path,monkeypatch):
    path=tmp_path/"new_sports"/"cbb"/"history.db"
    path.parent.mkdir(parents=True)
    path.touch()
    calls=[]
    def limit(p, s):
        calls.append((p,s))
        return 1024
    monkeypatch.setattr(history_capacity,"limit",limit)
    assert worker.storage_check(tmp_path)["capacity_warnings"]==[]
    assert calls == [(path, "cbb")]
