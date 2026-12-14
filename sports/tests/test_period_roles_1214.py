"""Require physical clocks, actual play records and exact player/market in the split trial."""

import base64
from contextlib import closing
import hashlib
import json
import sqlite3
from types import SimpleNamespace
import zlib

import pytest

from forecast_feedback import opportunity as op
from sports import listed, listed_research as lr, store
from sports.contracts import Membership, Team, Event
from sports.games import store as games
from sports.model import period_roles as p, period_book as b, period_outcomes as o, period_report as report
from sports.tests.test_td_split_1214 import ISO, NOW, facts
from history_point import estimate


def clubs(s):
    return ("KC", "BUF") if s == "nfl" else ("NY", "BOS")


def fixture(s):
    a, z = clubs(s)
    return listed.make_row(
        "o",
        NOW + 2700,
        "feedgame",
        "ref85",
        "Example Athlete",
        a,
        z,
        "RB" if s == "nfl" else "PG",
        "rush_yds" if s == "nfl" else "points",
        "Yards" if s == "nfl" else "Points",
        "first_half",
        9.5,
        True,
        1.05,
    )


def data(s):
    team, opp = clubs(s)
    rows = []
    work = {}
    for n, (y, vol) in enumerate([(15, 6), (12, 5), (10, 4), (4, 2), (6, 3), (2, 1)]):
        day = ISO(NOW - (1 + n) * 7 * 86400)[:10]
        other = opp if n in (2, 4) else ("MIA" if s == "nfl" else "DAL")
        rows.append([day, other, y])
        work["85", day, other] = (
            str(100 + n),
            team,
            day + "T23:00:00Z",
            {"starter": int(n < 3)} if s == "nba" else {"rush_att": vol},
            day + "T10:00:00Z",
        )
    base = estimate(
        [(str(i), day + "T10:00:00Z", y) for i, (day, _, y) in enumerate(rows)], "next", before=ISO(NOW)
    )
    return ["85", rows, base], work


def quote(s):
    h, w = data(s)
    a, z = clubs(s)
    item = ("underdog", fixture(s), h, NOW - 4, NOW - 5)
    q, hist = p.resolve(
        s, item, {s + ":player:espn:85": a}, {(NOW + 2700, frozenset((a, z))): {s + ":espn:987"}}
    )
    return q, hist, w


def match(db, s, eid, start, stat, value, vol, opp):
    club = clubs(s)[0]
    db.execute(
        """INSERT OR REPLACE INTO sports_game_games
      (league,event_id,start,home_id,away_id,home_abbr,away_abbr,n_plays,pbp_source,participants,ended_at,
       fetched_at,state,season_type,box_source,completed) VALUES(?,?,?,'h','a',?,?,4,'full',1,?,?,'post',2,'full',1)""",
        (s, eid, ISO(start), club, opp, ISO(start + 7200), ISO(start + 7300)),
    )
    f = (
        {"rushing.rushingAttempts": vol, "rushing.rushingYards": value, "rushing.rushingTouchdowns": 0}
        if s == "nfl"
        else {stat: value, "minutes": 30}
    )
    db.execute(
        """INSERT OR REPLACE INTO sports_game_players
      (league,event_id,athlete_id,team_id,opp_id,played,stats,starter) VALUES(?,?,'85','h','a',1,?,?)""",
        (s, eid, json.dumps(f), int(vol > 3)),
    )
    for aa, zz in (("h", "a"), ("a", "h")):
        db.execute(
            """INSERT OR REPLACE INTO sports_game_teams (league,event_id,team_id,opp_id,stats)
                      VALUES(?,?,?,?,?)""",
            (s, eid, aa, zz, json.dumps(dict(completions=0, rushingAttempts=vol if aa == "h" else 0))),
        )
    if eid != "987":
        return
    log = []
    for i in range(1, 5):
        play = i == 2
        kind = ("Rush" if s == "nfl" else "Field Goal") if play else "End Period"
        log.append(
            [
                str(i),
                i,
                i,
                kind,
                value if play else 0,
                None,
                json.dumps([dict(id="85", role="rusher")]) if play else "[]",
                play,
                play,
                value if play else 0,
            ]
        )
    db.execute(
        "INSERT OR REPLACE INTO sports_game_plays_z VALUES(?,?,?,?,?)",
        (
            s,
            eid,
            4,
            "play_id,seq,period,type,yards,scoring_type,athletes,scoring,shooting,score_value",
            base64.b64encode(zlib.compress(json.dumps(log).encode())).decode(),
        ),
    )


