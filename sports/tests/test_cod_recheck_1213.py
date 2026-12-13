"""Reproduce the earlier-slot receipt before testing the corrected start."""
from contextlib import closing
from datetime import timedelta
import json

import pytest

from sports.new_sports import cod_recheck, cod_slots, forecast, identity, member
from sports.tests.test_cod_paired_1213 import AT, EARLY, LATE, slate

CHECK = "2026-12-13T10:30:00+00:00"


def fixture(path):
    offers, events, players = slate()
    pair = cod_slots.paired(offers, events, players, AT)
    for i, o in enumerate(offers):
        o.update(offer_id=str(i), revision="one", line=9.5, scope="map2", sides={"over": {}, "under": {}})
    o = offers[8]
    proof = pair[cod_slots.person(o)]
    assert proof["source_start"] == EARLY
    quote, qh, _ = forecast.quote_of(o, identity.instant(AT))
    row = dict(version=forecast.VERSION, artifact_sha256=forecast.ARTIFACT_SHA256, inputs_hash="same-model-data",
               sport="cod", quote=quote, quote_hash=qh, forecast_at=AT, start_at=o["start"],
               platform=o["platform"], offer_id=o["offer_id"], event_id=proof["event_id"],
               player_id=proof["player_id"], market=o["stat"], period=o["scope"], line=o["line"],
               availability_mode="observed", evidence="prospective", shadow={"clock":"wall"},
               status="ok", identity=proof, projection=9.9,
               outcome_probs={"over": .55, "under": .45, "push": 0.})
    assert forecast.capture(path, row, captured_at=AT) == "inserted"
    for book in offers:
        book["observed_at"] = CHECK
    for ev, when in zip(events, [EARLY, LATE]):
        ev.update(start=when, observed_at=CHECK)
    fresh = identity.resolve(o, events, players, now=CHECK)
    assert fresh["resolved"] and fresh["source_start"] == LATE
    return offers, events, players, dict(row, forecast_at=CHECK, identity=fresh)


def test_same_quote_with_corrected_start_is_a_distinct_receipt(tmp_path):
    path = tmp_path / "clock.db"
    books, e, p, fresh = fixture(path)
    with closing(forecast._connect(path)) as c:
        old = c.execute("SELECT id,payload FROM forecasts").fetchone()
        # Original defect. The schedule correction alone doesn't change the frozen input hash.
        assert forecast.capture(path, fresh, captured_at=CHECK) == "duplicate"
        lookup = cod_recheck.changes(path, books, e, p, CHECK)
        assert list(lookup) == [fresh["quote_hash"]]
        confirmation = lookup[fresh["quote_hash"]]
        assert confirmation[1:] == (old[0], EARLY)
        assert cod_recheck.bind(fresh, confirmation, EARLY) == fresh
        marked = cod_recheck.bind(fresh, confirmation, CHECK)
        assert {k for k in marked if k not in fresh} == {"detail"}
        assert all(marked[k] == v for k,v in fresh.items())
        assert marked["detail"]["previous_id"] == old[0]
        assert forecast.capture(path, marked, captured_at=CHECK) == "inserted"
        assert forecast.capture(path, marked, captured_at=CHECK) == "duplicate"
        newest, kept = member._receipts_for(c, "cod", fresh["platform"], fresh["offer_id"])
        assert kept == old
        assert json.loads(newest[1])["identity"]["source_start"] == LATE
        assert cod_recheck.changes(path, books, e, p, CHECK) == {}


