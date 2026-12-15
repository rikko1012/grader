"""The private 1H scorer must not change official settlements or impute unknown stats."""

import sqlite3
from contextlib import closing
from pathlib import Path
import pytest
from forecast_feedback import opportunity as op, single_offer
from sports import expansion_history as history, expansion_soccer as soccer, soccer_period_results as h1, store

T = op.ts(single_offer.REGISTERED) + 900
ID = "soccer:espn:eng.1:44:77"
PLAYER = "soccer:player:espn:"
MARK = "eng.1:" + ID


def final():
    def athlete(p):
        values = {"appearances": 1, "totalGoals": int(p in (1, 3)), "ownGoals": int(p == 13)}
        return dict(
            athlete=dict(id=str(p), displayName="Player " + str(p)),
            starter=True,
            stats=[dict(name=k, value=v) for k, v in values.items()],
        )

    def club(t):
        return dict(
            id=str(t),
            type="team",
            score="3" if t == 1 else "0",
            linescores=[dict(displayValue=s) for s in (("2", "1") if t == 1 else ("0", "0"))],
        )

    def goal(i, p, half, kind):
        return dict(
            id=str(i),
            type=dict(type=kind),
            scoringPlay=True,
            period=dict(number=half),
            team=dict(id="1"),
            shootout=False,
            participants=[dict(athlete=dict(id=str(p)))],
        )

    events = [goal(1, 1, 1, "penalty---scored"), goal(2, 13, 1, "own-goal"), goal(3, 3, 2, "goal")]
    events[2]["participants"].append(dict(athlete=dict(id="2")))
    body = dict(
        header=dict(
            id="44",
            league=dict(slug="eng.1"),
            competitions=[
                dict(
                    id="77",
                    status=dict(type=dict(name="STATUS_FULL_TIME", completed=True)),
                    competitors=[club(1), club(2)],
                )
            ],
        ),
        rosters=[
            dict(team=dict(id=str(t)), roster=[athlete(p) for p in range(a, a + 11)])
            for t, a in [(1, 1), (2, 12)]
        ],
        keyEvents=events,
    )
    game = dict(
        event_id=ID,
        status="final",
        competition="eng.1",
        participants=[dict(id="soccer:team:espn:" + k) for k in ("1", "2")],
    )
    game["players"] = history.roster_identity(body, game)
    return body, game


@pytest.fixture
def root(monkeypatch, tmp_path):
    path = tmp_path / "soccer"
    path.mkdir()
    monkeypatch.setattr(h1.boards, "root", lambda sport: tmp_path / sport)
    monkeypatch.setattr(op, "MIN_FREE", 0)
    monkeypatch.setenv("SCOUT_SOCCER_PERIOD_RESULTS", "1")
    return path


