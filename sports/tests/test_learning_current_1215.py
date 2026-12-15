"""Only authoritative settlement revisions count, even after replay and an interrupted upgrade."""

from contextlib import closing

import pytest

from sports import settlement, store
from sports.model import learning, shadow
from sports.tests import helpers as h

NOW = "2026-10-24T12:00:00Z"
OUTSIDE = "2026-12-15T00:00:00Z"


def _fixture(con, n=1):
    event = "nba:espn:" + str(n)
    offer = h.offer(oid=f"pp:{n}", event_id=event)
    rid = store.put(con, offer)["record_id"]
    fc = h.forecast(
        event_id=event,
        line=offer.line,
        offer_snapshot_ids=(rid,),
        p_push=0.0,
        p_over=0.55,
        p_under=0.45,
        p_over_given_no_push=0.55,
        p_under_given_no_push=0.45,
        input_snapshot_ids=(rid,),
        model_version="sm-1",
    )
    store.put(con, fc)
    with closing(shadow.db()) as db:
        db.execute(
            "INSERT INTO shadow_forecasts(shadow_id,model_version,league,stat,event_id,player_id,"
            "offer_record_id,platform,line,chosen_side,p_side,p_push) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                f"shadow-{n}",
                "sm-2",
                "nba",
                offer.stat,
                event,
                offer.player_id,
                rid,
                offer.platform,
                offer.line,
                "under",
                0.6,
                0.0,
            ),
        )
        db.commit()
    return offer


def _result(con, offer, value, hour):
    when = f"2026-10-24T{hour:02d}:00:00Z"
    event = h.event(offer.event_id, status="final", known_at=when, observed_at=when)
    fact = h.stat(eid=offer.event_id, value=value, observed_at=when)
    rows = settlement.settle_offer(offer, {"pts": fact}, event, when)
    settlement.record(con, rows)
    return {s.side: s.settlement_id for s in rows}


def _score(con, now=NOW):
    result = learning.on_settled(con, now=now)
    assert not result.get("partial")
    assert not result["shadow"].get("partial") and "error" not in result["shadow"], result
    return result


def _pairs(offer):
    with closing(learning.db()) as main, closing(shadow.db()) as experiment:
        return [
            db.execute(
                f"SELECT rowid,settlement_id,status,value,settled_at,superseded FROM {table} "
                "WHERE event_id=? ORDER BY rowid",
                (offer.event_id,),
            ).fetchall()
            for db, table in ((main, "scorecard"), (experiment, "shadow_scorecard"))
        ]


def _check(offer, ids, value, total):
    for rows, side in zip(_pairs(offer), ("over", "under")):
        assert len(rows) == total
        active = [r[1:4] for r in rows if r[-1] == 0]
        win = (value > offer.line) == (side == "over")
        assert active == [(ids[side], "win" if win else "loss", value)]
    with closing(learning.db()) as main:
        rows = main.execute(
            "SELECT p.actual, p.error FROM projection_reviews p JOIN scorecard s USING(forecast_id,settlement_id)"
            " WHERE s.event_id=? AND s.superseded=0",
            (offer.event_id,),
        ).fetchall()
        assert rows == [(value, 21.0 - value)]


