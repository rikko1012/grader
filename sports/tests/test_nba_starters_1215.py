"""Synthetic pregame inputs only. Actual box history is prior-game research data."""

from copy import deepcopy
from datetime import timedelta
from email.utils import format_datetime
from types import SimpleNamespace

import pytest

import pregame_news as archive
from sports import availability, cache, espn, worker
from sports import nba_lineups as feed
from sports import pregame_news as job
from sports.games import espn_game
from sports.model import fwdrec, nmr1
from sports.model import nba_starters as adapter
from sports.tests import test_fwd1214 as trial

hist = trial.hist

TIP = feed.utc(trial.STARTN)
SEEN = TIP - timedelta(minutes=25)
RAW = trial.EVN.split(":")[-1]
CLOCK = "2026-03-17T21:33:00"
SIDE = {"id": "24", "abbr": "SA"}
OPP = {"id": "23", "abbr": "SAC"}
PLAYERS = [
    (trial.FOX, "De'Aaron", "Fox", "PG"),
    (trial.WEMBY, "Victor", "Wembanyama", "C"),
    ("851", "Marc", "López", "SF"),
    ("852", "Chris", "O'Neal", "SG"),
    ("853", "P.J.", "Davis", "PF"),
    (trial.VASSELL, "Devin", "Vassell", ""),  # confirmed, active reserve
]


def _setup(monkeypatch, tmp_path):
    stamp = [SEEN]
    monkeypatch.setenv("PREGAME_NEWS", "1")
    monkeypatch.setenv("SPORTS_NBA_STARTERS_1215", "1")
    monkeypatch.setenv("SPORTS_NEWS_DB", str(tmp_path / "news.db"))
    monkeypatch.setattr(feed, "now", lambda: stamp[0])
    monkeypatch.setattr(cache, "time", SimpleNamespace(time=lambda: stamp[0].timestamp()))
    monkeypatch.setattr(adapter, "FIRST_DAY", "2026-03-17")
    monkeypatch.setattr(fwdrec, "_now", lambda: feed.iso(stamp[0]))
    roster = {
        "team": {"id": "24", "abbreviation": "SA"},
        "athletes": [
            {"id": pid, "displayName": name}
            for (pid, _, _, _), name in zip(
                PLAYERS,
                ("De'Aaron Fox", "Victor Wembanyama", "Lopez, Marc", "Chris ONeal", "PJ Davis", "Devin Vassell"),
            )
        ],
    }
    cache.put("espn:roster", "nba:24", roster)
    event = {"id": RAW, "state": "pre", "completed": False, "start": trial.STARTN, "away": SIDE, "home": OPP}
    players = [
        {
            "firstName": first,
            "lastName": last,
            "playerName": first + " " + last,
            "personId": 500 + i,
            "teamId": 1610612759,
            "rosterStatus": "Active",
            "lineupStatus": "Confirmed",
            "position": pos,
            "timestamp": CLOCK,
        }
        for i, (_, first, last, pos) in enumerate(PLAYERS)
    ]
    game = {
        "gameId": "0022500001",
        "gameStatus": 1,
        "gameStatusText": "10:00 pm ET  ",
        "awayTeam": {"teamId": 1610612759, "teamAbbreviation": "SAS", "players": players},
        "homeTeam": {"teamId": 1610612758, "teamAbbreviation": "SAC", "players": []},
    }
    calls = []
    games = [game]
    headers = dict(Date=format_datetime(SEEN), **{"Last-Modified": format_datetime(SEEN - timedelta(seconds=30))})

    def read(url, **kw):
        calls.append((url, kw))
        return SimpleNamespace(
            url=url, history=[], status_code=200, headers=headers, json=lambda: {"games": games}
        )

    monkeypatch.setattr(feed.net, "get", read)
    return SimpleNamespace(**locals())


def _capture(case):
    con = archive.connect(job.db_path())
    try:
        return feed.capture(con, [(TIP, case.event)], archive.observe)
    finally:
        con.close()


