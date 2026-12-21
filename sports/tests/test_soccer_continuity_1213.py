"""Keep all regular match lines and their true source clocks."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from sports import (
    expansion_board as b,
    expansion_inventory as inv,
    expansion_offers as offers,
    pp_slate as pp,
)


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_late_matches_do_not_fall_off_a_large_board(sport, tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(f"SCOUT_{sport.upper()}_ENABLED", "1")
    monkeypatch.setattr(b, "board_limit", lambda sport: 180_000)
    monkeypatch.setattr(b, "ensure_quote_history", lambda *args: None)
    b.root(sport).mkdir(exist_ok=True, parents=True)
    saved = []
    monkeypatch.setattr(b, "record_quote_history", lambda directory, rows, observed_at, *, ud_portraits=None: saved.append(rows))
    rows = [
        dict(
            sport=sport,
            platform="underdog",
            variant="balanced",
            offer_id=str(i),
            start=(now + timedelta(minutes=i + 1)).isoformat(),
            observed_at=now.isoformat(),
            player="A goalkeeper " * 30,
            revision=hashlib.sha256(str(i).encode()).hexdigest(),
        )
        for i in range(390)
    ]
    r = b.save(sport, rows, {}, now.isoformat())
    path = b.root(sport) / "board.json"
    assert path.stat().st_size <= 180_000
    disk = json.loads(path.read_text())
    assert disk[inv.FIELD]["count"] > 0
    assert r["offers"] == saved[0] == rows
    assert b._carry(sport, "underdog", set(), now.isoformat()) == rows
    assert not b._carry(sport, "underdog", set(), (now + timedelta(seconds=305)).isoformat())
    assert b.board(SimpleNamespace(query=dict(sport=sport)))[1]["offers"] == rows
    assert b.read_board(path)["offers"] == rows
    disk[inv.FIELD]["sha"] = "0" * 64
    with pytest.raises(ValueError):
        inv.expand(disk)
    b.save(sport, rows[:1], {}, now.isoformat())
    assert b.read_board(path)["offers"] == rows[:1]


def test_paired_keepers_exact_teams_even_when_team_precedes_game(tmp_path):
    def rel(typ, i):
        return {"data": {"type": typ, "id": str(i)}}

    now = datetime.now(timezone.utc)
    p = {
        "type": "projection",
        "id": "p",
        "relationships": {
            "league": rel("league", 14),
            "game": rel("game", 10),
            "new_player": rel("new_player", 20),
            "duration": rel("duration", 11),
        },
        "attributes": {
            "start_time": (now + timedelta(hours=4)).isoformat(),
            "stat_type": "Goalie Saves (Combo)",
            "event_type": "combo",
            "projection_type": "Single Stat",
            "line_score": 5.5,
            "odds_type": "standard",
            "allowed_wager_types": "over",
            "status": "pre_game",
        },
    }
    body = {
        "data": [p],
        "meta": {"current_page": 1, "total_pages": 1, "total_count": 1},
        "included": [
            {"type": "team", "id": "30", "attributes": {"name": "Away FC", "abbreviation": "A"}},
            {"type": "team", "id": "33", "attributes": {"name": "Other", "abbreviation": "B"}},
            {"type": "league", "id": "14", "attributes": {"name": "EPL"}},
            {"type": "duration", "id": "11", "attributes": {"name": "Full"}},
            {
                "type": "game",
                "id": "10",
                "attributes": {
                    "metadata": {
                        "game_info": {"teams": {"away": {"abbreviation": "A"}, "home": {"abbreviation": "B"}}}
                    }
                },
                "relationships": {"away_team_data": rel("team", 30), "home_team_data": rel("team", 31)},
            },
            {
                "type": "new_player",
                "id": "20",
                "attributes": {
                    "combo": True,
                    "display_name": "Alpha + Bravo",
                    "team": "A/B",
                    "league_id": 14,
                    "position": "Goalkeeper",
                },
            },
            {"type": "team", "id": "31", "attributes": {"name": "Home FC", "abbreviation": "B"}},
        ],
    }
    path = tmp_path / pp.FILE
    pp.save_stream(path, [json.dumps(body).encode()], now.timestamp(), wanted={14, 5})
    with pp.Current(path, now=now.timestamp()) as slate:
        data = slate.league(14)
        assert not slate.league(5)["included"]
    assert [t["id"] for t in data["included"] if t["type"] == "team"] == ["31", "30"]
    direct = offers.prizepicks(body, "soccer", now.isoformat(), 14)
    assert offers.prizepicks(data, "soccer", now.isoformat(), 14) == direct
    assert len(direct) == 1
    assert direct[0]["team_aliases"] == [["Away FC"], ["Home FC"]]
    assert direct[0]["stat"] == "goalie_saves_combo" and list(direct[0]["sides"]) == ["over"]
    for attr, value in (
        ("stat_type", "Goalie Saves"),
        ("odds_type", "demon"),
        ("event_type", "single"),
        ("allowed_wager_types", "over_or_unknown"),
        ("status", "in_game"),
    ):
        keep = p["attributes"][attr]
        p["attributes"][attr] = value
        assert not offers.prizepicks(body, "soccer", now.isoformat(), 14)
        p["attributes"][attr] = keep


def test_invalid_game_never_erases_other_games(tmp_path):
    now = datetime.now(timezone.utc)
    f = tmp_path / "board.json"
    ok = dict(
        sport="soccer",
        platform="prizepicks",
        offer_id="o",
        revision="c",
        start=(now + timedelta(hours=1)).isoformat(),
        observed_at=now.isoformat(),
    )
    f.write_text(
        json.dumps(
            dict(
                sport="soccer",
                built_at=now.isoformat(),
                offers=[
                    None,
                    dict(ok, start=None),
                    ok,
                    dict(ok, revision=None),
                    dict(ok, observed_at="yesterday"),
                ],
                game_odds=[dict(ok, offer_id=None), dict(ok, start="invalid")],
                sources={},
            )
        )
    )
    out = b._prepared(f, f.stat(), now, "soccer")
    assert out["offers"] == [ok] and not out["game_odds"]
    assert out["invalid_rows"] == dict(offers=4, odds=2)
    f.write_text(json.dumps(dict(sport="soccer", built_at=now.isoformat(), offers=[None])))
    with pytest.raises(ValueError):
        b._prepared(f, f.stat(), now, "soccer")