def test_late_then_legitimate_correction_and_return_to_prior(monkeypatch):
    with store.opened() as con:
        offer = _fixture(con)
        first = _result(con, offer, 24, 4)
        _score(con)
        original = _pairs(offer)
        _check(offer, first, 24, 1)

        # Arrived later in the store, observed earlier at the provider.
        _result(con, offer, 17, 3)
        assert con.execute("SELECT COUNT(*) FROM records WHERE kind='settlement' AND late=1").fetchone()[0] == 2
        result = _score(con)
        assert result["scorecard_rows_added"] == result["shadow"]["shadow_scored"] == 0
        assert _pairs(offer) == original

        # Both the delayed record and this genuine correction carry payload
        # revision 2. The real correction has store revision 3.
        corrected = _result(con, offer, 19, 5)
        result = _score(con)
        assert result["scorecard_rows_added"] == result["shadow"]["shadow_scored"] == 1
        _check(offer, corrected, 19, 2)
        before = _pairs(offer)
        with closing(learning.db()) as main:
            reviewed = main.execute("SELECT * FROM projection_reviews ORDER BY rowid").fetchall()
            alerts = main.execute("SELECT * FROM diagnostics ORDER BY rowid").fetchall()

        # The original settlement ID returns. Its original score is enough
        # even if the offer cannot be read from the archive again.
        assert _result(con, offer, 24, 6) == first
        with monkeypatch.context() as mp:
            mp.setattr(store, "get", lambda *a: pytest.fail("read the archived offer"))
            result = _score(con)
        assert result["scorecard_rows_added"] == result["shadow"]["shadow_scored"] == 0
        _check(offer, first, 24, 2)
        for old, new in zip(before, _pairs(offer)):
            assert [r[:-1] for r in old] == [r[:-1] for r in new]
        with closing(learning.db()) as main:
            assert main.execute("SELECT * FROM projection_reviews ORDER BY rowid").fetchall() == reviewed
            assert main.execute("SELECT * FROM diagnostics ORDER BY rowid").fetchall() == alerts
        assert _score(con)["events_unchanged"] == 1
        assert _result(con, offer, 19, 7) == corrected
        _score(con)
        _check(offer, corrected, 19, 2)


def test_delayed_first_score_never_becomes_current_in_either_review():
    with store.opened() as con:
        offer = _fixture(con)
        ids = _result(con, offer, 23, 5)
        _result(con, offer, 12, 4)
        result = _score(con)
        assert result["scorecard_rows_added"] == result["shadow"]["shadow_scored"] == 1
        _check(offer, ids, 23, 1)


def _legacy_marks(con, event):
    """Simulate the old early exit. The current ID was already scored,
    the intervening ID is still active and the event has its newest mark.
    """
    sig = learning.event_sig(con, event)
    with closing(learning.db()) as main, closing(shadow.db()) as exp:
        for db, name in ((main, "learn_events"), (exp, "shadow_events")):
            db.execute("DELETE FROM settlement_checks_v1")
            old = db.execute(f"SELECT sig FROM {name} WHERE event_id=?", (event,)).fetchone()[0]
            current = sig if name == "learn_events" else sig + "|" + old.rsplit("|", 1)[-1]
            db.execute(f"UPDATE {name} SET sig=? WHERE event_id=?", (current, event))
            db.commit()


@pytest.mark.parametrize("late", [True, False])
def test_upgrade_rechecks_only_affected_marks_and_preserves_history(monkeypatch, late):
    with store.opened() as con:
        offer = _fixture(con)
        other = _fixture(con, 2)
        first = _result(con, offer, 25, 4)
        ordinary = _result(con, other, 19, 4)
        _score(con)
        if late:
            # Score the delayed payload once to reproduce the old reader.
            wrong = _result(con, offer, 18, 3)
            with monkeypatch.context() as mp:
                raw = learning._settlements_for_event

                def old_reader(db, ev):
                    if ev != offer.event_id:
                        return raw(db, ev)
                    entries = db.execute(
                        "SELECT payload FROM records WHERE kind='settlement' AND event_id=? AND late=1", (ev,)
                    )
                    return {(offer.platform, offer.offer_id): [store._rec(r) for r in entries]}

                mp.setattr(learning, "_settlements_for_event", old_reader)
                _score(con)
        else:
            wrong = _result(con, offer, 18, 5)
            _score(con)
            assert _result(con, offer, 25, 6) == first
        _check(offer, wrong, 18, 2)
        initial = _pairs(offer)
        _legacy_marks(con, offer.event_id)
        clean_sig = learning.event_sig(con, other.event_id)
        with closing(learning.db()) as db:
            db.execute("UPDATE learn_events SET scored_at='original' WHERE event_id=?", (other.event_id,))
            db.commit()

        monkeypatch.setattr(learning, "_CHECK_PAGE", 2)
        queries = []
        con.set_trace_callback(queries.append)
        result = _score(con, OUTSIDE)
        assert result["events_read"] == result["events_scored"] == 1
        assert result["scorecard_rows_added"] == result["shadow"]["shadow_scored"] == 0
        assert any("INDEXED BY records_current" in sql for sql in queries)
        assert not any("payload FROM records" in sql and other.event_id in sql for sql in queries)
        _check(offer, first, 25, 2)
        _check(other, ordinary, 19, 1)
        for before, after in zip(initial, _pairs(offer)):
            assert [r[:-1] for r in before] == [r[:-1] for r in after]
        with closing(learning.db()) as db:
            assert db.execute(
                "SELECT sig,scored_at FROM learn_events WHERE event_id=?", (other.event_id,)
            ).fetchone() == (clean_sig, "original")
        queries.clear()
        assert _score(con, OUTSIDE)["events_read"] == 0
        assert not any("INDEXED BY records_current" in sql for sql in queries)
        _check(offer, first, 25, 2)