def _snap(at=SEEN, start=trial.STARTN, game=trial.EVN):
    con = archive.connect(job.db_path())
    try:
        return adapter._snapshot(con, game, start, feed.iso(at))
    finally:
        con.close()


def _role(snap, pid=trial.FOX, at=SEEN, wall=SEEN, **changes):
    event = SimpleNamespace(
        status="scheduled",
        league="nba",
        event_id=trial.EVN,
        start_utc=trial.STARTN,
        known_at=trial.KN,
        home_team_id="nba:team:espn:23",
        away_team_id="nba:team:espn:24",
    )
    u = {
        "game_id": trial.EVN,
        "start_utc": trial.STARTN,
        "home": 0,
        "team": "SA",
        "opp": "SAC",
        "player_id": "nba:player:espn:" + pid,
    }
    u.update(changes)
    return adapter._role(snap, event, u, feed.iso(at), wall)


def test_one_bounded_read_survives_summary_outage_and_only_reaches_research(tmp_path, monkeypatch):
    x = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(worker, "_espn_injuries_raw", lambda lg: {"injuries": []})
    monkeypatch.setattr(espn, "depth_index", lambda lg: {})
    monkeypatch.setattr(espn, "slate", lambda lg, **k: [x.event])

    def failure(*a, **k):
        raise OSError()

    monkeypatch.setattr(espn_game, "summary_raw", failure)
    out = job.run(["nba"], now=SEEN)["nba"]
    assert out["games"]["errors"] == 1 and out["nba_starters"]["written"] == 1
    assert x.calls == [(feed.URL.format("20260317"), {"tries": 1, "timeout": (2, 4), "max_bytes": 524288})]
    x.stamp[0] += timedelta(seconds=50)
    assert _capture(x)["written"] == 0 and len(x.calls) == 1
    snap = _snap()
    role = _role(snap)
    assert role["source_at"] == "2026-03-18T01:33:00Z"
    assert role["observed_at"] == role["scraped_at"] == role["roster_at"] == feed.iso(SEEN)
    assert role["platform"] == "stats.nba.com" and role["nba"] == "500" and role["espn"] == trial.FOX
    assert _role(snap, "851")["nba"] == "502"  # full last, first and accent
    assert _role(snap, trial.VASSELL) is None  # no implied bench or active flag
    assert not any(availability.designations("nba", [trial.EVN]))
    con = archive.connect(job.db_path())
    try:
        assert list(archive.stats(con)["kinds"]) == ["sports:" + feed.KIND]
        plain = fwdrec.read_availability(con, "nba", feed.iso(SEEN), trial.EVN, trial.STARTN, [trial.FOX])
        assert plain["state"] == "unknown" and not plain["lineup_flags"]
        monkeypatch.setattr(feed.net, "get", failure)
        x.stamp[0] += timedelta(seconds=30)
        assert job.run(["nba"], now=SEEN)["nba"]["nba_starters"]["error"] == "OSError"
        assert job.run(["nfl"], now=SEEN)["nfl"].get("nba_starters") is None
        assert con.execute("SELECT count(*) FROM news").fetchone()[0] == 1
    finally:
        con.close()


