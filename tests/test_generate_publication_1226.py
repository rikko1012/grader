"""The option cache must reject removed lines without re-reading warm boards."""
from datetime import datetime, timedelta, timezone
import time

import pytest

import gen_sports
import self_audit
import server
import workspace_api as api
import workspace_listings as listing
import workspace_sports as sports
from tests.test_gen_board_letters_1224 import env, make, nba, picks  # noqa: F401


def generated(nba, **q):
    status, result = make(nba, **q)
    assert status == 200, result.get("error")
    return result


@pytest.fixture
def app(nba, monkeypatch):  # noqa: F811
    monkeypatch.setattr(listing, "LIVE", {})
    monkeypatch.setattr(gen_sports, "laid_over", lambda *a: None)
    monkeypatch.setenv("SCOUT_BUILD_MODES", "1")
    return nba


def remove(legs, repriced=False):
    ids = {(l["book"], l["row_id"]) for l in legs}
    listing.LIVE["nba"] = {"at": time.time(), "full_at": time.time(), "cards": {},
                           "omit": set() if repriced else ids,
                           "payouts": dict.fromkeys(ids, (.90, 1.0)) if repriced else {}}


@pytest.mark.parametrize("mode", ["top", "around", "soon"])
@pytest.mark.parametrize("repriced", [False, True])
def test_a_new_app_publication_wins_over_a_ready_batch(app, mode, repriced):
    q = {"mode": mode}
    if mode == "around":
        anchor = picks(generated(app))[0]
        q["around"] = "nba|underdog|" + anchor["row_id"]
    elif mode == "soon":
        q["window"] = 6
    before = picks(generated(app, **q))
    assert before
    remove(before, repriced)
    after = picks(generated(app, **q))
    assert not ({x["row_id"] for x in before} & {x["row_id"] for x in after})


def test_a_held_line_never_survives_a_cached_top_batch(app, monkeypatch):
    epoch, holds = [0], {}
    monkeypatch.setattr(self_audit, "gen", lambda: epoch[0])
    monkeypatch.setattr(self_audit, "holds_of", lambda sport: holds if sport == "nba" else {})
    before = picks(generated(app))
    assert before
    epoch[0] += 1
    holds.update({(x["book"], x["row_id"]): True for x in before})
    assert not any((x["book"], x["row_id"]) in holds for x in picks(generated(app)))


def test_warm_batch_does_no_board_or_generation_reads_until_a_new_publication(app, monkeypatch):
    one = generated(app)
    assert picks(one)
    real, calls = api._sport_snap, []

    def read(srv, sport):
        calls.append(sport)
        return real(srv, sport)

    monkeypatch.setattr(api, "_sport_snap", read)
    assert generated(app) == one and not calls
    snap = sports._SNAP["nba"]
    snap.update(index={}, body=b'{"records":[]}', gen=(snap.get("gen") or 0) + 1)
    assert not picks(generated(app))
    assert calls == ["nba"]
    assert not picks(generated(app)) and calls == ["nba"]


def test_crossing_the_lead_boundary_expires_an_unchanged_cached_batch(app, monkeypatch):
    class Clock(datetime):
        at = datetime.now(timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.at

    monkeypatch.setattr(api, "datetime", Clock)
    before = picks(generated(app))
    assert before
    earliest = min(api.sq._ts(x["start"]) for x in before)
    Clock.at = earliest - timedelta(seconds=api.sq.LEAD_S - 1)
    assert all(api.sq._ts(x["start"]) > earliest for x in picks(generated(app)))


def test_snapshot_age_limit_closes_a_batch_inside_the_cache_window(app, monkeypatch):
    real = api._sport_snap

    def get(srv, sport):
        snap = real(srv, sport)
        snap["at"] = time.time() - api.POOL_MAX_AGE_S - 2
        return snap

    assert picks(generated(app))
    monkeypatch.setattr(api, "_sport_snap", get)
    get(server, "nba")
    assert not picks(generated(app))


def test_a_listing_pulled_during_the_search_cannot_escape_on_first_delivery(app, monkeypatch):
    logged = []
    monkeypatch.setattr(api, "_log_generated", lambda *a: logged.append(True))
    original = api.sq.build

    def mid_search(*args, **kw):
        made = original(*args, **kw)
        remove(picks(made))
        return made

    monkeypatch.setattr(api.sq, "build", mid_search)
    status, reply = make(app)
    assert status == 503 and "slips" not in reply and not logged


def test_receipt_does_not_retain_a_snapshot_or_change_the_member_wire(monkeypatch):
    import json
    import weakref

    class Marker:
        pass
    marker = Marker()
    ref = weakref.ref(marker)
    doc = {"slips": [], "label": "Real API bytes", "values": list(range(50))}
    body = api._gen_batch(doc, ("nba",), {"nba": {"body": marker, "index": marker}})
    del marker
    assert ref() is None
    assert isinstance(body, bytes)
    assert body == json.dumps(doc, separators=(",", ":")).encode()
    assert server._result_size((0, 200, body, 0)) == len(body)
    stamp, end = body.receipt
    assert type(stamp) is bytes and len(stamp) == 32 and type(end) is float
    assert set(vars(body)) == {"receipt"}


def test_fingerprint_covers_all_sports_and_only_the_requested_boards(monkeypatch):
    from types import SimpleNamespace

    markets = tuple(api.SLIP_SPORTS) + tuple(api.NEW_SPORTS)
    snapshots = {s: {"body": b"initial", "index": {}, "gen": 1, "at": time.time()} for s in markets}
    monkeypatch.setattr(api, "_SNAP", snapshots["cs2"])
    monkeypatch.setattr(api, "_adapter", lambda s: SimpleNamespace(
        _SNAP=snapshots[s] if s in ("lol", "dota") else snapshots))
    monkeypatch.setattr(api, "_sport_snap", lambda *a: pytest.fail("cache check requested a board"))
    first = api._gen_publication(markets)
    assert len(set(markets)) == 14
    for sport, view in snapshots.items():
        others = tuple(s for s in markets if s != sport)
        before = api._gen_publication(others)
        view["gen"] += 1
        assert first != api._gen_publication(markets)
        assert before == api._gen_publication(others)
        view["gen"] -= 1


def test_replaced_index_with_unchanged_bytes_and_clock_refuses_the_old_batch(app):
    assert picks(generated(app))
    sports._SNAP["nba"]["index"] = {}
    assert not picks(generated(app))


def test_newly_stale_feed_cannot_reuse_an_identical_pool(app, monkeypatch):
    assert picks(generated(app))
    snap = sports._SNAP["nba"]
    snap["feeds"] = dict(snap["feeds"], underdog={"state": "stale"})
    monkeypatch.setattr(api, "_sport_snap", lambda srv, sport: snap)
    status, result = make(app)
    assert status == 200 and not result.get("slips")
    snap["feeds"]["underdog"]["state"] = "ok"
    assert picks(generated(app))


def test_a_source_can_expire_while_the_search_is_running(monkeypatch):
    monkeypatch.setenv("AUTOBUILD_POOL_AGE", "1")
    monkeypatch.setattr(listing, "LIVE", {})
    leg = {"sport": "nba", "book": "underdog", "row_id": "r",
           "start": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
    doc = {"slips": [{"legs": [leg]}]}
    snap = {"nba": {"at": time.time() - api.POOL_MAX_AGE_S - 1}}
    assert api._gen_batch(doc, ("nba",), snap) is None