def prep(tmp, s, monkeypatch):
    root = tmp / "new_sports"
    root.mkdir(exist_ok=True)
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-suite")
    monkeypatch.setattr(b.shutil, "disk_usage", lambda p: SimpleNamespace(free=4 * 1024**3))
    h, w = data(s)
    row = fixture(s)
    with closing(sqlite3.connect(tmp / "games.db")) as db, db:
        db.executescript(games.SCHEMA.format(ID="INTEGER PRIMARY KEY", REAL="REAL"))
        for i, (day, opp, y) in enumerate(h[1]):
            known = w["85", day, opp]
            match(db, s, known[0], op.ts(day + "T10:00:00Z"), row[8], y, 6 - i, opp)
    at = ISO(NOW - 250)
    teams = [
        Team(team_id=s + ":team:espn:" + n, league=s, abbr=tag, name=tag, observed_at=at, known_at=at)
        for n, tag in zip(("10", "11"), clubs(s))
    ]
    active = Membership(
        player_id=s + ":player:espn:85", team_id=teams[0].team_id, valid_from=at, observed_at=at, known_at=at
    )
    event = Event(
        s + ":espn:987",
        s,
        2026,
        "regular",
        teams[0].team_id,
        teams[1].team_id,
        ISO(NOW + 2700),
        "espn",
        status="scheduled",
        observed_at=at,
        known_at=at,
    )
    with closing(store.connect(tmp / "canonical.db")) as db:
        store.put_many(db, teams + [active, event])
    for app in listed.APPS:
        rr = list(row)
        if app == "prizepicks":
            rr[13] = None
        listed._path(root, s, app).write_text(json.dumps(dict(v=1, league=s, at=NOW - 4, book=app, rows=[rr])))
    history = dict(v=1, league=s, at=NOW - 5, series={lr.binding(s, row): h})
    (root / f"listed-{s}-stats.json").write_text(json.dumps(history))
    return root


def page(tmp, s, **kw):
    req = SimpleNamespace(role="admin", query=dict(sport=s, basis="splits", **kw))
    code, doc = report.admin(req, tmp)
    assert code == 200, doc
    return doc


@pytest.mark.parametrize("s", ["nba", "nfl"])
def test_real_schema_through_exact_period_and_revised_result(tmp_path, monkeypatch, s):
    root = prep(tmp_path, s, monkeypatch)
    orig = lambda: [
        hashlib.sha256(f.read_bytes()).hexdigest() for f in (tmp_path / "games.db", tmp_path / "canonical.db")
    ]
    before = orig()
    out = b.run_one(root, s, clock=lambda: NOW)
    assert out["status"] == "ok", out
    assert out["counts"]["saved"] == 2
    assert b.run_one(root, s, clock=lambda: NOW + 1)["counts"]["duplicate"] == 2
    assert orig() == before
    doc = page(tmp_path, s)
    assert doc["top"] == 2 and not doc["release"] and "$" not in json.dumps(doc)
    assert {tuple(a["record"]["quote"]["offered"]) for a in doc["rows"]} == {("over",), ("over", "under")}
    for a in doc["rows"]:
        h = a["record"]["forecast"]
        assert h["n"] == 6 and h["meetings"] == 2
        assert h["h2h"] != h["opportunity"] and "grade" not in a["record"]
    assert all(v["observed"] == 0 for v in report.summarize([doc]))
    fake = json.loads(json.dumps(doc))
    item = fake["rows"][0]
    item["record"]["forecast"]["opportunity"] += 1
    item["digest"] = op.digest(item["record"])
    with pytest.raises(ValueError, match="unreproducible"):
        report.summarize([fake])
    from sports.model import fwdrec

    monkeypatch.setattr(fwdrec, "_event_facts", lambda db, e: facts())
    for j, value in enumerate([2, 3, 3]):
        with closing(sqlite3.connect(tmp_path / "games.db")) as db, db:
            match(db, s, "987", NOW + 2700, fixture(s)[8], value, 1, clubs(s)[1])
        next_out = b.run_one(root, s, clock=lambda: NOW + 11000 + j * 7300)
        assert next_out["outcomes"] == (0 if j == 2 else 2), next_out
        snap = page(tmp_path, s)
        assert snap["last"] == min(2 + j * 2, 4)
        assert all(a["result"]["actual"] == value for a in snap["rows"])
        assert all(v["observed"] == 1 and v["line_mae"] == abs(9.5 - value) for v in report.summarize([snap]))
    pinned = page(tmp_path, s, top=2, last=2)
    assert all(a["result"]["actual"] == 2 for a in pinned["rows"])
    assert [a["digest"] for a in pinned["rows"]] == [a["digest"] for a in doc["rows"]]
    with pytest.raises(ValueError):
        report.summarize([snap, pinned])
    with pytest.raises(ValueError):
        report.summarize([dict(snap, rows=snap["rows"][:1])])
    with closing(sqlite3.connect(root / b.DIR / (s + ".db"))) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM pregame")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE outcomes SET result=NULL")