@pytest.mark.parametrize("mutate", [
    lambda b,e,p: b.pop(),
    lambda b,e,p: p.pop(),
    lambda b,e,p: p[-1].update(name="different"),
    lambda b,e,p: e[1].update(observed_at=AT),
    lambda b,e,p: e[1].update(status="live"),
    lambda b,e,p: e[1].update(start=EARLY),
    lambda b,e,p: e[1]["context"].update(tournament_id=200),
    lambda b,e,p: e[1]["context"].update(title_id=133),
    lambda b,e,p: e.append(dict(e[1], id="cod:breakingpoint:567")),
    lambda b,e,p: b[8].update(line=8.5),
    lambda b,e,p: b[8].update(revision="two"),
    lambda b,e,p: b[8].update(observed_at=AT),
    lambda b,e,p: p[8].update(id="cod:breakingpoint:1234"),
    lambda b,e,p: p[8].update(roster_basis=["inferred"]),
])
def test_never_extend_a_clock_without_complete_fresh_evidence(tmp_path, mutate):
    path = tmp_path / "clock.db"
    books, e, p, _ = fixture(path)
    mutate(books, e, p)
    assert not cod_recheck.changes(path, books, e, p, CHECK)


def test_switch_and_no_reopening_after_lock(tmp_path, monkeypatch):
    path = tmp_path / "clock.db"
    books, e, p, _ = fixture(path)
    with monkeypatch.context() as m:
        m.setenv("SCOUT_COD_CLOCK_RECHECK_1213", "0")
        assert not cod_recheck.changes(path, books, e, p, CHECK)
    for when in [identity.instant(EARLY), identity.instant(EARLY) + timedelta(seconds=1)]:
        for book in books:
            book["observed_at"] = when.isoformat()
        for src in e+p:
            src["observed_at"] = when.isoformat()
        assert cod_recheck.verified(books,e,p,when.isoformat())
        assert not cod_recheck.changes(path, books, e, p, when.isoformat())


def test_worker_resolves_changed_clock_before_another_hour(tmp_path, monkeypatch):
    from sports.new_sports import discover, shadow, shadow_population
    path = tmp_path / forecast.DB_NAME
    books,e,p,fresh = fixture(path)
    o = books[8]
    key = f"cod|{o['platform']}|{o['offer_id']}|{o['line']}"
    with closing(shadow._ledger(tmp_path / shadow.LEDGER)) as ledger:
        ledger.execute("INSERT INTO capture_attempts VALUES(?,?,?)", (key, fresh["quote_hash"], AT))
        ledger.execute("INSERT INTO capture_outcomes VALUES(?,?,?,?)", (key, fresh["quote_hash"], "ok", AT))
        ledger.commit()
    monkeypatch.setattr(shadow, "read_offers", lambda *_: books)
    monkeypatch.setattr(discover, "load", lambda *_: (e, p))
    monkeypatch.setattr(shadow_population.RunPopulations, "warm", lambda *a: None)
    def compute(root, offer, proof, **kw):
        if o != offer:
            return dict(fresh, status="insufficient_history", identity=proof,
                        offer_id=offer["offer_id"], player_id=proof["player_id"],
                        quote_hash=forecast.quote_of(offer, identity.instant(CHECK))[1])
        assert proof == fresh["identity"]
        return dict(fresh)
    monkeypatch.setattr(forecast, "forecast_from_history", compute)
    # A combined pytest process can exceed the isolated job's 280 MB guard
    # before testing a single offer. Pin this fixture's clock AND two RSS
    # cases. Verify pressure does not write, then exercise a real retry.
    def recheck(mb):
        return shadow.run(tmp_path, now=CHECK, env={shadow.ENV_FLAG:"1"}, sports=["cod"],
                          max_settle=0, rss=lambda: mb)
    held = recheck(shadow.MAX_RSS_MB + 1)
    assert held["status"] == "memory"
    with closing(forecast._connect(path)) as c:
        assert len(member._receipts_for(c, "cod", fresh["platform"], fresh["offer_id"])) == 1
    reply = recheck(shadow.MAX_RSS_MB / 2)
    assert reply["status"] != "memory", reply
    with closing(forecast._connect(path)) as c:
        got = member._receipts_for(c, "cod", fresh["platform"], fresh["offer_id"])
        assert len(got) == 2, reply
        payload = json.loads(got[0][1])
        assert payload["identity"]["source_start"] == LATE
        assert payload["detail"]["previous_id"] == got[-1][0]
        assert payload["shadow"]["clock"] == "supplied"
        assert member.join_problem(o, payload, identity.instant(CHECK)) == "not_prospective_wall_clock"
