"""Offline counterexamples for the default-off operational guards."""

from dataclasses import replace

import pytest

from sports import config, market_view, net, snapshots, store, worker
from sports.model import market
from sports.tests import helpers as h
from sports.tests import test_audit1215_sportsmodel as sm
from sports.tests import test_audit1215_sportsops as ops

OLD = "2026-10-23T19:30:00Z"
BEFORE = "2026-10-23T19:59:00Z"
AFTER = "2026-10-23T20:00:12Z"


@pytest.fixture
def db():
    con = store.connect()
    try:
        yield con
    finally:
        con.close()


@pytest.mark.parametrize("flag", ["0", "1"])
def test_source_change_before_cutoff_first_learned_after_cutoff(db, monkeypatch, flag):
    monkeypatch.setenv("SPORTS_AUDIT1215_QUOTE_SEEN", flag)
    q = replace(sm._fd(OLD), source_updated_at=OLD, source_time_unknown=False)
    rid = store.put(db, q)["record_id"]
    new = replace(q, observed_at=AFTER, known_at=AFTER, source_updated_at=BEFORE)
    assert store.put(db, new)["status"] == "duplicate"
    m = store.row_meta(db, rid)
    assert (m["last_seen_at"], m["last_source_updated_at"]) == (AFTER, BEFORE)
    p, _ = market.quote_prob(q, h.event(), h.T0, m["last_seen_at"], 0, m["last_source_updated_at"])
    assert p is None
    assert market.quote_prob(q, h.event(), AFTER, AFTER, 0, BEFORE)[0] == pytest.approx(0.5)


@pytest.mark.parametrize("flag", ["0", "1"])
def test_a_b_a_is_three_revisions_and_only_b_is_current_at_cutoff(db, monkeypatch, flag):
    monkeypatch.setenv("SPORTS_AUDIT1215_QUOTE_SEEN", flag)
    for i, (at, line) in enumerate([(OLD, 24.5), (BEFORE, 25.5), (AFTER, 24.5)], 1):
        assert store.put(db, replace(sm._fd(at), line=line))["revision"] == i
    rows = snapshots._slate_offers(db, "nba", {"nba:espn:1"}, h.T0)
    assert len(rows) == 1 and rows[0][1].line == 25.5
    assert market.quote_prob(rows[0][1], h.event(), h.T0)[0] == pytest.approx(0.5)


def test_private_cutoff_cannot_accept_late_ingest_or_display_a_future_confirmation(monkeypatch):
    monkeypatch.setenv("SPORTS_AUDIT1215_QUOTE_SEEN", "1")
    monkeypatch.setattr(market_view, "source_status", lambda p: (True, None))
    m = {"last_seen_at": AFTER, "last_source_updated_at": BEFORE}
    books = market_view.book_list(h.offer(line=24.5), [("fd", sm._fd(OLD), m)], h.event(), h.T0, 0)
    assert [(b["in"], b["t"], b["su"]) for b in books] == [(False, OLD, None)]
    late = replace(sm._fd(BEFORE), known_at=AFTER)
    assert market.quote_prob(late, h.event(), h.T0)[0] is None
    assert not market_view.book_list(h.offer(line=24.5), [("fd", late, m)], h.event(), h.T0, 0)
    fresh = sm._fd(BEFORE)
    m = {"last_seen_at": BEFORE, "last_source_updated_at": AFTER}
    books = market_view.book_list(h.offer(line=24.5), [("fd", fresh, m)], h.event(), h.T0, 0)
    assert [(b["in"], b["t"], b["su"]) for b in books] == [(True, BEFORE, None)]
    m["known_at"] = AFTER
    assert not market_view.book_list(h.offer(line=24.5), [("fd", fresh, m)], h.event(), h.T0, 0)


def test_unmarked_page_limit_is_ambiguous_without_a_total(monkeypatch):
    monkeypatch.setenv("SPORTS_AUDIT1215_PP_COMPLETE", "1")
    data = [{"id": str(i)} for i in range(1000)]
    assert not worker._pp_read_complete({"data": data})
    assert worker._pp_read_complete({"data": data, "meta": {"total_count": 1000}})


