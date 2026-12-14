"""Real database schema, two independent players, actual worker and card wire format."""

import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from collections import Counter
import pytest
from forecast_feedback import opportunity as op
from history_point import paired
from sports import listed, listed_research as lr, store
from sports.contracts import Membership
from sports.model import pair_store as ledger, pair_report as report, pair_forms as forms, period_report
from sports.tests.test_period_roles_1214 import prep, clubs, NOW, ISO, match
from sports.tests.test_td_split_1214 import facts


def raw(lg):
    c, d = clubs(lg)
    names = ("First Guard", "Second Guard")
    stat, raw, label, position = (
        ("points", "Points (Combo)", "Points", "PG")
        if lg == "nba"
        else ("rush_yds", "Rush Yards (Combo)", "Rush Yards (Combo)", "RB")
    )

    def row(k, p, n, team, opp, combo):
        sid = listed.stat_key(lg, raw, label, True, True) if combo else stat
        return listed.make_row(
            k, NOW + 2700, "9", p, n, team, opp, position, sid, label, "full_game", 29.5, True, True, combo
        )

    return [
        row("121", "291", names[0], c, d, False),
        row("122", "292", names[1], d, c, False),
        row("129", "299", " + ".join(names), c + "/" + d, d + " @ " + c, True),
    ]


def second(db, lg, eid, value):
    st = (
        {"minutes": 31, "points": value}
        if lg == "nba"
        else {"rushing.rushingYards": value, "rushing.rushingAttempts": 3}
    )
    db.execute(
        """INSERT OR REPLACE INTO sports_game_players
    (league,event_id,athlete_id,team_id,opp_id,played,stats,starter)
    VALUES(?,?,'84','a','h',1,?,1)""",
        (lg, eid, json.dumps(st)),
    )


def seed(tmp, s, mp):
    root = prep(tmp, s, mp)
    at = ISO(NOW - 240)
    with closing(store.connect(tmp / "canonical.db")) as db:
        store.put_many(
            db,
            [
                Membership(
                    player_id=s + ":player:espn:84",
                    team_id=s + ":team:espn:11",
                    valid_from=at,
                    observed_at=at,
                    known_at=at,
                )
            ],
        )
    with closing(sqlite3.connect(tmp / "games.db")) as db, db:
        for i in range(6):
            if i not in (2, 4):
                db.execute(
                    "UPDATE sports_game_games SET away_abbr=? WHERE event_id=?", (clubs(s)[1], str(100 + i))
                )
            second(db, s, str(100 + i), 18 - i)
    a, b, q = raw(s)
    book = dict(book="prizepicks", v=1, league=s, at=NOW - 3, rows=[a, b, q])
    listed._path(root, s, "prizepicks").write_bytes(op.encode(book))
    sample = ["2026-10-02", "MIA", 3]
    research = {lr.binding(s, a): ["85", [sample], None], lr.binding(s, b): ["84", [sample], None]}
    (root / f"listed-{s}-stats.json").write_bytes(op.encode(dict(v=1, league=s, at=NOW - 8, series=research)))
    return root, book


def page(tmp, s, **params):
    req = SimpleNamespace(role="admin", query=dict(sport=s, basis="pairs", **params))
    code, data = period_report.admin(req, tmp)
    assert code == 200, data
    return data


