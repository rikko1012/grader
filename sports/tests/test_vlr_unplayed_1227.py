"""A verified archive forfeit is a source receipt, never a result or a player DNP."""
import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from requests import HTTPError

from sports.new_sports import archive, collect, store, vlr_forfeit

DAY = date(2026, 12, 27)
AT = "2026-12-27T00:00:00+00:00"
URL = "https://www.vlr.gg/101/alpha-vs-beta"
FIXTURE = Path(__file__).parent / "fixtures/new_sports_1210/valorant.html"
EMPTY = """<html><head><link rel="canonical" href="https://www.vlr.gg/101/alpha-vs-beta"></head><body>
<div class="match-header">
  <div class="match-header-date"><div data-utc-ts="2025-12-16 12:00:00"></div></div>
  <div class="match-header-vs">
    <a class="match-header-link mod-1" href="/team/11/alpha"><b class="wf-title-med">Alpha</b></a>
    <div class="match-header-vs-score">
      <div class="match-header-vs-note">forfeited by Alpha</div>
      <div class="sp-hide"><span class="match-header-vs-score-loser">0</span>
        <span class="match-header-vs-score-colon">:</span><span class="match-header-vs-score-winner">0</span></div>
      <div class="match-header-vs-note">Bo3</div>
    </div>
    <a class="match-header-link mod-2" href="/team/22/beta"><b class="wf-title-med">Beta</b></a>
  </div>
</div>
<div class="vm-stats" data-url="/101/alpha-vs-beta/" data-game-id="501">
  <div class="vm-stats-gamesnav">
    <a class="vm-stats-gamesnav-item" href="/101/alpha-vs-beta/?game=all" data-game-id="all" data-disabled="0">All Maps</a>
    <a class="vm-stats-gamesnav-item mod-disabled" data-game-id="501" data-disabled="1">1 N/A</a>
    <a class="vm-stats-gamesnav-item mod-disabled" data-game-id="502" data-disabled="1">2 N/A</a>
    <a class="vm-stats-gamesnav-item mod-disabled" data-game-id="503" data-disabled="1">3 N/A</a>
  </div>
  <div class="vm-stats-container">No data available for this match</div>
</div></body></html>"""


class Client:
    def __init__(self, page):
        self.page = page
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        if url == "https://www.vlr.gg/matches/results":
            return '<a class="match-item" href="/101/alpha-vs-beta"></a>'
        assert url == URL
        if isinstance(self.page, Exception):
            raise self.page
        return self.page


def run(root, page, cursor="archive-4"):
    return collect.collect("valorant", DAY, root, 1, Client(page),
                           target_list=[(URL, {"id": "101"})], cursor_name=cursor)


def stored(root):
    with closing(store.open_store(root / "valorant/history.db")) as db:
        return (db.execute("SELECT * FROM coverage WHERE source_event='101'").fetchone(),
                db.execute("SELECT count(*) FROM observations").fetchone()[0])


def test_archive_records_distinct_evidence_and_rechecks_the_page(tmp_path):
    client = Client(EMPTY)
    result = archive.batch("valorant", DAY, tmp_path, 1, client)
    assert result["fetched"] == 1 and not result["errors"] and not result["new_rows"]
    assert result["cycle_complete"] and result["newest_start"] is None
    assert len(client.calls) == 2 and json.loads((tmp_path / "valorant/archive.json").read_text())["page"] == 2
    proof, = result["unplayed_forfeits"]
    assert proof == dict(event="101", checked=proof["checked"], start="2025-12-16T17:00:00+00:00",
                         reason="unplayed_forfeit", teams=["11", "22"], forfeited_by="11",
                         scores=[0, 0], disabled_maps=["501", "502", "503"])
    assert stored(tmp_path) == (("101", proof["checked"], 0, "unplayed_forfeit"), 0)
    assert run(tmp_path, EMPTY)["fetched"] == 1


