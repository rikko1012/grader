"""Archived inventory identities exercised end to end, without adding a grade."""

import json
from pathlib import Path
import time
import pytest
from sports import listed, listed_research as research
from sports.games.espn_game import stat_dict
from sports.tests.test_period_inventory_1213 import NOW, game_db

# Pinned IDs from eight full-game standard listings, 2026-12-13 14:10 UTC.
KEYS = {
    "pp_e73a9a3566e44abc": ("FTA", 6),
    "pp_77408b7675c6a070": ("FTM", 5),
    "pp_1939385109c478dd": ("FG Attempted", 9),
    "pp_f1973d98d0395e7a": ("FG Made", 6),
    "pp_92c194fe5cbf0afa": ("3PTA", 4),
    "pp_479e67f850136a6a": ("2-PT Att", 5),
    "pp_502d72e91362013f": ("2-PT Made", 3),
    "pp_defdfd70975b3269": ("Personal Fouls", 3),
}


def offer(key, label, period="full_game", combo=False):
    return listed.make_row(
        "test",
        NOW + 1200,
        "game",
        "1",
        "One Player",
        "GSW",
        "SAS",
        "G",
        key,
        label,
        period,
        4.5,
        True,
        True,
        combo,
    )


def box():
    data = json.loads(
        (Path(__file__).parent / "fixtures" / "espn_summary_nba.json").read_text(encoding="utf8")
    )
    entry = data["boxscore"]["players"][0]["statistics"][0]
    return stat_dict(entry["keys"], entry["athletes"][0]["stats"])


def replay(tmp_path, rows, facts):
    db = game_db(tmp_path / "games.db")
    try:
        db.execute("UPDATE sports_game_players SET stats=? WHERE event_id!='8'", (json.dumps(facts),))
        db.commit()
        return research.compute(db, "nba", rows, NOW, time.monotonic() + 5)
    finally:
        db.close()


def test_verified_labels_to_exact_histories(tmp_path, monkeypatch):
    monkeypatch.delenv("SCOUT_NBA_BOX_HISTORY_1213", raising=False)
    rows = [offer(k, v[0]) for k, v in KEYS.items()]
    result = replay(tmp_path, rows, box())
    assert len(result) == 8
    for row in rows:
        athlete, series, point = result[research.binding("nba", row)]
        assert athlete == "77"
        assert [r[2] for r in series] == [KEYS[row[8]][1]] * 3
        assert point["n"] == 3 and point["model"] == "history-p1"
        assert point["projection"] == pytest.approx(KEYS[row[8]][1])
        assert not any(k in point for k in ("p_side", "grade", "stake", "units", "side"))


def test_explicit_zero_is_data(tmp_path):
    stats = dict(box(), fieldGoalsMade=3, fieldGoalsAttempted=4, points=14, fouls=0)
    rows = [offer(k, v[0]) for k, v in KEYS.items() if v[0].startswith("2-") or v[0] == "Personal Fouls"]
    results = replay(tmp_path, rows, stats)
    assert len(results) == 3
    assert all(x[2]["projection"] == 0 for x in results.values())


@pytest.mark.parametrize(
    "field,bad",
    [
        ("points", 21),
        ("fieldGoalsMade", 11),
        ("freeThrowsAttempted", 4),
        ("fieldGoalsAttempted", 5),
        ("threePointFieldGoalsMade", 4.3),
        ("freeThrowsMade", False),
        ("fouls", -1),
        ("threePointFieldGoalsAttempted", None),
        ("minutes", None),
        ("minutes", 0),
    ],
)
def test_omitted_and_inconsistent_stats_stay_out(tmp_path, field, bad):
    facts = box()
    facts[field] = bad
    assert replay(tmp_path, [offer(k, v[0]) for k, v in KEYS.items()], facts) == {}


def test_identity_and_scope(tmp_path):
    rows = []
    for k, v in KEYS.items():
        rows.extend(
            [
                offer(k, "assists"),
                offer(k, v[0], "q1"),
                offer(k, v[0], combo=True),
                offer(k.replace("pp_", "ud_"), v[0]),
            ]
        )
    assert replay(tmp_path, rows, box()) == {}