@pytest.mark.parametrize(
    "case",
    [
        "live",
        "final",
        "pending",
        "postponed",
        "bad_clock",
        "wrong_pair",
        "reversed",
        "duplicate_game",
        "inactive",
        "unconfirmed",
        "six",
        "four",
        "duplicate_slot",
        "duplicate_person",
        "cross_team",
        "wrong_team",
        "wrong_id",
        "name_mismatch",
        "initial",
        "same_name",
        "transposed_collision",
        "duplicate_id",
        "suffix",
        "named_reserve",
        "wrong_timezone",
        "wrong_roster",
        "wrong_roster_id",
        "old_roster",
        "future_roster",
        "old_player",
        "future_player",
        "no_clock",
        "old_http",
        "future_http",
        "old_age",
        "missing_modified",
        "past_lock",
        "reading_at_tip",
        "completed",
        "off",
    ],
)
def test_no_unverified_starters(case, tmp_path, monkeypatch):
    x = _setup(monkeypatch, tmp_path)
    p = x.players[0]
    if case == "live":
        x.game["gameStatus"] = 2
    if case == "final":
        x.game["gameStatus"] = 3
    if case == "pending":
        x.event["state"] = None
    if case == "postponed":
        x.game["gameStatusText"] = "Postponed"
    if case == "bad_clock":
        x.game["gameStatusText"] = "9:00 PM ET"
    if case == "wrong_timezone":
        x.game["gameStatusText"] = "10:00 PM EST"
    if case == "wrong_pair":
        x.game["homeTeam"]["teamAbbreviation"] = "BOS"
    if case == "reversed":
        x.game["awayTeam"], x.game["homeTeam"] = x.game["homeTeam"], x.game["awayTeam"]
    if case == "duplicate_game":
        x.games.append(deepcopy(x.game))
    if case == "inactive":
        p["rosterStatus"] = "Inactive"
    if case == "unconfirmed":
        p["lineupStatus"] = "Expected"
    if case == "six":
        x.players[-1]["position"] = "SG"
    if case == "four":
        p["position"] = ""
    if case == "duplicate_slot":
        p["position"] = "SG"
    if case == "duplicate_person":
        p["personId"] = 501
    if case == "cross_team":
        x.game["homeTeam"]["players"] = [deepcopy(p)]
    if case == "wrong_team":
        p["teamId"] += 1
    if case == "wrong_id":
        p["personId"] = None
    if case == "name_mismatch":
        p["firstName"] = "Other"
    if case == "initial":
        p.update(firstName="D.", playerName="D. Fox")
    if case == "same_name":
        x.roster["athletes"].append({"id": "90", "displayName": "DeAaron Fox"})
    if case == "named_reserve":
        x.players[-1].update({k: p[k] for k in ("firstName", "lastName", "playerName")})
    if case == "transposed_collision":
        x.roster["athletes"].append({"id": "91", "displayName": "Fox DeAaron"})
    if case == "duplicate_id":
        x.roster["athletes"].append({"id": trial.FOX, "displayName": "Another Name"})
    if case == "suffix":
        x.roster["athletes"][0]["displayName"] += " Jr."
    if case == "wrong_roster":
        x.roster["team"]["abbreviation"] = "GS"
    if case == "wrong_roster_id":
        x.roster["team"]["id"] = "23"
    if case == "old_roster":
        x.stamp[0] -= timedelta(hours=12)
    if case == "future_roster":
        x.stamp[0] += timedelta(seconds=1)
    cache.put("espn:roster", "nba:24", x.roster)
    x.stamp[0] = SEEN
    if case == "old_player":
        p["timestamp"] = "2026-03-17T20:00:00"
    if case == "future_player":
        p["timestamp"] = "2026-03-17T21:40:00"
    if case == "no_clock":
        del p["timestamp"]
    if case == "old_http":
        x.headers["Last-Modified"] = format_datetime(SEEN - timedelta(hours=1))
    if case == "future_http":
        x.headers["Date"] = format_datetime(SEEN + timedelta(seconds=1))
    if case == "old_age":
        x.headers["Age"] = "3600"
    if case == "missing_modified":
        del x.headers["Last-Modified"]
    if case == "past_lock":
        x.stamp[0] = TIP
    if case == "reading_at_tip":
        original = feed.net.get

        def slow(*a, **kw):
            r = original(*a, **kw)
            x.stamp[0] = TIP
            return r

        monkeypatch.setattr(feed.net, "get", slow)
    if case == "completed":
        x.event["completed"] = True
    if case == "off":
        monkeypatch.setenv("SPORTS_NBA_STARTERS_1215", "0")
    try:
        _capture(x)
    except (KeyError, ValueError):
        assert case in {
            "old_http",
            "future_http",
            "old_age",
            "missing_modified",
            "reading_at_tip",
            "duplicate_game",
        }
    assert not _snap()
    if case in ("off", "past_lock", "completed", "pending", "old_roster", "future_roster"):
        assert not x.calls