def prepare(root, folder, player="2", ref="native", scope="first_half", stat="goals", event=MARK):
    row = op.prediction(
        sport="soccer",
        event=event,
        player=PLAYER + player,
        stat=stat,
        period=scope,
        platform="underdog",
        offer=ref,
        revision="22",
        line=0.5,
        base=0.47,
        model="production",
        variant="private",
        baseline_at=op.iso(T - 12),
        known=op.iso(T - 5),
        start=op.iso(T + 700),
        ref=ref,
        locator=ref,
        result=op.skip("regulation_only"),
    )
    op.write(folder, [row], clock=lambda: T)
    with closing(sqlite3.connect(root / "forecasts.db")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS forecasts(id TEXT PRIMARY KEY,competition TEXT,event_id TEXT)")
        db.execute("INSERT INTO forecasts VALUES(?,?,?)", (ref, "eng.1", ID))


def record(root, body, match):
    when = op.iso(T + 8300)
    recs = (
        soccer.parse_summary(body, "eng.1", "44", when).records
        + soccer.parse_context(body, match, when).records
    )
    with closing(store.connect(root / "eng.1" / "canonical.db")) as con:
        assert store.put_many(con, recs)["invalid"] == 0


def results(folder):
    with closing(op.reader(folder)) as con:
        return con.execute("SELECT ref,actual,available FROM results ORDER BY id").fetchall()


def clock():
    return T + 10000


def test_goals_reconcile_scores_starts_and_own_goal():
    scores = h1.first_half(*final())
    assert len(scores) == 22 and scores[PLAYER + "1"] == 1
    assert scores[PLAYER + "2"] == scores[PLAYER + "3"] == scores[PLAYER + "13"] == 0


@pytest.mark.parametrize(
    "fault",
    [
        "wrong_team",
        "incomplete",
        "other_game",
        "shootout",
        "duplicated",
        "other_league",
        "nonfinal",
        "extra_time",
        "assist",
        "missing_tally",
        "own_goal",
        "incomplete_roster",
    ],
)
def test_ambiguous_timeline_not_used(fault):
    body, game = final()
    first = body["keyEvents"][0]
    if fault == "wrong_team":
        first["team"]["id"] = "2"
    if fault == "incomplete":
        body["keyEvents"].pop()
    if fault == "other_game":
        body["header"]["competitions"][0]["id"] = "88"
    if fault == "other_league":
        body["header"]["league"]["slug"] = "esp.1"
    if fault == "shootout":
        first["shootout"] = True
    if fault == "duplicated":
        body["keyEvents"][1]["id"] = first["id"]
    if fault == "nonfinal":
        game["status"] = "scheduled"
    if fault == "extra_time":
        body["header"]["competitions"][0]["status"]["period"] = 4
    if fault == "assist":
        first["participants"][0]["athlete"]["id"] = "2"
    if fault == "missing_tally":
        body["rosters"][0]["roster"][0]["stats"].pop(1)
    if fault == "own_goal":
        body["keyEvents"][1]["type"]["type"] = "goal"
    if fault == "incomplete_roster":
        body["rosters"][1]["roster"].pop()
    with pytest.raises(ValueError):
        h1.first_half(body, game)


def test_recover_both_journals_without_native_changes(root):
    body, match = final()
    record(root, body, match)
    other = single_offer.journal(root)
    for i, folder in enumerate([root, other]):
        prepare(root, folder, ref=str(i))
    original = (root / "forecasts.db").read_bytes()
    saved = (root / "eng.1" / "canonical.db").read_bytes()
    assert h1.recover(root, "soccer", {}, clock=clock) == {"settled": 2}
    assert not h1.recover(root, "soccer", {}, clock=clock)
    for i, folder in enumerate([root, other]):
        assert results(folder) == [(op.digest(["soccer", str(i)]), 0.0, T + 8300)]
    assert (root / "forecasts.db").read_bytes() == original
    assert (root / "eng.1" / "canonical.db").read_bytes() == saved


@pytest.mark.parametrize(
    "fault",
    [
        "no_tally",
        "nonstarter",
        "full",
        "nonzero",
        "other_stat",
        "other_event",
        "disabled",
        "different_root",
        "future",
    ],
)
def test_no_automatic_zero(root, monkeypatch, fault):
    body, match = final()
    who = body["rosters"][0]["roster"][1]
    if fault == "no_tally":
        who["stats"].pop(1)
    if fault == "nonstarter":
        who["starter"] = False
    if fault == "different_root":
        monkeypatch.setattr(h1.boards, "root", lambda _: Path("somewhere-else"))
    if fault == "disabled":
        monkeypatch.setenv("SCOUT_SOCCER_PERIOD_RESULTS", "0")
    record(root, body, match)
    prepare(
        root,
        root,
        player="3" if fault == "nonzero" else "2",
        scope="regulation" if fault == "full" else "first_half",
        stat="cards" if fault == "other_stat" else "goals",
        event=MARK + "5" if fault == "other_event" else MARK,
    )
    h1.recover(root, "soccer", {}, clock=(lambda: T + 7300) if fault == "future" else clock)
    assert not results(root)


def test_verified_correction_appends_without_rewriting_receipts(root):
    body, match = final()
    prepare(root, root, "3")
    prepare(root, root, "1", ref="other", scope="full_game")
    with closing(op.reader(root)) as db:
        prior = db.execute("SELECT * FROM pairs").fetchall()
    for expected in ["settled", "same_outcome"]:
        assert h1.on_final(root, body, match, op.iso(T + 8300), clock=clock) == {expected: 1}
    body["keyEvents"][0]["period"]["number"] = 2
    body["keyEvents"][2]["period"]["number"] = 1
    assert h1.on_final(root, body, match, op.iso(T + 9000), clock=clock) == {"corrected": 1}
    assert [x[1] for x in results(root)] == [0, 1]
    with closing(op.reader(root)) as db:
        assert db.execute("SELECT * FROM pairs").fetchall() == prior
