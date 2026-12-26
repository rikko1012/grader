"""Fresh full-game lines can use only the exact stat from verified historical NBA boxes."""

import json
import time
from contextlib import closing
from copy import deepcopy

import pytest

from history_point import nba_forms
from sports import listed_research as research
from sports.tests.service_contract_1215 import web_record
from sports.tests.test_listing_continuity_1213 import NOW, PP, UD, line, run, send
from sports.tests.test_period_inventory_1213 import game_db


@pytest.fixture
def slate(tmp_path, monkeypatch):
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_UD_COMBINED", "SPORTS_NBA_LATE_FORM"):
        monkeypatch.setenv(flag, "1")
    root = tmp_path / "new_sports"
    root.mkdir()
    with closing(game_db(tmp_path / "games.db")) as db, db:
        for i in range(1, 9):
            box = {
                "minutes": 31 if i != 8 else 0,
                "points": 10 + i,
                "rebounds": i,
                "assists": 2 * i,
                "threePointFieldGoalsMade": 2 if i == 2 else 0,
                "turnovers": i - 1,
                "blocks": 1 if i == 3 else 0,
                "steals": 2 if i == 2 else 0,
            }
            db.execute("UPDATE sports_game_players SET stats=? WHERE event_id=?", (json.dumps(box), str(i)))
        db.commit()
        yield root, db


def baseline(root, rows=None, book=PP):
    send(root, book, NOW, [line("points")] if rows is None else rows)
    return run(root, NOW)["research"]


def card(proof, row, book=PP):
    return web_record("nba", row, book=book, proof=proof, at=NOW + 5)


@pytest.mark.parametrize(
    "stat,values",
    [
        ("threes", [0, 2, 0]),
        ("pa", [13, 16, 19]),
        ("pr", [12, 14, 16]),
        ("ra", [3, 6, 9]),
        ("pra", [14, 18, 22]),
        ("assists", [2, 4, 6]),
        ("rebounds", [1, 2, 3]),
        ("turnovers", [0, 1, 2]),
        ("steals", [0, 2, 0]),
        ("blocks", [0, 0, 1]),
        ("stocks", [0, 2, 1]),
    ],
)
def test_new_line_uses_its_own_final_boxes_exactly_as_a_fresh_run(slate, stat, values):
    root, db = slate
    earlier = baseline(root)
    later = line(stat)
    assert research.binding("nba", later) not in earlier["series"]
    result = card(earlier, later)
    assert result["history"]["avg"] == sum(values) / len(values)
    assert result["point_estimate"]["n"] == 3
    control = research.compute(db, "nba", [later], NOW, time.monotonic() + 2)
    assert [r[-1] for r in control[research.binding("nba", later)][1]] == values
    assert result == card({"series": control}, later)
    assert result["research_only"] and not result["slip_ok"]
    assert all(result["scout"][key] is None for key in ("projection", "grade", "side", "p_side", "units"))


@pytest.mark.parametrize(
    "idx,change",
    [
        (1, NOW + 8000),
        (2, "new-game"),
        (3, "another-id"),
        (4, "Almost Same"),
        (5, "LAL"),
        (6, "DAL"),
        (7, "F"),
        (8, "ud_7540d786231be34e"),
        (10, "q1"),
        (14, 1),
    ],
)
def test_different_binding_cannot_get_any_sibling_history(slate, idx, change):
    proof = baseline(slate[0])
    row = line("pra")
    row[idx] = change
    assert "point_estimate" not in card(proof, row)


@pytest.mark.parametrize(
    "case", ["period", "another_app", "conflict", "same_name", "too_few", "absent", "disabled"]
)
def test_never_invents_a_player_or_a_missing_component(slate, case, monkeypatch):
    root, db = slate
    rows = [line("points")]
    if case == "period":
        rows[0][10] = "q1"
    if case == "conflict":
        other = line("assists")
        other[4] = "Second Person"
        rows.append(other)
    if case == "same_name":
        db.execute("UPDATE sports_game_players SET athlete_id='81' WHERE event_id='2'")
    if case == "too_few":
        db.execute("UPDATE sports_game_players SET played=0 WHERE event_id='3'")
    if case == "absent":
        db.execute(
            "UPDATE sports_game_players SET stats=?",
            (json.dumps({"minutes": 30, "points": 12, "assists": 1}),),
        )
    if case == "disabled":
        monkeypatch.setenv("SPORTS_NBA_LATE_FORM", "0")
    db.commit()
    proof = baseline(root, rows)
    assert "point_estimate" not in card(proof, line("pr"), UD if case == "another_app" else PP)