def test_time_schedule_changes_and_latest_evidence_only(tmp_path, monkeypatch):
    x = _setup(monkeypatch, tmp_path)
    assert _capture(x)["written"] == 1
    assert _snap(at=SEEN - timedelta(seconds=1)) is None
    assert _snap(start=feed.iso(TIP + timedelta(minutes=2))) is None
    assert _snap(game="nba:espn:108") is None
    snap = _snap()
    assert _role(snap, wall=SEEN + timedelta(minutes=24)) is None  # player clock now stale
    assert _role(snap, wall=TIP) is None
    assert _role(snap, home=1) is None
    assert _role(snap, opp="PHI") is None
    assert _role(snap, team="PHI") is None
    x.stamp[0] += timedelta(minutes=4)
    x.players[0]["position"], x.players[-1]["position"] = "", "PG"
    assert _capture(x)["written"] == 1
    latest = _snap(x.stamp[0])
    assert _role(latest, at=x.stamp[0], wall=x.stamp[0]) is None
    assert _role(latest, trial.VASSELL, x.stamp[0], x.stamp[0])["espn"] == trial.VASSELL
    assert _role(_snap())["espn"] == trial.FOX  # historical as-of is unchanged
    x.stamp[0] += timedelta(minutes=2)
    x.players[-1]["lineupStatus"] = "Expected"
    assert _capture(x)["written"] == 1
    assert _snap(x.stamp[0]) is None  # earlier report cannot leak through a withdrawal


def test_official_live_transition_and_source_regression(tmp_path, monkeypatch):
    x = _setup(monkeypatch, tmp_path)
    assert _capture(x)["written"] == 1
    x.stamp[0] += timedelta(minutes=2)
    x.headers["Last-Modified"] = format_datetime(SEEN - timedelta(minutes=1))
    x.players[0]["position"], x.players[-1]["position"] = "", "PG"
    assert _capture(x)["superseded"] == 1
    assert _role(_snap(x.stamp[0]), at=x.stamp[0], wall=x.stamp[0])["espn"] == trial.FOX
    x.game["gameStatus"] = 2
    x.game["gameStatusText"] = "1st Qtr"
    x.stamp[0] += timedelta(minutes=2)
    x.headers.update({"Date": format_datetime(x.stamp[0]), "Last-Modified": format_datetime(x.stamp[0])})
    assert _capture(x)["written"] == 1
    assert _snap(x.stamp[0]) is None and _snap(SEEN)


def test_http_refresh_cannot_reissue_an_unchanged_source_or_move_it_forward(tmp_path, monkeypatch):
    x = _setup(monkeypatch, tmp_path)
    assert _capture(x)["written"] == 1
    x.stamp[0] += timedelta(minutes=3)
    x.headers.update({"Date": format_datetime(x.stamp[0]), "Last-Modified": format_datetime(x.stamp[0])})
    stats = _capture(x)
    assert stats["requested"] == 1 and stats["written"] == 0
    assert _snap(x.stamp[0]) == _snap(SEEN)
    assert _role(_snap(x.stamp[0]), at=x.stamp[0], wall=SEEN + timedelta(minutes=24)) is None


def test_duplicate_espn_events_are_ambiguous_and_jobs_respect_the_clock(tmp_path, monkeypatch):
    x = _setup(monkeypatch, tmp_path)
    con = archive.connect(job.db_path())
    try:
        dup = [(TIP, x.event), (TIP, dict(x.event, id="1234"))]
        assert feed.capture(con, dup, archive.observe)["written"] == 0
        x.stamp[0] += timedelta(microseconds=1)
        assert feed.capture(con, [(TIP, x.event)], archive.observe)["written"] == 1
        assert not _snap(SEEN) and _snap(SEEN + timedelta(seconds=1))
    finally:
        con.close()


