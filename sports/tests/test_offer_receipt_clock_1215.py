"""Exercise the real PP and UD adapters and persisted observation clocks offline."""

import json
from dataclasses import replace

import pytest

from gradecore import market_rivals as mr
from sports import store, worker
from sports.contracts import SideQuote
from sports.tests import helpers as h
from sports.tests.conftest import fixture

RUN = "2026-12-15T20:00:00Z"
PP = "2026-12-15T20:00:25Z"
UD = "2026-12-15T20:00:35Z"
TIP = "2026-12-15T23:00:00Z"
POSTED_PP = "2026-12-15T20:00:22.311000Z"
POSTED_UD = "2026-12-15T20:00:33.511000Z"


def simulate(monkeypatch, fail_pp=False):
    now = [RUN]
    monkeypatch.setattr(worker, "now_utc", lambda: now[0])
    monkeypatch.setattr(worker, "_check_budget", lambda: None)

    def resolver(con, lg, at, out):
        assert at == RUN
        now[0] = "2026-12-15T20:00:19Z"
        return h.resolver([h.event(start=TIP)])

    def fetch(bucket, name, ttl, loader, refresh=False):
        assert refresh
        if bucket == "lines:prizepicks":
            now[0] = PP
            if fail_pp:
                raise ValueError("read failed")
            body = fixture("pp_nba.json")
            for item in body["data"]:
                item["attributes"]["updated_at"] = POSTED_PP
        else:
            assert bucket == "lines:underdog"
            now[0] = UD
            body = fixture("ud_nba.json")
            for line in body["over_under_lines"]:
                for option in line["options"]:
                    option["updated_at"] = POSTED_UD
        return json.loads(json.dumps(body).replace("2026-10-23", "2026-12-15"))

    monkeypatch.setattr(worker, "build_resolver", resolver)
    monkeypatch.setattr(worker.cache, "fetch", fetch)


def test_independent_feed_receipts_reach_exact_prices(monkeypatch):
    simulate(monkeypatch)
    with store.opened() as con:
        result = worker.ingest_league(con, "nba", ("pp", "ud"))
        rows = store.offers(con, league="nba")
    assert result["observed_at"] == RUN
    for platform, received, posted in (("prizepicks", PP, POSTED_PP), ("underdog", UD, POSTED_UD)):
        target = next(
            q
            for _, q in rows
            if q.platform == platform
            and q.stat == "points"
            and q.event_id
            and q.player_id
            and mr._ordinary(q)
        )
        assert target.observed_at == target.known_at == received
        assert target.source_updated_at == posted
        sides = tuple(SideQuote(s, True, "decimal", 1.91) for s in ("over", "under"))
        quotes = [
            (
                book,
                replace(target, platform=book, variant="main", rule_version=book + "-1", sides=sides),
                received,
                None,
            )
            for book in ("fanduel", "betrivers")
        ]
        ref, _, _ = mr.quote_bundle(target, quotes, UD, TIP)
        assert len(ref.prices) == 2
        with pytest.raises(ValueError, match="provider_after_observation"):
            mr._terms(replace(target, source_updated_at="2026-12-15T20:00:36Z"), UD)
        with pytest.raises(ValueError, match="invalid target observation"):
            mr.quote_bundle(target, quotes, RUN, TIP)


@pytest.mark.parametrize("fail", [False, True])
def test_removals_only_after_receipt_and_before_start(monkeypatch, fail):
    simulate(monkeypatch, fail)
    with store.opened() as con:
        store.put_many(
            con,
            [
                h.offer(oid=oid, observed_at=RUN, listed_start_utc=start)
                for oid, start in (("pp:started", POSTED_PP), ("pp:future", TIP))
            ],
        )
        result = worker.ingest_league(con, "nba", ("pp", "ud"))
        assert result["underdog"]["inserted"] > 0
        assert len(store.revisions(con, "offer", "prizepicks", "pp:started")) == 1
        rows = store.revisions(con, "offer", "prizepicks", "pp:future")
        if fail:
            assert result["prizepicks"]["ok"] is False and len(rows) == 1
        else:
            assert rows[-1][1].availability == "removed" and rows[-1][1].known_at == PP