@pytest.mark.parametrize("s", ["nba", "nfl"])
def test_role_exposure_and_opponent_are_independent_and_observable(s):
    q, h, w = quote(s)
    a = p.project(q, h, w)
    assert a["n"] == 6 and a["driver"]["driver"] == ("starter" if s == "nba" else "rush_att")
    assert p.reproduce(q, a)
    assert not p.reproduce(dict(q, control=dict(q["control"], previous_clubs_only=True)), a)
    assert not p.reproduce(dict(q, history=h[1:]), a)
    assert not p.reproduce(q, dict(a, appearances=a["appearances"][:-1]))
    assert a["h2h"] == pytest.approx((10 * a["opportunity"] + 16) / 12, abs=1e-6)
    against = p.project(dict(q, opponent="SEA"), h, w)
    assert against["opportunity"] == a["opportunity"] and against["h2h"] is None
    driver = next(iter(w.values()))[3]
    driver.update({"starter": 0} if s == "nba" else {"rush_att": 25})
    assert a["opportunity"] != p.project(q, h, w)["opportunity"]
    assert p.project(dict(q, team="X"), h, w) is None
    assert p.project(dict(q, history_at=ISO(NOW - 365 * 86400)), h, w) is None
    assert p.project(q, h, dict(list(w.items())[:2])) is None
    assert p.project(dict(q, line=999), h, w) == p.project(q, h, w)
    assert p.identity(q) != p.identity(dict(q, platform="prizepicks"))
    assert p.identity(q) != p.identity(dict(q, period="q1"))
    assert p.identity(q) != p.identity(dict(q, line=19.5))
    assert p.identity(q) != p.identity(dict(q, offered={"over": None}))


def test_two_games_on_one_utc_date_different_opponents_require_both_clocks():
    q, h, w = quote("nba")
    day = h[0][0]
    w["85", day, "CHI"] = ("1000", "NY", day + "T23:00:00Z", {"starter": 1}, day + "T00:10:00Z")
    h[1] = [day, "CHI", 12]
    assert p.verified_history(["85", h, q["control"]], NOW)
    assert p.project(q, h, w)["n"] == 6
    assert p.project(q, [h[1], h[0], *h[2:]], w) is None
    h[1][1] = h[0][1]
    assert not p.verified_history(["85", h, q["control"]], NOW)
    assert p.project(q, h, w) is None


@pytest.mark.parametrize(
    "pos,val", [(12, 0), (13, -1), (1, NOW), (10, "full_game"), (11, False), (14, 1), (8, "fantasy"), (2, "")]
)
def test_no_implied_price_or_wrong_market(pos, val):
    r = fixture("nba")
    r[pos] = val
    assert not p.eligible(r, "nba", NOW)
    assert not p.eligible(fixture("nba") + [NOW], "nba", NOW)