@pytest.mark.parametrize("s", ["nba", "nfl"])
def test_full_path_replay_no_member_projection_corrections(tmp_path, monkeypatch, s):
    root, app = seed(tmp_path, s, monkeypatch)
    info = ledger.run(root, s, clock=lambda: NOW)
    assert info["status"] == "ok", info
    assert info["published"] == info["counts"]["saved"] == 1, info
    assert ledger.run(root, s, clock=lambda: NOW + 1)["counts"]["saved"] == 0
    board = (200, op.encode({"books": [app]}), "application/json")
    code, data, kind = paired.include(board, root, s, lambda p: p.read_bytes(), NOW + 2)
    proof = json.loads(data)["pair_forms"]
    r = app["rows"][-1]
    pair = paired.checked(s, "prizepicks", r, proof, NOW + 2)
    assert pair["model"] == "paired-p1" and [x["n"] for x in pair["components"]] == [6, 6]
    assert pair["projection"] == round(sum(c["mean"] for c in pair["components"]), 2)
    assert paired.checked(s, "underdog", r, proof, NOW + 2) is None
    assert not paired.checked(s, "prizepicks", r, proof, NOW + 224)
    assert paired.include(board, root, s, lambda p: b"broken", NOW + 1) == board
    for offset, new in [
        (1, NOW + 1111),
        (2, "42"),
        (3, "999"),
        (0, "125"),
        (4, "Some + Other"),
        (10, "q1"),
        (11, 32.5),
        (12, None),
        (13, False),
        (14, 0),
        (8, "other"),
    ]:
        alternate = list(r)
        alternate[offset] = new
        assert paired.checked(s, "prizepicks", alternate, proof, NOW + 1) is None
    first = page(tmp_path, s)
    assert first["top"] == 1 and first["last"] == 0
    assert all(k["observed"] == 0 for k in report.summarize([first]))
    item = first["rows"][0]["record"]
    assert item["forecast"]["meetings"] == [6, 6]
    assert item["forecast"]["opponent"] is not None
    assert not any(t in pair for t in ("grade", "side", "units", "p_side", "payout"))
    from sports.model import fwdrec

    monkeypatch.setattr(fwdrec, "_event_facts", lambda db, e: facts())
    for n, val in enumerate((None, 0, 2, 2)):
        with closing(sqlite3.connect(tmp_path / "games.db")) as db, db:
            match(db, s, "987", NOW + 2700, app["rows"][0][8], 12, 3, clubs(s)[1])
            if val is not None:
                second(db, s, "987", val)
        saved = ledger.run(root, s, clock=lambda: NOW + 11000 + n * 7500)
        assert saved["status"] == "ok", saved
        snap = page(tmp_path, s)
        assert snap["last"] == min(3, n + 1)
        assert snap["rows"][0]["digest"] == first["rows"][0]["digest"]
        metrics = report.summarize([snap])
        if not n:
            assert snap["rows"][0]["result"]["state"] == "no_verified_appearance"
        else:
            assert {v["line_mae"] for v in metrics} == {29.5 - 12 - val}
    assert page(tmp_path, s, top=1, last=2)["rows"][0]["result"]["actual"] == 12
    snap["rows"][0]["record"]["forecast"]["display"]["total"] += 3
    snap["rows"][0]["digest"] = op.digest(snap["rows"][0]["record"])
    with pytest.raises(ValueError, match="reproduce"):
        report.summarize([snap])


@pytest.mark.parametrize(
    "pos,val",
    [
        (14, 0),
        (8, "pp_combo_unknown"),
        (3, "placeholder"),
        (4, "X + X"),
        (5, "NY/NY"),
        (6, "Cross-game combo"),
        (9, "Anytime"),
        (10, "first_half"),
        (13, 1.1),
    ],
)
def test_reject_nonmatching_two_athlete_stat(pos, val):
    q = raw("nba")[-1]
    q[pos] = val
    assert not paired.parse("nba", q, NOW)


def test_unverified_identity_and_old_games_do_not_create_pair(tmp_path, monkeypatch):
    root, app = seed(tmp_path, "nba", monkeypatch)
    extra = list(app["rows"][0])
    extra[3] = "411"
    app["rows"].append(extra)
    listed._path(root, "nba", "prizepicks").write_bytes(op.encode(app))
    assert not forms.collect(root, "nba", NOW, Counter())
    assert ledger.run(root, "nba", clock=lambda: NOW)["published"] == 0
    monkeypatch.setenv("SPORTS_PAIRED_FORMS", "0")
    assert ledger.run(root, "nba", clock=lambda: NOW)["status"] == "off"