@pytest.mark.parametrize("flag", ["0", "1"])
@pytest.mark.parametrize("scenario", ["trade", "expired", "future"])
def test_held_team_cannot_claim_traded_expired_or_future_player(db, monkeypatch, flag, scenario):
    monkeypatch.setenv("SPORTS_AUDIT1215_ROSTER", flag)
    monkeypatch.setattr(worker, "now_utc", lambda: h.T0)
    ops._resolver_env(monkeypatch, lambda lg, tid: ops.ROSTERS[tid])
    worker.build_resolver(db, config.league("nba"), h.T0, {})

    def held(lg, tid):
        if tid == "18":
            raise net.HttpError(429, "https://site.api.espn.com/x", "", held=True)
        if scenario == "trade":
            return {"athletes": ops.ROSTERS["2"]["athletes"] + ops.ROSTERS["18"]["athletes"]}
        return ops.ROSTERS["2"]

    at = {"trade": AFTER, "expired": "2026-10-24T20:00:00Z", "future": BEFORE}[scenario]
    monkeypatch.setattr(worker, "_espn_roster", held)
    monkeypatch.setattr(worker, "now_utc", lambda: at)
    res = worker.build_resolver(db, config.league("nba"), at, {})
    assert res.player("Karl-Anthony Towns", "NY", "nba:espn:1")[0] is None
    if scenario == "trade":
        assert res.player("Karl-Anthony Towns", "BOS", "nba:espn:1")[0] == ops.KAT


@pytest.mark.parametrize("flag", ["0", "1"])
@pytest.mark.parametrize(
    "body",
    [
        {"errors": [{"status": "429"}]},
        {"data": None},
        {"data": [], "links": {"prev": "first-page"}},
        {"data": [], "meta": {"pagination": {"total_pages": 2}}},
    ],
)
def test_partial_board_never_withdraws_unseen_lines(db, monkeypatch, flag, body):
    monkeypatch.setenv("SPORTS_AUDIT1215_PP_COMPLETE", flag)
    assert ops._pp_cycle(db, monkeypatch, body) == (("open", 0) if flag == "1" else ("removed", 1))


def test_repeated_page_does_not_fill_total_count(monkeypatch):
    monkeypatch.setenv("SPORTS_AUDIT1215_PP_COMPLETE", "1")
    assert not worker._pp_read_complete({"data": [{"id": "1"}] * 2, "meta": {"total_count": 2}})


@pytest.mark.parametrize("flag", ["0", "1"])
def test_provider_request_timeout_leaves_final_pending(tmp_path, monkeypatch, flag):
    stamped, errors, _ = ops._detail_run(tmp_path, monkeypatch, 408, flag)
    assert errors and stamped == (flag == "0")


@pytest.mark.parametrize("case", ["partial", "missing-player", "full"])
def test_real_pp_page_keeps_unseen_clock_and_only_full_read_withdraws(db, monkeypatch, case):
    from sports import lines
    from sports.tests.conftest import fixture

    monkeypatch.setenv("SPORTS_AUDIT1215_PP_COMPLETE", "1")
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(worker, "build_resolver", lambda *args: h.resolver())
    monkeypatch.setattr(worker, "now_utc", lambda: BEFORE)
    body = fixture("pp_nba.json")
    monkeypatch.setattr(lines, "_fetch_pp", lambda league: body)
    first = worker.ingest_league(db, "nba", sources=("pp",))["prizepicks"]
    assert first["inserted"] == 40
    rows = store.offers(db, league="nba")
    kept = body["data"][0]["id"]
    body["data"] = body["data"][:1]
    if case == "partial":
        body["meta"] = {"total_count": 41}
    elif case == "missing-player":
        body["included"] = [a for a in body["included"] if a["type"] != "new_player"]
    monkeypatch.setattr(worker, "now_utc", lambda: AFTER)
    result = worker.ingest_league(db, "nba", sources=("pp",))["prizepicks"]
    assert result["removed"] == (39 if case == "full" else 0)
    for rid, q in rows:
        expected = AFTER if q.offer_id == "pp:" + kept and case != "missing-player" else BEFORE
        assert store.row_meta(db, rid)["last_seen_at"] == expected


@pytest.mark.parametrize("failure", ["socket", "empty-document"])
def test_detail_pending_retry_succeeds_on_same_fixture(tmp_path, monkeypatch, failure):
    import json

    from sports import expansion_soccer_detail as detail
    from sports.tests import test_fotmob_pages_1204 as fp

    monkeypatch.setenv("SPORTS_AUDIT1215_FOTMOB_PENDING", "1")
    m = fp.espn_match()
    slate = {"eng.1": {"e": m}}
    base = fp.serve([])
    saved = []

    def fetch(url, params, timeout=10, page=None):
        if url.endswith("/match/5795544"):
            if failure == "socket":
                raise TimeoutError("offline test")
            return page("<html>temporarily unavailable</html>")
        return base(url, params, timeout=timeout, page=page)

    def persist(feed, competition):
        saved.extend(feed.records)

    errors = detail.collect_details(slate, fetch, persist, tmp_path, recent={})
    state = tmp_path / "detail-history-state.json"
    assert errors and not saved and m["event_id"] not in json.loads(state.read_text())
    assert not detail.collect_details(slate, base, persist, tmp_path, recent={})
    assert saved and m["event_id"] in json.loads(state.read_text())
