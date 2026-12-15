"""Delayed reads are history. The latest real correction remains authoritative."""

from dataclasses import replace

from sports import line_vs_usual, settlement, snapshots, store
from sports.tests.test_auto_build_results_1215 import _build, _seed


def _correct(con, original, at, number):
    rows = [
        replace(
            s,
            settlement_id=f"{s.settlement_id}-{number}",
            source_value=number,
            outcome="over",
            status="win" if s.side == "over" else "loss",
            settled_at=at,
            observed_at=at,
            known_at=at,
        )
        for s in original
    ]
    settlement.record(con, rows)


def test_newer_row_can_be_an_older_report():
    with store.opened() as con:
        _, offer, _, original = _seed(con)
        _correct(con, original, "2026-12-06T04:50:00Z", 70)
        assert con.execute("SELECT count(*) FROM records WHERE late=1 and kind='settlement'").fetchone()[
            0
        ] == len(original)
        assert len(store.settlements(con)) == 2 * len(original)
        for data in (
            snapshots._event_settlements(con, [offer.event_id]),
            snapshots._current_settlements(con, "nfl"),
        ):
            assert [s.source_value for s in data] == [52] * len(original)
        current = line_vs_usual._event_settlement_rows(con, offer.event_id)
        assert current[(offer.platform, offer.offer_id)]["under"]["source_value"] == 52
        assert _build(con)["cells"][0]["wins"] == 1


def test_real_correction_after_delay_is_accepted_once():
    with store.opened() as con:
        _, offer, _, original = _seed(con)
        _correct(con, original, "2026-12-06T04:50:00Z", 70)
        _correct(con, original, "2026-12-06T05:30:00Z", 63)
        assert len(store.settlements(con)) == 3 * len(original)
        assert {s.source_value for s in snapshots._event_settlements(con, [offer.event_id])} == {63}
        (cell,) = _build(con)["cells"]
        assert cell["n"] == cell["losses"] == 1 and cell["wins"] == 0
        assert cell["through"] == "2026-12-06T05:30:00Z"
