"""Public fixtures trimmed to the fields used in identity and attempt counting."""

import json
from contextlib import closing
from copy import deepcopy

import pytest

from sports import expansion_forecasts as fc
from sports import expansion_soccer_detail as detail
from sports import store
from sports.expansion import isolated_database

STAMP = "2026-12-15T06:00:00Z"
AFTER = "2026-12-15T06:05:00Z"
ROSE = "soccer:player:espn:101127"
LAVALE = "soccer:player:espn:368573"
COMP = "aus.1"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SPORTS_QUEUE_READ_1213", "1")
    monkeypatch.setenv("SOCCER_TENNIS_SETTLE_ROTATION", "1")
    monkeypatch.setenv("SOCCER_FM_TEAM_REREAD", "1")
    monkeypatch.delenv("SOCCER_FM_AUS_PASS", raising=False)
    monkeypatch.setattr(detail, "now_utc", lambda: STAMP)
    monkeypatch.setattr(detail.recovery, "committed_at", lambda: detail.now_utc())


def fixture(lavale=False):
    if lavale:
        espn, mid, start = "401892132", "1000017587", "2026-11-28T08:40:00Z"
        teams = [
            (5325, "Central Coast Mariners FC", 8164, "Central Coast Mariners", 2),
            (22344, "Auckland FC", 1642068, "Auckland FC", 3),
        ]
        player = LAVALE, "Oliver Lavale", 1635566, "Oli Lavale", 0, 17, 21
    else:
        espn, mid, start = "401892128", "1000017591", "2026-12-11T08:40:00Z"
        teams = [
            (5321, "Adelaide United FC", 8008, "Adelaide United", 0),
            (19340, "Macarthur FC", 1209973, "Macarthur FC", 1),
        ]
        player = ROSE, "Liam Rose", 588426, "Liam Rose", 1, 49, 51
    pid, name, fid, fm_name, team, completed, attempts = player
    canonical = [{"id": f"soccer:team:espn:{i}", "name": n} for i, n, *_ in teams]
    espn_match = {
        "competition": COMP,
        "event_id": f"soccer:espn:aus.1:{espn}:{espn}",
        "status": "final",
        "participants": canonical,
        "scores": {t["id"]: row[-1] for t, row in zip(canonical, teams)},
        "start": start,
        "players": [{"id": pid, "name": name, "team_id": canonical[team]["id"]}],
    }
    fm = [{"id": i, "name": n, "score": score} for _, _, i, n, score in teams]
    status = {"finished": True, "reason": {"longKey": "finished"}, "utcTime": start}
    stats = {
        "minutes": {"key": "minutes_played", "stat": {"value": 90}},
        "passes": {
            "key": "accurate_passes",
            "stat": {"type": "fractionWithPercentage", "value": completed, "total": attempts},
        },
    }
    body = {
        "general": {
            "matchId": mid,
            "parentLeagueId": 113,
            "finished": True,
            "homeTeam": dict(fm[0]),
            "awayTeam": dict(fm[1]),
        },
        "header": {"teams": fm, "status": status},
        "content": {
            "playerStats": {
                str(fid): {
                    "id": fid,
                    "name": fm_name,
                    "teamId": fm[team]["id"],
                    "stats": [{"stats": stats}],
                }
            }
        },
    }
    return espn_match, body


def passes(match, body):
    records = detail.parse_detail(body, COMP, [match], STAMP).records
    assert all(not r.validate() for r in records)
    return [
        (r.participant_id, r.value, r.source_ref, r.known_at)
        for r in records
        if r.stat == "passes_attempted"
    ]


@pytest.mark.parametrize(
    "lavale, expected",
    [
        (False, (ROSE, 51, "1000017591", STAMP)),
        (True, (LAVALE, 21, "1000017587", STAMP)),
    ],
)
def test_exact_final_attempts(lavale, expected):
    assert passes(*fixture(lavale)) == [expected]


