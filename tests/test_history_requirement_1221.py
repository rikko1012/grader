"""Show a refused model's exact history requirement, never an inferred probability."""
import json
from copy import deepcopy
from datetime import timedelta

import pytest

import workspace_newsports as web
from sports.new_sports import forecast, member
from sports.tests import test_new_sports_member_1211 as fixtures


@pytest.fixture(autouse=True)
def fresh():
    fixtures.clock()


MARKETS = {
    "cfb": ("pass_td", "pass_td", "pass_att"),
    "cbb": ("points", "pts", "min"),
    "wnba": ("rebounds", "reb", "min"),
    "nhl": ("shots_on_goal", "shots_on_goal", "minutes"),
    "mlb": ("hits", "hits", "plate_appearances"),
    "cod": ("kills", "kills", "rounds"),
    "valorant": ("kills", "kills", "rounds"),
}


def sample(sport, count, *, exposure=15):
    stat, target, field = MARKETS[sport]
    scope = "map1" if sport in ("cod", "valorant") else "full_game"
    o = fixtures.offer(sport=sport, stat=stat, scope=scope)
    proof = fixtures.proof(o)
    now = fixtures.NOW
    games = [{"sport": sport, "player_id": proof["player_id"], "event_id": f"{sport}:past:{i}",
              "scope": scope, "start": fixtures.iso(now - timedelta(days=i + 2)),
              "known_at": fixtures.iso(now - timedelta(days=i + 1)), "stats": {target: 1, field: exposure},
              "context": {"mode": forecast.SND, "title_id": "A"}} for i in range(count)]
    r = forecast.forecast(o, proof, games, [], forecast_at=now, title_id="A")
    r.update(shadow={"clock": "wall"}, captured_at=fixtures.iso(now))
    return o, r


def snapshot(tmp_path, o, r):
    fixtures.offers_file(tmp_path, o["sport"], [o])
    fixtures.put(tmp_path, r)
    return member.build(tmp_path, o["sport"], now=fixtures.NOW, env={})


@pytest.mark.parametrize("sport", MARKETS)
def test_prospective_receipt_only_on_board_and_card(tmp_path, sport):
    n = 1 if sport in ("cbb", "valorant", "cod") else 3
    o, r = sample(sport, n)
    assert r["status"] == "insufficient_history", r
    doc = snapshot(tmp_path, o, r)
    row, = doc["rows"]
    assert row["quote"]["missing_reason"] == "forecast_not_ok"
    assert row["quote"]["history_requirement"]["usable_games"] == n
    unit = "map" if sport in ("cod", "valorant") else "game"
    where = "in one mode" if sport == "cod" else "for this stat"
    message = f"{n} usable {unit}{'s' if n != 1 else ''} {where}. The model needs {forecast.MIN_GAMES}."
    rec = web._record(row, sport)
    snap = {"index": {(o["platform"], row["row_id"]): {"row": row, "rec": rec}}}
    status, card = web.line_doc(None, sport, o["platform"], row["row_id"], snap)
    assert status == 200 and card["forecast"] is None
    for view in (rec, card["record"]):
        scout = view["scout"]
        assert scout["hold"] == {"short": "No forecast", "reason": message}
        assert scout["validation"]["detail"] == message
        assert view["research_only"] and not view["slip_ok"]
        assert all(scout.get(k) is None for k in ("p_side", "side", "projection", "grade", "model_grade", "units"))


@pytest.mark.parametrize("case", ["event", "player", "proof", "identity", "period", "side", "clock",
                                  "stale", "future", "prior_model", "false_n", "minimum", "at_minimum",
                                  "negative", "inactive", "probability", "no_exposure"])
