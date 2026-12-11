import copy
import json
from datetime import timedelta

import pytest

from sports.books import hardrock_relay as relay, store
from sports.tests.test_hardrock_1209 import F, NOW, game, hr
from scripts.collect_hardrock import compact


def capture(at=NOW):
    return relay.pack(dict(observed_at=at.isoformat(), league="nfl", state="oh", ladder=F["ladder"], event=compact(game())))


def test_compaction_keeps_every_price_and_alternate_identity():
    ev = hr.event_of(game(), "nfl", NOW)
    assert hr.parse_props(compact(game(), hr.ladder(F["ladder"]), NOW), ev, "nfl", hr.ladder(F["ladder"])) == hr.parse_props(game(), ev, "nfl", hr.ladder(F["ladder"]))


@pytest.mark.parametrize("delta", [-601, 31])
def test_old_or_future_prices_refused(delta):
    with pytest.raises(ValueError):
        relay.decode(capture(NOW + timedelta(seconds=delta)), now=NOW, max_age=600)


@pytest.mark.parametrize("body", [{}, {"capture": "!!!"}, {"capture": "x" * 60001}, {"capture": None}])
def test_malformed_bounded(body):
    with pytest.raises((ValueError, KeyError, TypeError)):
        relay.decode(body, now=NOW)


def test_restart_duplicate_old_upload_and_expiry(tmp_path, monkeypatch):
    monkeypatch.setattr(relay, "root", lambda: tmp_path / "spool")
    monkeypatch.setattr(relay, "now_utc", lambda: NOW)
    db = store.connect(path=tmp_path / "books.db", dsn="")
    try:
        entry = relay.decode(capture(), now=NOW)
        relay.flush(entry)
        batches = list(relay.read_batches(db, "nfl", NOW + timedelta(seconds=20)))
        assert len(batches) == 1 and batches[0].offers
        assert batches[0].observed_at == NOW.isoformat()
        relay.flush(relay.decode(capture(NOW - timedelta(seconds=30)), now=NOW))
        relay.flush(entry)
        again = list(relay.read_batches(db, "nfl", NOW + timedelta(seconds=30)))
        assert len(again) == 1 and again[0].observed_at == NOW.isoformat()
        assert list(relay.read_batches(db, "nfl", NOW + timedelta(seconds=601))) == []
        assert list(relay.read_batches(db, "nba", NOW)) == []
    finally:
        db.close()


def test_member_cannot_upload(monkeypatch):
    from sports.api_hardrock import collect
    from sports.web import Request
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "1")
    assert collect(Request(path="/api/sports/admin/hardrock/collect", role="member", method="POST"))[0] == 403


def test_off_switch_does_not_accept(monkeypatch):
    from sports.api_hardrock import collect
    from sports.web import Request
    monkeypatch.delenv("SPORTS_HARDROCK_RELAY", raising=False)
    assert collect(Request(path="/api/sports/admin/hardrock/collect", role="admin", method="POST"))[0] == 404


def test_scoped_secret_requires_enabled_and_full_matching_value(monkeypatch):
    from sports.api_hardrock import collector_authorized
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "1")
    monkeypatch.setenv("HARDROCK_COLLECTOR_TOKEN", "x" * 40)
    assert collector_authorized({"X-Hardrock-Token": "x" * 40})
    assert not collector_authorized({"X-Hardrock-Token": "y" * 40})
    assert not collector_authorized({})
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "0")
    assert not collector_authorized({"X-Hardrock-Token": "x" * 40})


def test_collector_secret_cannot_open_any_other_route(monkeypatch):
    import threading
    import hashlib
    import hmac
    from sports import service
    from sports.tests.test_service import _get
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "s" * 40)
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "1")
    monkeypatch.delenv("HARDROCK_COLLECTOR_TOKEN", raising=False)
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 40)
    secret = hmac.new(b"a" * 40, b"hardrock-collector-v1", hashlib.sha256).hexdigest()
    srv = service.Server(("127.0.0.1", 0), threads=2)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    headers = {"X-Hardrock-Token": secret}
    try:
        port = srv.server_address[1]
        assert _get(port, "/api/sports/admin/hardrock/collect", headers)[0] == 200
        assert _get(port, "/api/sports/admin/hardrock/collect")[0] == 401
        for route in ("/api/sports/admin/ops", "/api/sports/admin/coverage", "/api/sports/offers"):
            assert _get(port, route, headers)[0] in (401, 403)
    finally:
        srv.shutdown()
        srv.server_close()


def test_relay_import_precedes_slow_books_without_suppressing_them(monkeypatch):
    from types import SimpleNamespace
    from sports import worker
    from sports.books import worker as books
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "1")
    monkeypatch.setenv("SPORTS_INGEST", "1")
    monkeypatch.setattr(worker, "_BookResolvers", lambda *a: SimpleNamespace(builds=0))
    monkeypatch.setattr(worker, "_print", lambda x: None)
    calls = []
    def run(con, lg, **kwargs):
        calls.append((lg, kwargs["tiers"]))
        return {"due": True}
    monkeypatch.setattr(worker, "books_league", run)
    worker.cmd_books(SimpleNamespace(leagues=["nba", "nfl"]), None)
    assert calls[0] == ("nfl", (-1,))
    assert ("nba", (books.PAIR_TIER,)) in calls and ("nfl", (books.PAIR_TIER,)) in calls
    assert books._tier("hardrockbet") == -1 and books._tier("fanduel") == 0
    monkeypatch.delenv("SPORTS_HARDROCK_RELAY")
    assert books._tier("hardrockbet") == 1