def test_bounded_upgrade_resumes_from_index_cursor(monkeypatch):
    with store.opened() as con, closing(learning.db()) as db:
        first, last = _fixture(con), _fixture(con, 2)
        for offer in (first, last):
            _result(con, offer, 20, 4)
            _result(con, offer, 18, 3)
        event_ids = {first.event_id, last.event_id}
        plan = " ".join(
            r[3] for r in con.execute("EXPLAIN QUERY PLAN " + learning._CHECK_SQL, ("", "", 0, 0, 0, 2))
        )
        assert "COVERING INDEX records_current" in plan and "TEMP B-TREE" not in plan, plan
        monkeypatch.setattr(learning, "_CHECK_PAGE", 2)
        with monkeypatch.context() as mp:
            ticks = iter([False, True])
            mp.setattr(learning, "_past", lambda _: next(ticks))
            assert learning._pending_checks(con, db, event_ids, None, 1) is None
        # The cursor and the first pending event survived a worker restart.
        with closing(learning.db()) as reopened:
            saved = dict(reopened.execute("SELECT event_id,cursor FROM settlement_checks_v1"))
            assert first.event_id in saved and last.event_id not in saved and saved[""] != "done"
            assert learning._pending_checks(con, reopened, event_ids, None, None) == event_ids
            assert dict(reopened.execute("SELECT event_id,cursor FROM settlement_checks_v1"))[""] == "done"


def test_paused_legacy_sweep_cannot_skip_a_previously_visited_event():
    import time

    with store.opened() as con:
        offer, other = _fixture(con), _fixture(con, 2)
        first = _result(con, offer, 24, 4)
        _result(con, other, 15, 4)
        _score(con)
        _result(con, offer, 19, 5)
        _score(con)
        assert _result(con, offer, 24, 6) == first
        _legacy_marks(con, offer.event_id)
        with closing(learning.db()) as main, closing(shadow.db()) as exp:
            for db, name in ((main, "learn_meta"), (exp, "shadow_meta")):
                db.executemany(
                    f"INSERT INTO {name} VALUES (?,?)",
                    [("sweep_start", offer.event_id), ("resume_event", other.event_id)],
                )
                db.commit()
        done = learning.on_settled(con, now=NOW, deadline=time.time() + 60)
        assert not done.get("partial") and done["shadow"] == {"shadow_scored": 0}
        _check(offer, first, 24, 2)


def test_old_resume_signature_cannot_hide_the_first_forecast_of_a_repair():
    with store.opened() as con:
        offer = _fixture(con)
        first = _result(con, offer, 24, 4)
        _score(con)
        _result(con, offer, 19, 5)
        _score(con)
        assert _result(con, offer, 24, 6) == first
        _legacy_marks(con, offer.event_id)
        with closing(learning.db()) as main, closing(shadow.db()) as exp:
            for db, name, key in ((main, "learn", "resume_rid"), (exp, "shadow", "resume_rowid")):
                sig = db.execute(f"SELECT sig FROM {name}_events WHERE event_id=?", (offer.event_id,)).fetchone()[
                    0
                ]
                db.executemany(
                    f"INSERT INTO {name}_meta VALUES (?,?)",
                    [
                        ("sweep_start", offer.event_id),
                        ("resume_event", offer.event_id),
                        ("resume_sig", sig),
                        (key, "999999"),
                    ],
                )
                db.commit()
        _score(con)
        _check(offer, first, 24, 2)