@pytest.mark.parametrize(
    "problem",
    [
        "espn_club",
        "fotmob_club",
        "fotmob_label",
        "header",
        "time",
        "side",
        "comp",
        "score",
        "non_final",
        "penalties",
        "extra",
        "player",
        "player_side",
        "ambiguous",
        "bad_total",
        "bad_completed",
        "too_many",
        "absent",
        "missing_minutes",
        "wrong_stat",
        "disabled",
    ],
)
def test_no_fuzzy_identity_or_inferred_attempts(problem, monkeypatch):
    match, body = fixture()
    header = body["header"]
    player = body["content"]["playerStats"]["588426"]
    stats = player["stats"][0]["stats"]
    fraction = stats["passes"]["stat"]
    if problem == "espn_club":
        match["participants"][0]["id"] = "soccer:team:espn:123"
    if problem == "fotmob_club":
        header["teams"][0]["id"] = 999
    if problem == "fotmob_label":
        header["teams"][0]["name"] = "Adelaide"
    if problem == "header":
        body["general"]["awayTeam"]["id"] = 999
    if problem == "time":
        header["status"]["utcTime"] = "2026-12-11T08:39:00Z"
    if problem == "side":
        match["participants"].reverse()
    if problem == "comp":
        body["general"]["parentLeagueId"] = 47
    if problem == "score":
        header["teams"][1]["score"] = 0
    if problem == "non_final":
        match["status"] = "scheduled"
    if problem == "penalties":
        header["status"]["whoLostOnPenalties"] = "home"
    if problem == "extra":
        header["status"]["halfs"] = {"1stExtra": 1}
    if problem == "player":
        player["id"] = 999
    if problem == "player_side":
        player["teamId"] = 8008
    if problem == "ambiguous":
        match["players"].append(dict(match["players"][0]))
    if problem == "bad_total":
        fraction["total"] = 51.1
    if problem == "bad_completed":
        fraction["value"] = -1
    if problem == "too_many":
        fraction["value"] = 52
    if problem == "absent":
        del fraction["total"]
    if problem == "missing_minutes":
        del stats["minutes"]
    if problem == "wrong_stat":
        stats["passes"]["key"] = "passes"
    if problem == "disabled":
        monkeypatch.setenv("SOCCER_FM_AUS_PASS", "0")
    assert passes(match, body) == []


@pytest.mark.parametrize("bad", ["id", "name", "team", "source_id"])
def test_lavale_is_an_exact_team_and_player_link(bad):
    match, body = fixture(True)
    p = match["players"][0]
    if bad == "id":
        p["id"] = "soccer:player:espn:123"
    if bad == "name":
        p["name"] = "O. Lavale"
    if bad == "team":
        p["team_id"] = match["participants"][1]["id"]
    if bad == "source_id":
        body["content"]["playerStats"]["1635566"]["id"] = 1635567
    assert not passes(match, body)


def collect(folder, fixtures, accepted=True, max_calls=10):
    calls = []
    by_id = {b["general"]["matchId"]: b for _, b in fixtures}
    rows = [
        {
            "id": i,
            "home": b["header"]["teams"][0],
            "away": b["header"]["teams"][1],
            "status": b["header"]["status"],
        }
        for i, b in by_id.items()
    ]

    def get(url, params, page=None):
        if len(calls) >= max_calls:
            raise StopIteration
        calls.append(url)
        if "/match/" in url:
            return by_id[url.rstrip("/").split("/")[-1]]
        return {"leagues": [{"primaryId": 113, "matches": rows}]}

    def persist(feed, comp):
        if accepted:
            with closing(store.connect(isolated_database(folder.parent, comp))) as c:
                assert not store.put_many(c, feed.records)["invalid"]
        return accepted

    catalogs = {COMP: {m["event_id"]: m for m, _ in fixtures}}
    assert detail.collect_details(catalogs, get, persist, folder) == []
    return calls


def seed(match):
    eid = match["event_id"]
    payload = {
        "id": eid,
        "identity": {"player_id": match["players"][0]["id"]},
        "stat": "passes_attempted",
        "history_scope": "regulation",
        "line": 46.5,
        "side": "over",
        "projection": 50,
    }
    with closing(fc.connect("soccer")) as c:
        c.execute("CREATE TABLE IF NOT EXISTS checked(event_key TEXT PRIMARY KEY, at TEXT)")
        for row in (payload, dict(payload, id="sibling" + eid, stat="goals")):
            c.execute(
                "INSERT INTO forecasts VALUES(?,?,?,?,?,?)",
                (row["id"], row["id"], COMP, eid, match["start"], json.dumps(row)),
            )
        c.execute(
            "INSERT INTO reviews VALUES(?,?,?,?)",
            ("prior" + eid, "sibling" + eid, "2026-12-14T23:00:00Z", "{}"),
        )
        c.execute("INSERT INTO checked VALUES(?,?)", (COMP + "|" + eid, "2026-12-14T23:00:00Z"))
        c.commit()


def queue(now=AFTER):
    with closing(fc.connect("soccer")) as c:
        return [x["event_id"] for x in fc._settle_queue(c, now)]