def test_optional_stats_fit_only_after_original_forms(slate, monkeypatch):
    root, db = slate
    cache = nba_forms.Pregame([line("points")], research.binding)
    regular = research.compute(db, "nba", [line("points")], NOW, time.monotonic() + 3, nba_cache=cache)
    original = b'{"v":1}'
    full = json.loads(cache.append(original, regular, NOW, research.WIRE_LIMIT, time.monotonic() + 3))
    ident = nba_forms._identity(line("points"))
    extra = {nba_forms._key(ident, stat) for stat in nba_forms.EXTRA}
    assert set(full["nba_forms"]) >= extra
    for key in extra:
        del full["nba_forms"][key]
    limit = len(nba_forms._encode(full))
    tight = cache.append(original, regular, NOW, limit, time.monotonic() + 3)
    assert len(tight) <= limit
    assert json.loads(tight) == full


def test_stocks_needs_both_ingredients(slate):
    root, db = slate
    with db:
        db.execute("UPDATE sports_game_players SET stats=json_remove(stats, '$.steals') WHERE event_id='3'")
    proof = baseline(root)
    assert "point_estimate" not in card(proof, line("stocks"))
    assert card(proof, line("blocks"))["history"]["avg"] == pytest.approx(1/3)


def test_full_cache_never_evicts_current_stats_and_no_synthetic_offers(slate, monkeypatch):
    root, _ = slate
    first = baseline(root)
    assert len(first["series"]) == 1
    assert "point_estimate" in card(first, line("pr"))
    monkeypatch.setattr(
        research,
        "WIRE_LIMIT",
        len(
            json.dumps({k: v for k, v in first.items() if k != "nba_forms"}, separators=(",", ":")).encode()
        )
        + 4,
    )
    changed = line("points")
    changed[3] = "new-native-id"
    send(root, PP, NOW + 1, [changed])
    doc = run(root, NOW + 1)
    assert doc["research"]["at"] == NOW + 1
    assert len(doc["books"][0]["rows"]) == 1
    assert doc["research"]["series"] == first["series"]
    assert "nba_forms" not in doc["research"]


def test_native_id_change_and_rollback_invalidate_reuse(slate, monkeypatch):
    root, _ = slate
    proof = baseline(root)
    changed = line("points")
    changed[3] = "updated-athlete"
    send(root, PP, NOW + 1, [changed])
    replacement = run(root, NOW + 1)["research"]
    assert replacement["token"] != proof["token"]
    assert "point_estimate" not in card(replacement, line("pr"))
    row = line("pr")
    row[3] = "updated-athlete"
    assert "point_estimate" in card(replacement, row)
    monkeypatch.setenv("SPORTS_NBA_LATE_FORM", "0")
    assert "point_estimate" not in card(replacement, row)
    disabled = run(root, NOW + 2)["research"]
    assert "nba_forms" not in disabled
    assert disabled["token"] != replacement["token"]


@pytest.mark.parametrize("bad", ["stale", "future", "moved", "broken", "replayed", "damaged", "switched"])
def test_corrupt_or_expired_form_never_replaces_a_live_line(slate, bad):
    proof = deepcopy(baseline(slate[0]))
    row = line("pa")
    if bad in ("stale", "future", "replayed"):
        proof["at"] = NOW + {"stale": -2400, "future": 10, "replayed": -120}[bad]
    if bad == "switched":
        proof["league"] = "nfl"
    if bad in ("moved", "broken", "damaged"):
        forms = proof["nba_forms"]
        ident = nba_forms._identity(row)
        key = nba_forms._key(ident, "pa")
        if bad == "moved":
            forms[key] = forms[nba_forms._key(ident, "pr")]
        if bad == "broken":
            forms[key] = {"partial": 1}
        if bad == "damaged":
            forms[key] = json.loads(json.dumps(forms[key]).replace("DET", "MIA").replace('"SA"', '"PHI"'))
    result = card(proof, row)
    assert result["offer"]["over"]["offered"]
    assert "point_estimate" not in result and result["history"]["avg"] is None


def test_deadline_or_capacity_disables_only_the_optional_output(slate, monkeypatch):
    root, db = slate
    base = baseline(root)
    original = b'{"v":1}'
    cache = nba_forms.Pregame([line("points")], research.binding)
    regular = research.compute(db, "nba", [line("points")], NOW, time.monotonic() + 3, nba_cache=cache)
    assert regular == base["series"]
    assert cache.append(original, regular, NOW, research.WIRE_LIMIT, time.monotonic() - 1) == original
    monkeypatch.setattr(nba_forms, "MAX_PLAYERS", 0)
    skipped = nba_forms.Pregame([line("points")], research.binding)
    assert not skipped.requests
