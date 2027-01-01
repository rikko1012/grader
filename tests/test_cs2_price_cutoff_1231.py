"""Missing baseline quotes can establish the start, but can never supply a price."""
import sqlite3
from contextlib import closing
from datetime import date

import pytest

import moneyline
import research_cs2 as research


@pytest.fixture
def log(tmp_path, monkeypatch):
    db = tmp_path / "ml.db"
    monkeypatch.setattr(moneyline, "db_path", lambda: db)
    day = date.today().isoformat() + "T"
    with closing(sqlite3.connect(db)) as con:
        con.executescript(moneyline._SCHEMA)

        def add(mid, at, price, start="12:00Z", model=moneyline.MODEL_VERSION):
            con.execute("""INSERT INTO ml_forecasts
                           (match_id, model_version, logged_ts, prob_a, team_a, team_b, start, available)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (mid, model, day + at, price, "Vitality", "Aurora", day + start, int(price is not None)))
            con.commit()

        yield add


def test_missing_quote_moves_cutoff_even_when_logged_after_start(log):
    log("hltv:1", "09:00Z", .40)
    log("hltv:1", "09:59:59.999999Z", .52)
    log("hltv:1", "10:00Z", .61)  # exactly at the corrected start
    log("hltv:1", "10:15Z", .73)
    log("hltv:1", "10:30Z", None, "12:00+02:00")
    log("hltv:2", "10:01Z", .69)  # no valid price before the corrected start
    log("hltv:2", "10:30Z", None, "10:00Z")
    log("hltv:3", "10:15Z", .65)  # independent schedule
    assert research._load_prices() == [
        ("hltv:1", "Vitality", "Aurora", .52),
        ("hltv:3", "Vitality", "Aurora", .65),
    ]


def test_unpriced_rows_and_other_models_never_replace_a_price(log):
    log("hltv:4", "09:00Z", .61)
    log("hltv:4", "10:00Z", 0.0)
    log("hltv:4", "10:30Z", None)
    log("hltv:4", "10:45Z", .99, model="ml-candidate-1")
    log("hltv:4", "11:00Z", None, "09:30Z", model="ml-sides-2")
    log("hltv:5", "10:00Z", None)
    log("hltv:6", "10:00Z", .98, model="ml-candidate-1")
    rows = research._load_prices()
    assert rows == [("hltv:4", "Vitality", "Aurora", 0.0)]
    assert research.team_price(rows[0][1:], "Vitality") == 0.0
    assert research.team_price(rows[0][1:], "Aurora") == 1.0


def test_bad_probabilities_cannot_displace_last_valid_price(log):
    log("hltv:7", "09:00Z", 1.0)
    log("hltv:7", "09:15Z", -0.1)
    log("hltv:7", "09:30Z", 1.1)
    log("hltv:7", "09:45Z", "unavailable")
    assert research._load_prices() == [("hltv:7", "Vitality", "Aurora", 1.0)]