def test_cannot_explain_a_different_or_invalid_refusal(tmp_path, case, monkeypatch):
    o, r = sample("cfb", 3, exposure=None if case == "no_exposure" else 20)
    if case == "event":
        r["quote"]["event_id"] += "2"
    elif case == "player":
        r["quote"]["player_id"] += "2"
    elif case == "proof":
        r["identity"]["proof"]["provider_event_id"] += "2"
    elif case == "identity":
        r["identity"]["resolved"] = False
    elif case == "period":
        r["period"] = "q1"
    elif case == "side":
        r["quote"]["sides"] = {"over": {}}
    elif case == "clock":
        r["shadow"]["clock"] = "replay"
    elif case == "stale":
        r["forecast_at"] = fixtures.iso(fixtures.NOW - timedelta(seconds=member.FORECAST_MAX_AGE_S+1))
        r["identity"]["checked_at"] = r["forecast_at"]
        for k in ("event_observed_at", "player_observed_at"):
            r["identity"]["proof"][k] = r["forecast_at"]
    elif case == "future":
        r["forecast_at"] = fixtures.iso(fixtures.NOW + timedelta(seconds=1))
    elif case == "prior_model":
        r["artifact_sha256"] = "old"
    elif case == "false_n":
        r["usable_games"] = True
    elif case == "minimum":
        r["min_games"] += 1
    elif case == "at_minimum":
        r["usable_games"] = r["min_games"]
    elif case == "negative":
        r["usable_games"] = -1
    elif case == "inactive":
        o["start"] = fixtures.iso(fixtures.NOW)
    elif case == "probability":
        r["outcome_probs"] = {"over": .9}
    elif case == "no_exposure":
        assert r["status"] == "missing_exposure"
    fixtures.offers_file(tmp_path, "cfb", [o], source=False)
    (tmp_path / forecast.DB_NAME).touch()
    monkeypatch.setattr(member, "source_success", lambda *_: fixtures.NOW.timestamp())
    monkeypatch.setattr(member, "_ro", lambda *_: forecast._connect(":memory:"))
    monkeypatch.setattr(member, "_receipts_for", lambda *_: [("id", json.dumps(r))])
    doc = member.build(tmp_path, "cfb", now=fixtures.NOW, env={})
    assert len(doc["rows"]) == (case != "inactive")
    assert all("history_requirement" not in row["quote"] for row in doc["rows"])


def test_newer_conflicting_refusal_wins(tmp_path):
    o, r = sample("cfb", 3)
    fixtures.put(tmp_path, r)
    newer = dict(r, status="missing_exposure")
    row, = snapshot(tmp_path, o, newer)["rows"]
    assert row["quote"]["missing_reason"] == "forecast_not_ok"
    assert "history_requirement" not in row["quote"]


def test_quote_renewal_cannot_rejuvenate_detail_or_displace_a_line(tmp_path):
    o, r = sample("cfb", 3)
    doc = snapshot(tmp_path, o, r)
    original = deepcopy(doc["rows"][0])
    assert "history_requirement" in original["quote"]
    member.fit_rows(doc, 5, len(member._canon(doc).encode()) - 1)
    row, = doc["rows"]
    assert "history_requirement" not in row["quote"]
    original["quote"]["history_requirement"]["until"] = fixtures.iso(fixtures.NOW - timedelta(seconds=1))
    assert "usable" not in web._record(original, "cfb")["scout"]["hold"]["reason"]


def test_conflicting_reconfirmation_is_not_evidence_of_this_count(tmp_path):
    from sports.new_sports import shadow
    o, r = sample("cfb", 1)
    key = f"cfb|{o['platform']}|{o['offer_id']}|{o['line']}"
    con = shadow._ledger(tmp_path / member.LEDGER_DB)
    with con:
        con.execute("INSERT INTO capture_outcomes VALUES(?,?,?,?)",
                    (key, r["quote_hash"], "ok", fixtures.iso(fixtures.NOW)))
    con.close()
    row, = snapshot(tmp_path, o, r)["rows"]
    assert row["quote"]["missing_reason"] == "forecast_not_ok"
    assert "history_requirement" not in row["quote"]
