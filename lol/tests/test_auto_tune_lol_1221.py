"""auto-tune-1221 on LoL (lol/cal.auto): the daily version wins while live; off = lc-1 / ec-1 exactly as before."""
import json
import random
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at
from lol import cal

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _auto(monkeypatch, tmp_path):
    for k in ("AUTO_TUNE", "AUTO_TUNE_LOL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path / "auto"))
    at.reset_cache()
    rnd = random.Random(4)
    rows = []
    for i in range(2500):
        p = rnd.uniform(0.5, 0.85)
        side = rnd.choice(("over", "under"))
        rows.append({"key": rnd.choice(("kills|12", "assists|12")), "side": side, "p": p, "ev": f"s{i // 5}",
                     "y": int(rnd.random() < 0.5 + (p - 0.5) * 0.4), "t": (NOW - timedelta(days=rnd.uniform(0, 40))).isoformat()})
    at.daily("lol", rows, d=at.default_dir(), now=NOW)
    yield
    at.reset_cache()


RECS = [{"stat": st, "platform": "prizepicks", "line": 4.5, "lambda": 4.0, "nb_size": 8.0, "sides": None, "odds_type": "standard",
         "scope": "12", "p_over": po, "p_under": round(0.97 - po, 4), "p_push": 0.03}
        for st in ("kills", "assists") for po in (0.30, 0.48, 0.66)]


def test_off_is_byte_identical_and_on_keeps_side_and_push(monkeypatch):
    before = [json.dumps(cal.adjust(r), sort_keys=True) for r in RECS]
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    for r in RECS:
        ca = cal.adjust(r)
        assert ca["src"] == "auto" and ca["v"].startswith("auto-lol-2026-12-21:") and ca["pp"] == 0.03
        assert (ca["po"] >= ca["pu"]) == (r["p_over"] >= r["p_under"]) and ca["po"] + ca["pu"] == pytest.approx(0.97, abs=2e-4)
        assert cal.version_enabled(ca["v"])
    monkeypatch.setenv("AUTO_TUNE_LOL", "0")
    assert [json.dumps(cal.adjust(r), sort_keys=True) for r in RECS] == before
    assert not cal.version_enabled("auto-lol-2026-12-21:abc")


def test_an_lc1_market_that_is_on_keeps_lc1(monkeypatch):
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    on = {"params": {"kills:prizepicks": {"on": True, "theta": [0.0, 1.0, 0.0, 0.0, 0.0, 0.0]}}, "sha": "s"}
    monkeypatch.setattr(cal, "load", lambda *a, **k: (on, "test"))
    monkeypatch.setattr(cal, "features", lambda rec: [1.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    monkeypatch.setattr(cal, "q_of", lambda theta, x: 0.6)
    assert cal.adjust(RECS[0])["v"] == f"{cal.VERSION}:s"                 # kills: lc-1 ON -> lc-1
    assert cal.adjust(RECS[3])["src"] == "auto"                           # assists: no lc-1 market -> the daily map


def test_review2_a_raised_lol_chance_never_serves_and_specials_keep_the_old_layer(monkeypatch, tmp_path):
    # the LoL shown chance also sets the grade and units: the daily map may only lower the favoured side (review 2, A)
    d = tmp_path / "up"
    rows = [{"key": "kills|12", "side": "over", "p": 0.6, "y": 1, "ev": f"s{i}", "t": (NOW - timedelta(hours=1 + i)).isoformat()}
            for i in range(400)]
    at.daily("lol", rows, d=d, now=NOW)
    monkeypatch.setenv("AUTO_TUNE_DIR", str(d))
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    rec = dict(RECS[2], stat="kills", p_over=0.582, p_under=0.388)         # Over favoured 0.60 (decided)
    assert at.side_chance("lol", "kills|12", "over", 0.60) > 0.60
    assert cal.adjust(rec) == cal.ec1(rec)                                 # raised -> the layer below (ec-1 / raw)
    assert cal.auto(dict(rec, odds_type="goblin")) is None                 # a special line keeps the old layer