def test_budget_resumption_and_append_only_recovery(tmp_path, monkeypatch):
    match, body = fixture(True)
    seed(match)
    eid = match["event_id"]
    assert queue() == []
    folder = tmp_path / "soccer"
    state = folder / "detail-history-state.json"
    state.write_text(json.dumps({eid: detail.datetime.now(detail.timezone.utc).isoformat()}))
    with pytest.raises(StopIteration):
        collect(folder, [(match, body)], max_calls=1)
    assert queue() == []
    assert len(collect(folder, [(match, body)])) == 2
    assert queue("2026-12-15T05:59:00Z") == []
    assert queue() == [eid]
    assert fc.settle("soccer", AFTER, budget_s=0)["visited"] == 0
    assert queue() == [eid]
    result = fc.settle("soccer", AFTER)
    assert (result["added"], result["visited"]) == (1, 1)
    assert queue() == []
    assert fc.settle("soccer", AFTER)["added"] == 0
    with closing(fc.connect("soccer")) as c:
        assert c.execute("SELECT payload FROM reviews WHERE id=?", ("prior" + eid,)).fetchone()[0] == "{}"
        report = json.loads(
            c.execute("SELECT payload FROM reviews WHERE forecast_id=?", (eid,)).fetchone()[0]
        )
        assert report["actual"] == 21 and report["known_at"] == STAMP
        assert report["outcome"] == "under" and report["book_settlement"] is False
    later = "2026-12-15T07:00:00Z"
    monkeypatch.setattr(detail, "now_utc", lambda: later)
    state.write_text("{}")
    collect(folder, [(match, body)])
    assert queue(later) == []
    body["content"]["playerStats"]["1635566"]["stats"][0]["stats"]["passes"]["stat"]["total"] = 22
    state.write_text("{}")
    collect(folder, [(match, body)])
    assert queue(later) == [eid]
    assert fc.settle("soccer", later)["added"] == 1
    assert not queue(later)
    with closing(fc.connect("soccer")) as c:
        reports = [
            json.loads(r[0])
            for r in c.execute("SELECT payload FROM reviews WHERE forecast_id=? ORDER BY made_at", (eid,))
        ]
        assert [r["actual"] for r in reports] == [21, 22]
        assert reports[0] == report


@pytest.mark.parametrize("bad", ["rejected", "no_pass", "ambiguous"])
def test_failed_or_empty_recovery_does_not_reopen(tmp_path, bad):
    match, body = fixture(True)
    seed(match)
    if bad == "no_pass":
        del body["content"]["playerStats"]["1635566"]["stats"][0]["stats"]["passes"]
    if bad == "ambiguous":
        match["players"].append(dict(match["players"][0]))
    collect(tmp_path / "soccer", [(match, body)], accepted=bad != "rejected")
    assert not queue()


@pytest.mark.parametrize(
    "problem", ["timestamp", "missing_zone", "duplicate_player", "duplicate_stat", "wrong_id"]
)
def test_ambiguous_detail_is_withheld(problem):
    match, body = fixture()
    stats = body["content"]["playerStats"]
    if problem == "duplicate_player":
        stats["123"] = dict(stats["588426"], id=123)
    if problem == "duplicate_stat":
        group = stats["588426"]["stats"][0]["stats"]
        group["conflict"] = {"key": "accurate_passes", "stat": dict(group["passes"]["stat"], total=99)}
    if problem == "timestamp":
        body["general"]["matchTimeUTCDate"] = "2026-12-11T08:39:00.000Z"
    if problem == "missing_zone":
        body["header"]["status"]["utcTime"] = "2026-12-11T08:40:00"
    if problem == "wrong_id":
        stats["123"] = dict(stats.pop("588426"), id=123)
    assert not passes(match, body)


def test_duplicate_fixture_cannot_choose_a_source(tmp_path):
    match, body = fixture(True)
    seed(match)
    duplicate = deepcopy(body)
    duplicate["general"]["matchId"] = "1000017588"
    assert len(collect(tmp_path / "soccer", [(match, body), (match, duplicate)])) == 1
    assert queue() == []


def test_receipt_after_check_in_same_second(tmp_path, monkeypatch):
    match, body = fixture(True)
    seed(match)
    eid = match["event_id"]
    with closing(fc.connect("soccer")) as c:
        c.execute("UPDATE checked SET at=?", (STAMP,))
        c.commit()
    monkeypatch.setattr(detail.recovery, "committed_at", lambda: "2026-12-15T06:00:00.005881Z")
    collect(tmp_path / "soccer", [(match, body)])
    assert queue(STAMP) == []
    assert queue() == [eid]
    with closing(fc.connect("soccer")) as c:
        c.execute("PRAGMA query_only=on")
        assert [r["event_id"] for r in fc._settle_queue(c, AFTER)] == [eid]
        assert c.total_changes == 0
    monkeypatch.setenv("SOCCER_FM_AUS_PASS", "0")
    assert queue() == []
    monkeypatch.setenv("SOCCER_FM_AUS_PASS", "1")
    assert fc.settle("soccer", AFTER)["added"] == 1
    assert not queue()


@pytest.mark.parametrize(
    "bad",
    [
        "[]",
        "{",
        "x" * 256001,
        '{"soccer:espn:aus.1:401892132:401892132":{"version":"aus-pass-1215-1","digest":"bogus","at":"2026-12-15T06:00:00Z"}}',
    ],
    ids=["list", "truncated", "oversize", "invalid-digest"],
)
def test_invalid_receipt_does_not_queue(tmp_path, bad):
    seed(fixture(True)[0])
    (tmp_path / "soccer" / detail.ALIAS_RECHECKS).write_text(bad)
    assert not queue()
