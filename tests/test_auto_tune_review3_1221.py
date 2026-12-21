"""auto-tune-1221 review 3 on the web service: the CS2 public record printed the daily map's chance with no no_higher guard and
without the layer below it (a chance that was never served), and a lowered chance could take a row from under the 95% POTD /
slip guard on the CS2 board. No sports imports."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for k in ("AUTO_TUNE", "AUTO_TUNE_CS2", "SCOUT_CAL_CHANCE", "CAL_TIER_1220", "CAL_TIER_1220_OWNER_ON"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path / "auto"))
    at.reset_cache()
    yield
    at.reset_cache()


def _version(over_wins, under_wins):
    rows = []
    for i in range(1500):
        side = "over" if i % 2 else "under"
        p = (0.55, 0.6, 0.66, 0.72, 0.96, 0.97)[i % 6]
        win = over_wins if side == "over" else under_wins
        rows.append({"key": "hs|12", "side": side, "p": p, "y": int(win), "t": (NOW - timedelta(hours=1 + i)).isoformat(),
                     "ev": f"m{i // 3}"})
    at.daily("cs2", rows, d=at.default_dir(), now=NOW)


def test_cs2_record_prints_only_what_was_served(monkeypatch, tmp_path):
    import esports_cal
    _version(over_wins=True, under_wins=False)                               # Overs raised, Unders lowered
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    esports_cal.configure(tmp_path)
    doc = esports_cal.mark_live(tmp_path, now=NOW)
    assert doc["tags"][-1]["kind"] == "auto" and doc["tags"][-1]["base"] is None
    logged = "2026-12-22T10:00:00+00:00"
    ex = {"rows": [{"p": p, "prop": "hs", "scope": "12", "logged": logged} for p in (0.66, 0.34, 0.97, 0.03)], "pushes": []}
    fx = esports_cal.forward_export(ex)["rows"]
    obj = esports_cal._obj()
    for r, x in zip(ex["rows"], fx):
        served = esports_cal._pair(obj, "hs", "12", r["p"], None)
        printed = x["p"] if "cal_v" in x else r["p"]
        assert printed == pytest.approx(served[0] if served else r["p"], abs=1e-4), (r, x, served)
    assert "cal_v" not in fx[0]                                              # an Over the map would RAISE: never printed raised
    assert fx[1]["cal_v"].startswith("auto-cs2-") and fx[1]["p"] > 0.34      # an Under it lowers: printed lowered
    assert "cal_v" not in fx[2] and "cal_v" not in fx[3]                     # 97% either side: never moved


def test_cs2_board_never_moves_a_chance_from_under_the_95_percent_guard(monkeypatch):
    import esports_cal
    _version(over_wins=False, under_wins=False)                              # both sides lowered
    rows = [{"side": "Less", "p": 0.965, "grade": "A+", "units": 2.0, "prop": "hs", "scope": "12"},
            {"side": "Less", "p": 0.72, "grade": "A-", "units": 1.5, "prop": "hs", "scope": "12"}]
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    out = esports_cal.cs2_rows(json.loads(json.dumps(rows)))
    assert out[0] == rows[0]                                                 # 96.5%: untouched
    assert out[1]["p"] < 0.72 and out[1]["units"] <= 1.5                     # below the guard: lowered as before


def test_cs2_goblin_card_never_reads_the_standard_map(monkeypatch):
    import esports_cal
    _version(over_wins=False, under_wins=False)
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()

    def card(lt):
        return {"grade": {"prop": "hs", "line_type": lt, "p_more": 0.3, "p_less": 0.7, "grade": "C", "grade_less": "B+",
                          "units": 0.0, "units_less": 1.0},
                "verdict": {"side": "Less", "p": 0.7, "grade": "B+", "units": 1.0, "prop": "hs"}, "scope": "12"}
    std, gob = esports_cal.cs2_card(card("standard")), esports_cal.cs2_card(card("goblin"))
    assert std["grade"]["p_less"] < 0.7 and std["verdict"]["p"] < 0.7                 # the standard card is lowered
    assert gob["grade"] == card("goblin")["grade"] and gob["verdict"] == card("goblin")["verdict"]   # the goblin is not
