"""The line stayed at 1.5, but Underdog's displayed prices moved from 1.10/0.86 to 1.13/0.82."""
import json
from datetime import datetime, timezone

import pytest

import every_track
import workspace_listings as wl
import workspace_sports as ws
from tests.test_current_sports_card_1228 import publish


def update(p, pair=(1.13, 0.82)):
    x = p.x
    p.read_at = getattr(p, "read_at", p.now - 24) + 1
    listing = ["offer1", p.now + 3600, "g", "p", "Test Player", "POR", "DEN", "G",
               x["st"], "Points", x["scope"], x["l"], *pair, 0]
    view = wl.build(p.lg, p.snap, {"books": [dict(v=1, league=p.lg, at=p.read_at,
                                                 rows=[listing], book=p.book)]}, p.now - 1)
    wl.LIVE[p.lg] = view
    return json.loads(view["body"])["records"][0]


def fixture(monkeypatch, lg="nba"):
    p = publish(monkeypatch, lg=lg, book="underdog")
    x = p.x
    orig = json.loads(x["rec"])
    x.update(l=1.5, m=[1.10, 0.86], o=[1, 1], g=True, fid="fixture", po=.55, pu=.45, lean="over", wh=False)
    p.quote = {"r": x["r"], "l": x["l"], "o": x["o"], "m": x["m"], "v": x["variant"]}
    x["rev"] = ws.offer_rev(p.quote)
    orig["offer"].update(line=x["l"], revision=x["rev"])
    for key, v in zip(("over", "under"), x["m"]):
        orig["offer"][key].update(offered=True, payout=v)
    x["rec"] = json.dumps(orig, separators=(",", ":")).encode()
    p.snap["body"] = b'{"records":[' + x["rec"] + b']}'
    monkeypatch.setattr(ws, "snapshot", lambda *a: p.snap)
    monkeypatch.setattr(ws, "live_check", lambda *a: {"ok": True})
    p.old = orig
    p.leg = dict(book=p.book, side="over", row_id=x["rid"], line=x["l"], rev=x["rev"],
                 read_rev=x["read_rev"], shown_p=.55, sport=lg)
    return p


@pytest.mark.parametrize("lg", ["nba", "nfl"])
@pytest.mark.parametrize("new", [(1.13, .82), (1.13, .86), (1.1, .82)])
def test_exact_prices_bind_board_tap_saved_pick_and_native_revision(monkeypatch, lg, new):
    p = fixture(monkeypatch, lg)
    before = json.loads(p.x["rec"])
    r = update(p, new)
    o = r["offer"]
    assert [o[k]["payout"] for k in ("over", "under")] == list(new)
    assert o["revision"] != before["offer"]["revision"]
    assert o["revision"] == ws.offer_rev(dict(p.quote, m=list(new)))
    assert update(p, new)["offer"]["revision"] == o["revision"]
    o = json.loads(wl.LIVE[lg]["body"])["records"][0]["offer"]
    companion = {"row_id": p.key[1], "platform": "prizepicks", "revision": "other"}
    exact = {"row_id": p.key[1], "platform": p.book, "revision": p.x["rev"], "line": 1.5}
    got = wl.confirm(lg, *p.key, {"record": p.old, "books": [exact, companion]})
    assert got["record"]["offer"] == o
    assert got["books"][0]["revision"] == o["revision"]
    assert got["books"][1] == companion
    assert every_track._find(p.srv, lg, *p.key)["rec"]["offer"] == o
    assert p.old == before == json.loads(p.x["rec"])
    assert not wl.drop_legs(lg, [p.leg])
    assert update(p, (1.1, .86))["offer"]["revision"] == p.x["rev"]


@pytest.mark.parametrize("side,paid", [("over", 1.13), ("under", .82)])
def test_old_pick_needs_recheck_and_new_manual_pick_uses_current_multiplier(monkeypatch, side, paid):
    p = fixture(monkeypatch)
    r = update(p)
    now = datetime.fromtimestamp(p.now, timezone.utc)
    leg = dict(p.leg, side=side, shown_p=.55 if side == "over" else .45)
    old = ws.check_leg(p.srv, leg, p.lg, now)
    assert not old["ok"] and "moved" in [m["code"] for m in old["problems"]]
    assert old["current"]["rev"] == r["offer"]["revision"]
    fresh = dict(leg, rev=r["offer"]["revision"])
    ok = ws.check_leg(p.srv, fresh, p.lg, now)
    assert ok["ok"] and ok["_ev"]["multiplier"] == paid
    assert ok["_x"]["rev"] == fresh["rev"]
    assert json.loads(ok["_x"]["rec"])["offer"] == r["offer"]
    assert not ws.check_leg(p.srv, fresh, p.lg, now, automated=True)["ok"]
    assert p.x["m"] == [1.1, .86]