@pytest.mark.parametrize("before,after", [
    ("forfeited by Alpha", "final"), ("forfeited by Alpha", "forfeited by Beta"),
    ("forfeited by Alpha", "forfeited by Unknown"), ("forfeited by Alpha", "forfeited by"),
    ("forfeited by Alpha", "final (forfeited by Alpha)"), ("/team/22/", "/team/11/"),
    ("</html>", ""), ("</body>", '<div class="match-header-vs-note">final</div></body>'),
    ("</body>", '<div class="ovw-player-name">Someone</div></body>'),
    ("</body>", '<a class="vm-stats-gamesnav-item">4 Split</a></body>'),
    ("Bo3", "Bo5"), ("Bo3", ""), ("0</span>", "1</span>"), ("0</span>", "</span>"),
    ("score-loser", "score-winner"), (":</span>", "-</span>"),
    ("2025-12-16", "2040-12-16"), ("2025-12-16", "bad-date"),
    ("https://www.vlr.gg/101", "https://www.vlr.gg/102"), ("https://www.vlr.gg", "http://www.vlr.gg"),
    ('data-url="/101/', 'data-url="/102/'), ('href="/101/', 'href="/102/'),
    ('data-game-id="503"', 'data-game-id="502"'), ('data-disabled="1"', 'data-disabled="0"'),
    ("mod-disabled", "mod-active"), ("3 N/A", "2 N/A"), ("1 N/A", "1 Split"),
    ("3 N/A", "3 N/A 13:5"), ("No data available for this match", "Loading"),
    ("</body>", '<div class="vm-stats-game" data-game-id="502"></div></body>'),
    ("</body>", '<div class="ovw-row"></div></body>'),
    ("</body>", '<a href="/player/33/name"></a></body>'),
    ("</body>", '<div data-col="kills">0</div></body>'),
    ("</body>", '<div class="score">13</div></body>'),
])
def test_partial_played_or_ambiguous_pages_remain_gaps(before, after):
    assert before in EMPTY
    assert vlr_forfeit.confirmed(URL, "101", EMPTY.replace(before, after), AT) is None


def test_event_origin_and_source_id_are_required():
    assert vlr_forfeit.confirmed(URL, "102", EMPTY, AT) is None
    assert vlr_forfeit.confirmed(URL.replace("www.vlr.gg", "example.invalid"), "101", EMPTY, AT) is None


@pytest.mark.parametrize("page,cursor", [(EMPTY, "recent"), (EMPTY, "vlr-related"),
                                         (EMPTY.replace("1 N/A", "1 Split"), "archive-4")])
def test_other_reads_and_missing_played_boxes_are_still_errors(tmp_path, page, cursor):
    report = run(tmp_path, page, cursor)
    assert report["errors"] == [dict(event="101", reason="completed_event_without_stats")]
    assert "unplayed_forfeits" not in report
    assert stored(tmp_path)[0][2:] == (0, "completed_event_without_stats")


@pytest.mark.parametrize("coverage_only", [False, True])
def test_real_results_win_in_both_directions_and_conflict_is_visible(tmp_path, coverage_only):
    run(tmp_path, EMPTY)
    real = FIXTURE.read_text(encoding="utf-8").replace("/798094/", "/101/")
    report = run(tmp_path, real)
    assert report["new_rows"] == 30 and not report["errors"]
    with closing(store.open_store(tmp_path / "valorant/history.db")) as db, db:
        if coverage_only:
            db.execute("DELETE FROM observations")
        else:
            db.execute("DELETE FROM coverage")
    original = stored(tmp_path)
    report = run(tmp_path, EMPTY)
    assert report["errors"] == [dict(event="101", reason="forfeit_conflicts_with_history")]
    assert "unplayed_forfeits" not in report and stored(tmp_path) == original


def test_no_checkpoint_on_source_or_proof_failure(tmp_path, monkeypatch):
    with pytest.raises(HTTPError):
        run(tmp_path, HTTPError("failed source"))
    def unavailable(*args):
        raise sqlite3.OperationalError("failed storage")
    monkeypatch.setattr(vlr_forfeit.source_archive, "view", unavailable)
    with pytest.raises(sqlite3.OperationalError):
        run(tmp_path, EMPTY)
    assert not (tmp_path / "valorant/cursors/archive-4.json").exists()
    assert stored(tmp_path) == (None, 0)


def test_late_confirmed_forfeit_replaces_only_the_same_event_gap(tmp_path):
    run(tmp_path, EMPTY.replace("1 N/A", "1 Split"))
    assert stored(tmp_path)[0][3] == "completed_event_without_stats"
    assert not run(tmp_path, EMPTY)["errors"]
    assert stored(tmp_path)[0][3] == "unplayed_forfeit"
    assert run(tmp_path, EMPTY.replace("3 N/A", "3 Split"))["errors"]
    assert stored(tmp_path)[0][3] == "completed_event_without_stats"