def test_switch_only_affects_supplement(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_NBA_BOX_HISTORY_1213", "0")
    reg = offer("points", "Points")
    result = replay(tmp_path, [reg] + [offer(k, v[0]) for k, v in KEYS.items()], box())
    assert list(result) == [research.binding("nba", reg)]


def _club(key="NY", number=18, name="One Player", pid="77", **changes):
    return {
        "team": {"abbreviation": key, "id": str(number)},
        "athletes": [{"id": pid, "displayName": name}],
        **changes,
    }


def _cached(tmp_path, entries):
    import sqlite3
    import zlib
    from sports import listed_roster

    path = tmp_path / "cache ? proof.db" if __import__("os").name != "nt" else tmp_path / "cache # proof.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE kv(bucket,name,at,data)")
    for k, t, body in entries:
        data = zlib.compress(json.dumps(body).encode()) if isinstance(body, dict) else body
        db.execute("INSERT INTO kv VALUES(?,?,?,?)", ("espn:roster", k, t, data))
    db.commit()
    db.close()
    return listed_roster.read(path, NOW, publish_ttl=research.CACHE_AGE)


@pytest.mark.parametrize(
    "change",
    [
        "fresh",
        "late",
        "old",
        "stale_identity",
        "similar",
        "ambiguous",
        "swapped",
        "corrupt",
        "disabled",
        "wrong_club",
    ],
)
def test_research_after_team_change(tmp_path, monkeypatch, change):
    monkeypatch.setenv("SCOUT_NBA_BOX_HISTORY_1213", "0" if change == "disabled" else "1")
    row = offer("pp_e73a9a3566e44abc", "FTA")
    row[5] = "NYK"
    club = _club()
    at = NOW
    if change == "late":
        at += 1
    if change == "old":
        at -= 12 * 3600 - research.CACHE_AGE + 1
    if change == "similar":
        club = _club(name="One Player Jr.")
    if change == "swapped":
        club = _club(number=12)
    if change == "stale_identity":
        club = _club(pid="31")
    if change == "wrong_club":
        club = _club(key="BKN")
    if change == "corrupt":
        club = b"oops"
    entries = [("nba:18", at, club)]
    if change == "ambiguous":
        entries.append(("nba:21", at, _club("GS", 21)))
    resolved = _cached(tmp_path, entries)
    db = game_db(tmp_path / "games.db")
    try:
        db.execute("UPDATE sports_game_players SET stats=? WHERE event_id!='8'", (json.dumps(box()),))
        db.commit()
        output = research.compute(db, "nba", [row], NOW, time.monotonic() + 5, rosters=resolved)
        if change == "fresh":
            assert output[research.binding("nba", row)][2]["n"] == 3
        else:
            assert not output
    finally:
        db.close()


def test_exact_ud_nba_fantasy(tmp_path):
    row = offer("ud_7540d786231be34e", "Fantasy Points")
    assert row[8] == listed.stat_key("nba", "fantasy_points", row[9], False)
    bad = [
        offer(row[8], "Fantasy Score"),
        offer(row[8], "Fantasy Points", "first_half"),
        offer(row[8], "Fantasy Points", combo=True),
        offer(listed.stat_key("nba", "fantasy_score", row[9], False), row[9]),
    ]
    result = replay(tmp_path, [*bad[2:], row], box())
    assert set(result) == {research.binding("nba", row)}
    _, games, point = result[research.binding("nba", row)]
    assert [entry[2] for entry in games] == [35.7] * 3
    assert point["projection"] == 35.7
    from sports import nba_observed

    assert not any(nba_observed.admissible("nba", r) for r in bad)


@pytest.mark.parametrize(
    "field,bad",
    [
        ("rebounds", 5),
        ("offensiveRebounds", None),
        ("defensiveRebounds", -1),
        ("assists", True),
        ("steals", 1.2),
        ("blocks", None),
        ("turnovers", -1),
    ],
)
def test_missing_fantasy_components_only_hold_that_market(tmp_path, field, bad):
    row = offer("ud_7540d786231be34e", "Fantasy Points")
    fta = offer("pp_e73a9a3566e44abc", "FTA")
    facts = box()
    facts[field] = bad
    result = replay(tmp_path, [row, fta], facts)
    assert set(result) == {research.binding("nba", fta)}


def test_negative_ud_fantasy_is_real(tmp_path):
    row = offer("ud_7540d786231be34e", "Fantasy Points")
    facts = {k: 0 for k in box()}
    facts.update(minutes=2, turnovers=2)
    result = replay(tmp_path, [row], facts)
    assert result[research.binding("nba", row)][2]["projection"] == -2