def test_price_moving_while_the_pick_is_checked_cannot_be_accepted(monkeypatch):
    p = fixture(monkeypatch)
    update(p, (1.1, .86))
    def moves(*args):
        update(p)
        return {"ok": True}
    monkeypatch.setattr(ws, "live_check", moves)
    result = ws.check_leg(p.srv, p.leg, p.lg, datetime.fromtimestamp(p.now, timezone.utc))
    assert not result["ok"] and any(q["code"] in {"moved", "retry"} for q in result["problems"])


def test_a_newer_primary_revision_cannot_receive_an_old_views_price(monkeypatch):
    p = fixture(monkeypatch)
    update(p)
    p.old["offer"]["revision"] = "another-native-offer"
    assert wl.confirm(p.lg, *p.key, {"record": p.old})["record"] == p.old


@pytest.mark.parametrize("change", ["generation", "withdrawn", "expired", "different_price", "missing_proof"])
def test_broken_or_expired_price_proof_cannot_revive_the_original_multiplier(monkeypatch, change):
    p = fixture(monkeypatch)
    fresh = update(p)
    v = wl.LIVE[p.lg]
    if change == "generation":
        v["gen"] += 1
    elif change == "withdrawn":
        v["omit"].add(p.key)
    elif change == "expired":
        v["at"] = p.now - wl.NOW_S
    elif change == "different_price":
        v["payouts"][p.key] = (1.10, 0.85)
    else:
        v["payout_revisions"].pop(p.key)
    for rev in (p.leg["rev"], fresh["offer"]["revision"]):
        leg = dict(p.leg, rev=rev)
        assert not ws.check_leg(p.srv, leg, p.lg, datetime.fromtimestamp(p.now, timezone.utc))["ok"]


def test_decimal_fields_do_not_disappear_when_an_app_multiplier_changes(monkeypatch):
    p = fixture(monkeypatch)
    p.x["d"] = p.quote["d"] = [1.98, 1.85]
    p.old["offer"]["revision"] = p.x["rev"] = ws.offer_rev(p.quote)
    for key, v in zip(("over", "under"), p.x["d"]):
        p.old["offer"][key]["price"] = v
    p.x["rec"] = json.dumps(p.old, separators=(",", ":")).encode()
    p.snap["body"] = b'{"records":[' + p.x["rec"] + b']}'
    o = update(p)["offer"]
    assert [o[k]["price"] for k in ("over", "under")] == p.x["d"]
    assert o["revision"] == ws.offer_rev(dict(p.quote, m=[1.13, .82]))


@pytest.mark.parametrize("lg", ["nba", "nfl"])
@pytest.mark.parametrize("during", [False, True])
def test_repricing_never_extends_a_native_offer_lock(monkeypatch, lg, during):
    p = fixture(monkeypatch, lg)
    current = [p.now]
    monkeypatch.setattr(ws.time, "time", lambda: current[0])
    cutoff = p.now + 2
    p.x["lock_utc"] = wl._iso(cutoff)
    p.old["event"]["lock_utc"] = p.old["offer"]["expires_at"] = p.x["lock_utc"]
    p.x["rec"] = json.dumps(p.old, separators=(",", ":")).encode()
    p.snap["body"] = b'{"records":[' + p.x["rec"] + b']}'
    r = update(p)
    assert r["event"]["lock_utc"] == r["offer"]["expires_at"] == wl._iso(cutoff)
    leg = dict(p.leg, rev=r["offer"]["revision"])
    ok = ws.check_leg(p.srv, leg, lg, datetime.fromtimestamp(p.now, timezone.utc))
    assert ok["ok"] and ok["current"]["lock_utc"] == wl._iso(cutoff)
    assert ok["current"]["start_utc"] == p.x["start"] != wl._iso(cutoff)

    def delayed(*args):
        current[0] = cutoff
        return {"ok": True}

    monkeypatch.setattr(ws, "live_check", delayed)
    current[0] = p.now if during else cutoff
    closed = ws.check_leg(p.srv, leg, lg, datetime.fromtimestamp(current[0], timezone.utc))
    assert not closed["ok"]
    assert any(problem["code"] == "locked" for problem in closed["problems"])


@pytest.mark.parametrize("lg", ["nba", "nfl"])
@pytest.mark.parametrize("automated", [False, True])
def test_ordinary_tipoff_during_price_check_blocks_even_without_a_provider_override(monkeypatch, lg, automated):
    p = fixture(monkeypatch, lg)
    start = wl._ts(p.x["start"])
    assert not p.x.get("lock_utc")
    called = []

    def checked(*args):
        called.append(True)
        monkeypatch.setattr(ws.time, "time", lambda: start)
        return {"ok": True}

    monkeypatch.setattr(ws, "live_check", checked)
    result = ws.check_leg(p.srv, p.leg, lg, datetime.fromtimestamp(p.now, timezone.utc), automated=automated)
    assert called
    assert not result["ok"] and result["current"] is None
    assert [q["code"] for q in result["problems"]] == ["locked"]
