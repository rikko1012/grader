"""arch-1 sports/api_archive.py: one NBA / NFL prop's stored line history (apps + sportsbooks, prices) and saved forecasts, from
the canonical store's offer / forecast revisions. Read-only, bounded, alternate lines left out, late revisions never shown."""
import types
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from sports import api_archive as AR, store, web
from sports.contracts.schema import SideQuote
from sports.tests import helpers as h

T = datetime(2026, 10, 23, 12, tzinfo=timezone.utc)


def _t(m):
    return (T + timedelta(minutes=m)).isoformat().replace("+00:00", "Z")


def _book(oid, line, m, over, under, variant="main", availability="open"):
    return h.offer(platform="fanduel", oid=oid, line=line, variant=variant, availability=availability, observed_at=_t(m),
                   sides=(SideQuote("over", True, "decimal", price=over), SideQuote("under", True, "decimal", price=under)))


@pytest.fixture
def con():
    c = store.connect()
    yield c
    c.close()


def _seed(c):
    rid = {}
    for m, line in ((0, 20.5), (30, 21.5), (90, 22.5)):                      # PrizePicks: one id, two moves
        rid[line] = store.put(c, h.offer(oid="pp:1", line=line, observed_at=_t(m)))["record_id"]
    store.put(c, _book("fd:20.5", 20.5, 5, 1.91, 1.91))                     # FanDuel: open, price move, line move (new id)
    store.put(c, _book("fd:20.5", 20.5, 20, 1.80, 2.02))
    store.put(c, _book("fd:20.5", 20.5, 25, 1.80, 2.02, availability="removed"))
    store.put(c, _book("fd:21.5", 21.5, 25, 1.95, 1.87))
    store.put(c, _book("fd:alt25", 25.5, 6, 3.1, 1.3, variant="alternate"))  # an alternate line is not FanDuel's own line
    store.put(c, h.offer(oid="pp:other", line=9.5, stat="rebounds", observed_at=_t(1)))   # another stat
    for m, line, po in ((2, 20.5, 0.56), (32, 21.5, 0.51), (33, 21.5, 0.51), (92, 22.5, 0.47)):
        store.put(c, h.forecast(forecast_at=_t(m), line=line, offer_snapshot_ids=(rid[line],), p_over=po, p_under=round(1 - po, 4), p_push=0.0,
                                p_over_given_no_push=po, p_under_given_no_push=round(1 - po, 4),
                                chosen_side="over" if po > 0.5 else "under", model_version="m-1"))
    c.commit()


def test_series_per_platform_with_prices_and_forecasts(con):
    _seed(con)
    doc = AR.read(con, "nba", "nba:espn:1", "nba:player:espn:3134907", "points", "full_game")
    by = {(s["platform"], s["variant"]): s for s in doc["series"]}
    assert set(by) == {("prizepicks", "standard"), ("fanduel", "standard")}
    pp = by[("prizepicks", "standard")]
    assert [(p["line"], p["kind"]) for p in pp["points"]] == [(20.5, "open"), (21.5, "move"), (22.5, "move")]
    assert pp["opened"] == {"at": _t(0), "line": 20.5} and pp["moves"] == 2 and pp["kind"] == "app"
    fd = by[("fanduel", "standard")]
    assert [(p["line"], p["kind"]) for p in fd["points"]] == [(20.5, "open"), (20.5, "price"), (21.5, "move")]
    assert fd["points"][1]["over"] == {"price": 1.8, "format": "decimal"} and fd["kind"] == "book"
    assert all(p["line"] != 25.5 for p in fd["points"])
    fc = doc["forecasts"]
    assert [(f["line"], f["side"], f["p_over"]) for f in fc] == [(20.5, "over", 0.56), (21.5, "over", 0.51), (22.5, "under", 0.47)]
    assert doc["complete"] is True


def test_pulled_then_listed_again():
    o = lambda line, m, av="open": (_t(m), "x", types.SimpleNamespace(line=line, availability=av, sides=()))  # noqa: E731
    pts = AR.series_of([o(20.5, 0), o(20.5, 5, "removed"), o(20.5, 9), o(21.5, 12)])
    assert [(p["line"], p["kind"]) for p in pts] == [(20.5, "open"), (None, "pulled"), (20.5, "open"), (21.5, "move")]


def test_downsample_bound():
    pts = [{"at": _t(i), "line": 20.5 + (i // 50)} for i in range(1000)]
    out = AR.downsample(pts)
    assert len(out) <= AR.MAX_POINTS and out[0] is pts[0] and out[-1] is pts[-1]
    assert {p["line"] for p in out} == {p["line"] for p in pts}


def test_view_flag_and_bad_request(con, monkeypatch):
    _seed(con)

    @contextmanager
    def ro():
        c = store.connect(read_only=True)
        try:
            yield c
        finally:
            c.close()
    monkeypatch.setattr(web, "store_ro", lambda budget_s=None: ro())
    req = types.SimpleNamespace(query={"league": "nba", "event": "nba:espn:1", "player": "nba:player:espn:3134907", "stat": "points"})
    st, doc = AR.view(req)
    assert st == 200 and doc["series"] and doc["forecasts"] and doc["scope"] == "full_game"
    assert AR.view(types.SimpleNamespace(query={"league": "mlb", "event": "e", "player": "p", "stat": "s"}))[0] == 400
    assert AR.view(types.SimpleNamespace(query={"league": "nba", "event": "e; drop", "player": "p", "stat": "s"}))[0] == 400
    monkeypatch.setenv("SCOUT_ARCHIVE_1220", "0")
    assert AR.view(req)[0] == 404
    # review #12: the flag first - off is not found whatever the input (never a 400 that says the route exists)
    assert AR.view(types.SimpleNamespace(query={"league": "mlb", "event": "e; drop"}))[0] == 404
    monkeypatch.delenv("SCOUT_ARCHIVE_1220")
    monkeypatch.setenv("SCOUT_WB_MOVEMENT", "0")
    assert AR.view(req)[0] == 404


def test_route_registered_member_only():
    assert web.ROUTES["/api/sports/archive"] == ("sports.api_archive:view", web.MEMBER, ("GET",))


def test_over_the_cap_keeps_the_newest_and_says_so(con, monkeypatch):
    _seed(con)
    monkeypatch.setattr(AR, "OFFER_ROWS", 3)
    doc = AR.read(con, "nba", "nba:espn:1", "nba:player:espn:3134907", "points", "full_game")
    assert doc["complete"] is False
    pp = next(s for s in doc["series"] if s["platform"] == "prizepicks")
    assert pp["points"][-1]["line"] == 22.5 and pp["opened"] is None      # the newest move is kept; no open time claimed
