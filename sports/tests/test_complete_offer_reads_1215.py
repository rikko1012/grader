"""A partial Underdog reply must not withdraw a book's other live offers."""

from datetime import UTC, datetime, timedelta

import pytest

from sports import adapters, lines, service, store, worker
from sports.tests import helpers as h


def empty_slate():
    return {"over_under_lines": [], "appearances": [], "players": [], "games": [], "solo_games": []}


@pytest.mark.parametrize(
    "changes,remove",
    [
        ({}, 1),
        ({"players": None}, 0),
        ({"over_under_lines": None}, 0),
        ({"over_under_lines": {}}, 0),
        ({"has_more": True}, 0),
        ({"partial": True}, 0),
        ({"meta": {"total_pages": 2}}, 0),
        ({"links": {"next": "/page2"}}, 0),
        ({"players": [{"id": "x"}, {"id": "x"}]}, 0),
        ({"over_under_lines": [{"id": "m", "over_under": {"category": "player_prop"}}]}, 0),
    ],
)
def test_real_underdog_parser_withdraws_only_from_complete_snapshot(monkeypatch, changes, remove):
    monkeypatch.setenv("SPORTS_UD_COMPLETE_1215", "1")
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(worker, "build_resolver", lambda *args: None)
    body = {**empty_slate(), **changes}
    monkeypatch.setattr(lines, "_fetch_ud", lambda lg: body)
    observed = (datetime.now(UTC) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    offer = h.offer(
        oid="ud:priced", platform="underdog", listed_start_utc="2099-01-01T00:00:00Z", observed_at=observed
    )
    with store.opened() as db:
        store.put_many(db, [offer])
        result = worker.ingest_league(db, "nba", sources=("ud",))["underdog"]
        assert result["removed"] == remove
        head = store.offers(db, league="nba")[0][1]
        assert head.availability == ("removed" if remove else "open")
        if not remove:
            assert head.observed_at == observed


def test_not_a_board_is_not_an_empty_board():
    assert not worker._ud_shape({})
    assert not worker._ud_shape({"over_under_lines": []})
    assert worker._ud_shape(empty_slate())
    assert worker._ud_read_complete(empty_slate(), adapters.Batch())
    assert not worker._ud_read_complete(dict(empty_slate(), total_count=9), adapters.Batch())


def test_automatic_sports_controls_honor_explicit_rollback():
    env = {"RENDER": "true", "SPORTS_AUDIT1215_ROSTER": "0"}
    service.apply_default_flags(env)
    assert service.offer_controls(env) == {
        "team_rosters": False,
        "prizepicks_complete": True,
        "underdog_complete": True,
        "soccer_retries": True,
        "price_cutoff": True,
    }
    local = {}
    service.apply_default_flags(local)
    assert not any(service.offer_controls(local).values())
    assert env["SPORTS_AUDIT1215_ROSTER"] == "0"
