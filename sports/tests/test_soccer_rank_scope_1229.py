"""Starter-only ranking proof. The values here are synthetic on a verified historical role fixture."""
from contextlib import closing
import json

import pytest

from sports import expansion_forecasts as fc, expansion_settle as es

EVENT = "soccer:espn:bra.1:401841319:401841319"
SUB = "soccer:player:espn:268472"
STARTER = "soccer:player:espn:158272"
START = "2026-11-25T23:00:00Z"
AT = "2026-11-25T22:00:00Z"
KNOWN = "2026-11-26T01:00:00Z"


@pytest.fixture(autouse=True)
def root(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    for flag in ("SOCCER_SUBVOID_1220", "SOCCER_STARTER_RANK_1229", "SOCCER_TENNIS_RECORD_STREAM"):
        monkeypatch.delenv(flag, raising=False)


def seed(fid="a", player=SUB, outcome="under", review=None, **kw):
    ident = dict(competition="bra.1", event_id=EVENT, player_id=player)
    f = dict(id=fid, identity=ident, sport="soccer", scope="full_game", stat="shots", line=2.0, p_side=.7, side="under",
             grade="A", grade_policy="gp-3", platform="prizepicks", offer_id="offer-" + fid, offer_revision="revision-" + fid,
             model_version="expansion-count-predictive-v1.1", start=START, made_at=AT, history_scope="regulation")
    f.update(kw)
    rv = dict(outcome=outcome, actual={"under": 1, "over": 3, "push": 2}[outcome], known_at=KNOWN, forecast_id=fid)
    rv.update(review or {})
    with closing(fc.connect("soccer")) as db, db:
        db.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?)", (fid, "k" + fid, "bra.1", EVENT, START, json.dumps(f)))
        db.execute("INSERT INTO reviews VALUES (?,?,?,?)", ("r" + fid, fid, KNOWN, json.dumps(rv)))


@pytest.mark.parametrize("mode", ["stream", "legacy", "noindex"])
def test_record_starter_scope_is_independent_of_outcome_and_does_not_change_the_ledger(monkeypatch, mode):
    seed("early", platform="different_rule", made_at="2026-11-25T21:00:00Z")
    seed()
    seed("b", "soccer:player:espn:334382", "over", platform="underdog", p_side=.76)
    seed("c", "soccer:player:espn:409662", "push")
    seed("starter", STARTER, "over", p_side=.71)
    seed("unknown", "soccer:player:espn:999999", "under", p_side=.72)
    if mode == "legacy":
        monkeypatch.setenv("SOCCER_TENNIS_RECORD_STREAM", "0")
    if mode == "noindex":
        with closing(fc.connect("soccer")) as db, db:
            db.execute("DROP INDEX reviews_forecast")
    picks = ["early", "a", "b", "c", "starter", "unknown"]
    before = es.results("soccer", picks)
    assert len(before) == 6
    doc = es.record("soccer")
    # A superseded, otherwise countable line never gets a second chance to enter the band.
    assert (doc["forecasts"], doc["bands"][-1]["wins"], doc["bands"][-1]["losses"], doc["bands"][-1]["pushes"]) == (5, 2, 2, 1)
    assert doc["ranking_bands"][-1] == dict(name="65%+", wins=1, losses=1, pushes=0, printed=.715)
    assert doc["ranking_scope"] == dict(version="soccer-starter-1229", basis="unique_prop",
                                        excluded_nonstarters=3, games_verified=159)
    assert es.results("soccer", picks) == before


@pytest.mark.parametrize("change", [
    {"platform":"unsupported"}, {"scope":"second_half"}, {"scope":"first_half"}, {"scope":"regulation"},
    {"model_version":"other"}, {"offer_revision":None}, {"grade_policy":"other"}, {"sport":"tennis"},
    {"history_scope":"full_game"}, {"settle_scopes":["full_game", "regulation"]},
    {"settlement_scope":"regulation_plus_extra_time"}, {"start":"2026-11-25T23:00:01Z"}, {"made_at":START},
    {"review":{"known_at":"2026-12-14T05:00:00Z"}}, {"review":{"known_at":START}},
    {"review":{"participation":["did_not_play"]}}, {"review":{"supersedes":"older"}},
    {"review":{"forecast_id":"other"}}, {"player":STARTER}, {"player":"soccer:player:espn:999999"},
    {"identity":{"competition":"ita.1","event_id":EVENT,"player_id":SUB}},
    {"identity":{"competition":"bra.1","event_id":EVENT+"1","player_id":SUB}}
])
def test_unknown_ambiguous_revised_or_different_policy_never_removed(change):
    seed(**change)
    doc = es.record("soccer")
    assert doc["forecasts"] == 1 and "ranking_scope" not in doc and "ranking_bands" not in doc


@pytest.mark.parametrize("flag", ["SOCCER_SUBVOID_1220", "SOCCER_STARTER_RANK_1229"])
def test_source_and_rule_switches_invalidate_cached_ranking(monkeypatch, flag):
    seed()
    status, doc = es._record_response("soccer")
    assert status == 200 and doc["ranking_scope"]["excluded_nonstarters"] == 1
    monkeypatch.setenv(flag, "0")
    status, raw = es._record_response("soccer")
    assert status == 200 and raw == {k:v for k,v in doc.items() if not k.startswith("ranking_")}


def test_incomplete_or_changed_archive_never_applies(monkeypatch, tmp_path):
    from sports import soccer_rank_scope as roles
    seed()
    bad = tmp_path / "incomplete"
    bad.write_text(roles.ARCHIVE.read_text(encoding="ascii").splitlines()[0])
    monkeypatch.setattr(roles, "ARCHIVE", bad)
    roles.archive.cache_clear()
    try:
        assert "ranking_bands" not in es.record("soccer")
    finally:
        roles.archive.cache_clear()


def test_latest_review_void_cannot_be_excluded_twice():
    seed()
    with closing(fc.connect("soccer")) as db, db:
        db.execute("INSERT INTO reviews VALUES (?,?,?,?)", ("next", "a", KNOWN, json.dumps({
            "forecast_id":"a", "outcome":None, "actual":None, "participation":["did_not_play"],
            "known_at":KNOWN, "void_rule":"soccer_sub_not_started"})))
    doc = es.record("soccer")
    assert doc["forecasts"] == 0 and "ranking_bands" not in doc
    assert es.results("soccer", ["a"])["a"]["void"] is True