def test_unknown_injuries_and_existing_espn_evidence_are_unchanged():
    for target in (
        {"out": "av_out", "lineup": None},
        {"out": None, "lineup": {"starter": False}},
        {"out": None, "lineup": {"starter": True}},
        {"out": None, "lineup": {"active": False}},
        {"out": None, "lineup": {"did_not_play": True}},
    ):
        c = {"availability": {"players": {trial.FOX: target}, "state": "unknown"}}
        assert adapter._overlay(c, {"espn": trial.FOX}) is None
    target = {"out": None, "lineup": {"active": True, "starter": None}}
    c = {"availability": {"players": {trial.FOX: target}, "state": "unknown"}}
    av = adapter._overlay(c, {"espn": trial.FOX, "observed_at": feed.iso(SEEN), "archive_row": 7})
    assert av["state"] == "unknown" and av["players"][trial.FOX]["lineup"] == {"active": True, "starter": True}
    assert target["lineup"]["starter"] is None


def test_actual_forward_job_preserves_member_bytes_and_changes_only_research_minutes(tmp_path, monkeypatch, hist):
    x = _setup(monkeypatch, tmp_path)
    assert _capture(x)["written"] == 1
    before, after = "2026-03-18T01:31:00Z", "2026-03-18T01:36:00Z"
    monkeypatch.setitem(trial.LEAGUES["nba"], "runs", (before, after))
    monkeypatch.setitem(trial.LEAGUES["nba"], "clock", ("2026-03-18T01:31:07Z", "2026-03-18T01:36:07Z"))
    monkeypatch.setitem(trial.LEAGUES["nba"], "seen", "2026-03-18T01:30:00Z")
    monkeypatch.setitem(trial.LEAGUES["nba"], "board_now", "2026-03-18T01:37:00Z")
    old, new = [
        trial._world(
            tmp_path,
            monkeypatch,
            hist,
            job.db_path(),
            "nba",
            "supplement" + switch,
            "1",
            env=[("SPORTS_NBA_STARTERS_1215", switch)],
        )
        for switch in ("0", "1")
    ]
    for key in ("fcs", "inputs", "files", "summary"):
        assert old[key] == new[key]
    rows, seals = trial._rows(new["shadow"], "nmr1")
    plain, _ = trial._rows(old["shadow"], "nmr1")
    assert seals and rows and plain
    versions = {r["candidate_version"] for r, _ in rows}
    assert versions == {"nmr-1:" + nmr1.load()["sha"] + "+" + feed.KIND}
    assert not versions.intersection({r["candidate_version"] for r, _ in plain})
    receipts = [(r, d) for r, d in rows if feed.KIND in r["flags"]]
    report = new["res"][1]["shadow_nmr1"]["nba_starters"]
    assert report["sealed"] == len(receipts) == 4
    assert report["by_platform"] == {"prizepicks": 3, "underdog": 1}
    assert report["by_stat"] == {"points": 2, "assists": 1, "rebounds": 1}
    assert new["res"][0]["shadow_nmr1"]["nba_starters"]["sealed"] == 0
    assert {r["player"].split(":")[-1] for r, _ in receipts} == {trial.FOX, trial.WEMBY}
    for r, d in receipts:
        mid = d["components"]["minutes"]
        role = mid["role"]
        first, detail = next((b, c) for b, c in rows if b["offer"] == r["offer"] and b["forecast_at"] == before)
        assert role["basis"] == "pregame_lineup" and role["starter"] is True
        assert role["observed_at"] == feed.iso(SEEN) == r["known"] and r["forecast_at"] == after
        assert role["minutes_without_confirmation"] == detail["components"]["minutes"]["value"]
        assert mid["value"] != role["minutes_without_confirmation"] and first["candidate"] != r["candidate"]
        assert "lineup_missing" in first["flags"] and "lineup_missing" not in r["flags"]
        assert "availability_unknown" in r["flags"] and d["components"]["teammates"]["teammates_out"] == []
    for b in fwdrec.export("nmr1", before, path=new["shadow"])["batches"]:
        assert fwdrec.digest({k: b[k] for k in ("registered", "sealed", "forecasts")}) == b["digest"]
    assert report["players"] == 2 and not report["errors"]