@pytest.mark.parametrize("s", ["nba", "nfl"])
def test_no_malformed_sibling_or_ambiguous_source_can_supply_a_control(s, tmp_path, monkeypatch):
    root = prep(tmp_path, s, monkeypatch)
    listed._path(root, s, "underdog").write_text("{")
    from collections import Counter

    cnt = Counter()
    docs = p.requests(root, s, NOW, cnt)
    assert len(docs) == 1 and docs[0][0] == "prizepicks" and cnt["missing_underdog"] == 1
    assert not p.requests(root, s, NOW + 225, Counter())
    club, opp = clubs(s)
    members = {s + ":player:espn:85": club}
    events = {(NOW + 2700, frozenset((club, opp))): {s + ":espn:987", s + ":espn:988"}}
    assert not p.resolve(s, docs[0], members, events)
    next(iter(events.values())).pop()
    assert not p.resolve(s, docs[0], {}, events)
    q, _ = p.resolve(s, docs[0], members, events)
    assert q["offered"] == {"over": None}
    modified = docs[0][1].copy()
    modified[12] = 1.03
    assert not p.heads(s, [*docs, (docs[0][0], modified, *docs[0][2:])], members, events, Counter())
    h, w = data(s)
    h[2]["projection"] += 0.05
    assert not p.verified_history(h, NOW)
    assert not p.verified_history([h[0], h[1], dict(h[2], model="other")], NOW)
    monkeypatch.setenv("SPORTS_PERIOD_ROLES_" + s.upper(), "0")
    assert b.run_one(root, s, clock=lambda: NOW) == {"status": "off"}
    assert not (root / b.DIR).exists()


def test_no_results_when_appearance_team_or_actual_start_is_uncertain():
    q, h, w = quote("nfl")
    record = dict(quote=q, issued=ISO(NOW), sealed=ISO(NOW + 1))
    actual = dict(
        event=q["event"],
        start=q["start"],
        known=ISO(NOW + 16000),
        rows={"85": ["KC", "BUF", {"first_half": {"rush_yds": 0}}]},
    )
    a = facts()
    assert o.outcome(record, actual, a)["actual"] == 0
    for changed in [dict(a, not_started=None), dict(a, start_utc=ISO(NOW + 5400)), dict(a, status="scheduled")]:
        assert "actual" not in o.outcome(record, actual, changed)
    assert o.outcome(record, dict(actual, rows={}), a)["state"] == "no_verified_appearance"
    actual["rows"]["85"][2] = {}
    assert o.outcome(record, actual, a)["state"] == "no_reconciled_period"
    actual["rows"]["85"][0] = "NE"
    assert o.outcome(record, actual, a)["state"] == "assignment_changed"


def test_reject_tamper_or_crossing_lock_and_no_member_export(tmp_path):
    q, h, w = quote("nfl")
    k = p.identity(q)
    entry = [(k, q, p.project(q, h, w), NOW)]
    with closing(sqlite3.connect(":memory:")) as db:
        b.schema(db)
        with pytest.raises(TimeoutError):
            b.freeze(db, entry, NOW, True, lambda: NOW + 300)
        assert db.execute("SELECT count(*) FROM pregame").fetchone()[0] == 0
        assert b.freeze(db, entry, NOW, True, lambda: NOW) == 1
        raw, dig = db.execute("SELECT body,digest FROM pregame").fetchone()
        for v, d, x in [(raw, "fake", k), (raw, dig, "fake"), (raw + b".", dig, k)]:
            with pytest.raises(ValueError):
                b.unpack(v, d, x)
    for role, params, code in [
        ("member", {}, 403),
        ("admin", {"sport": "nba", "basis": "splits", "after": 1}, 400),
        ("admin", {"sport": "lol", "basis": "splits"}, 400),
    ]:
        assert report.admin(SimpleNamespace(role=role, query=params), tmp_path)[0] == code
