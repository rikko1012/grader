"""Underdog option changes are distinct from the withdrawal of a CS2 line."""
from copy import deepcopy
from datetime import datetime, timezone
from io import BytesIO
import json
import time
from types import SimpleNamespace

import pytest

import comparison
import feedgate
import server
import slip_builder
import underdog
import workspace_api as api
from tests.test_cs2_balanced_1226 import available, feed
from tests.workspace_fixture import Fixture, MODEL, leg_of, row


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    monkeypatch.setenv("SCOUT_CS2_UD_BALANCED", "1")
    monkeypatch.setenv("SCOUT_SIDE_FACTS", "1")


@pytest.mark.parametrize("side,key", [("over", "higher"), ("under", "lower")])
def test_paused_side_cannot_keep_its_previous_terms_or_borrow_from_an_alternate(monkeypatch, side, key):
    base, = underdog.parse(feed())
    alt = dict(base, id="different", alt=True)
    base[side + "_available"] = False
    snap = dict(at=time.time(), rows=[alt, base], error=None)
    monkeypatch.setattr(underdog, "board", lambda: snap)
    saved = server.quote_record("underdog", base, None)
    assert base[key] is not None
    assert saved[side + "_offered"] is False
    assert saved["price_" + side] is saved["payout_" + side] is None
    args = (base["player"], "hs", "12", base["line"], "standard", "underdog", base["start"], side)
    assert server.feed_less_available(*args) is False
    snap["rows"] = [alt]
    assert server.feed_less_available(*args) is None
    # Unreported availability and no payout are still unknown on a legacy row.
    old = dict(base)
    del old[side + "_available"]
    old[key] = None
    assert server.quote_record("underdog", old, None)[side + "_offered"] is None


def test_owner_link_cannot_outlive_the_exact_standard_line():
    import ud_tails
    from tests.test_udlink import TAIL, _live, _rec
    rec, live = _rec(), _live()
    saved = {"sig": ud_tails.leg_sig(rec), "url": TAIL}
    assert server.tail_visible(rec, saved, live) == TAIL
    live["u1"]["alt"] = True
    assert server.tail_visible(rec, saved, live) is None


@pytest.mark.parametrize("hi,lo", [(".91", "1.05"), ("1.0", "1.0")])
@pytest.mark.parametrize("closed", ["higher", "lower", "both", "empty", "absent", "null"])
def test_active_line_survives_closed_options(hi, lo, closed, monkeypatch):
    d = feed(hi=hi, lo=lo)
    original, = underdog.parse(d)
    line = d["over_under_lines"][0]
    if closed == "absent":
        del line["options"]
    elif closed in ("empty", "null"):
        line["options"] = [] if closed == "empty" else None
    else:
        for opt in line["options"]:
            if closed in (opt["choice"], "both"):
                opt["status"] = "suspended"
    r, = underdog.parse(d)
    assert available(r) and api.offer_rev(r) != api.offer_rev(original)
    board = dict(at=time.time(), rows=[r], error=None)
    monkeypatch.setattr(underdog, "board", lambda: board)
    for pick, side, choice in [("More", "over", "higher"), ("Less", "under", "lower")]:
        offered = closed in ("higher", "lower") and closed != choice
        assert r[side + "_available"] is offered
        saved = server.quote_record("underdog", r, server.feed_meta("underdog", board))
        assert saved[side + "_offered"] is offered
        assert saved["payout_" + side] == r[choice]
        assert saved["price_" + side] == r["price_" + choice]
        assert comparison.offer_side(r, pick, "underdog") is offered
        assert server.feed_less_available(r["player"], "hs", "12", r["line"], book="underdog",
                                          start=r["start"], side=side) is offered
        for key in (choice, "price_" + choice):
            assert r[key] == (original[key] if offered else None)
        x = row(r["id"], "underdog", r["player"], r["team"], r["opponent"], r["line"], pick, .7, 7, r["start"])
        x.update(r)
        x["unavailable"] = server.side_unavailable(x)
        rec = api.record_of(x)
        assert rec["offer"][side]["offered"] is offered
        if not offered:
            assert x["unavailable"] == server.SIDE_NOT_OFFERED
            assert rec["scout"]["offer_fact"]["actionable"] is False and not rec["scout"]["units"]
            assert slip_builder.why_excluded(x, slip_builder.normalize_settings({"book": "underdog"}),
                                             MODEL, datetime.now(timezone.utc)) == server.SIDE_NOT_OFFERED
    monkeypatch.setenv("SCOUT_CS2_UD_BALANCED", "0")
    legacy, = underdog.parse(d)
    assert legacy["alt"] == (hi != "1.0" and closed in ("higher", "lower"))
    assert (legacy["over_available"], legacy["under_available"]) == (r["over_available"], r["under_available"])


@pytest.mark.parametrize("closed", ["higher", "lower"])
def test_only_one_option_listed(closed):
    d = feed()
    ln = d["over_under_lines"][0]
    ln["options"] = [o for o in ln["options"] if o["choice"] != closed]
    r, = underdog.parse(d)
    assert available(r)
    assert (r["higher"], r["lower"]) == ((None, 1.05) if closed == "higher" else (.91, None))
    assert (r["over_available"], r["under_available"]) == (closed != "higher", closed != "lower")


@pytest.mark.parametrize("status", ["suspended", "deleted", "inactive"])
def test_line_withdrawal_wins_over_duplicate_active_copy(status):
    d = feed()
    stale = deepcopy(d["over_under_lines"][0])
    d["over_under_lines"][0]["status"] = status
    assert not underdog.parse(d) and not underdog.ids_of(d)
    d["over_under_lines"].append(stale)
    assert not underdog.parse(d) and not underdog.ids_of(d)


@pytest.mark.parametrize("change", [dict(line_type="alternate"), dict(line_type="adjusted"), dict(line_type="promo"),
                                    dict(stable_id="base|alternate"), dict(non_discounted_stat_value=15),
                                    dict(live_event=True), dict(expires_at="2026-01-01T00:00:00Z")])
def test_option_pause_cannot_reclassify_another_product(change):
    d = feed()
    line = d["over_under_lines"][0]
    line.update(change)
    for _ in range(3):
        assert not any(available(r) for r in underdog.parse(d))
        if line["options"]:
            line["options"].pop()


@pytest.mark.parametrize("bad", [dict(payout_multiplier=None), dict(payout_multiplier=""), dict(payout_multiplier="NaN"),
                                  dict(payout_multiplier=True), dict(over_under_line_id="previous"), dict(choice="other")])
def test_unverified_open_option_is_not_a_pause(bad):
    d = feed()
    options = d["over_under_lines"][0]["options"]
    options[0]["status"] = "suspended"
    options[1].update(bad)
    assert not underdog.parse(d)


def test_prefer_open_balanced_line_in_both_orders():
    d = feed()
    lines = d["over_under_lines"]
    lines.extend(feed(oid=oid)["over_under_lines"][0] for oid in ("half", "paused"))
    lines[1]["options"].pop()
    lines[2]["options"] = []
    for want in ("base", "half", "paused"):
        for _ in range(2):
            lines.reverse()
            assert [r["id"] for r in underdog.parse(d) if available(r)] == [want]
        lines.pop(0)


def test_successive_refreshes_replace_quotes_and_links(monkeypatch, tmp_path):
    d = feed()
    ln = d["over_under_lines"][0]
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(underdog, "_BOARD", {})
    monkeypatch.setattr(underdog, "_IDS", {})
    monkeypatch.setattr(underdog, "_BUSY", [False])
    monkeypatch.setattr(underdog, "_OPEN", {"by": {}})
    monkeypatch.setattr(underdog, "_LAST_SEEN", {})
    response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: d)
    monkeypatch.setattr(feedgate, "wrap_get", lambda *args: lambda *a, **kw: response)
    for status, count in [("active", 2), ("active", 1), ("active", 0), ("suspended", 0), ("active", 2)]:
        ln["status"] = status
        for i, opt in enumerate(ln["options"]):
            opt["status"] = "active" if i < count else "suspended"
        underdog._refresh()
        board = underdog.board()
        assert not board["error"]
        assert bool(underdog.ud_ids("base")) == bool(count)
        if status != "active":
            assert not board["rows"]
            continue
        r, = board["rows"]
        assert available(r) and r["over_available"] + r["under_available"] == count
        assert (r["higher"], r["lower"]) == (.91 if count else None, 1.05 if count == 2 else None)


@pytest.fixture
def member_board(monkeypatch, tmp_path):
    """Use the actual local check, tracking and settlement code with a temporary store."""
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "BOARD", {})
    monkeypatch.setattr(api, "access", lambda *args: {"cs2": True})
    fx = Fixture(tmp_path)
    x = fx.by("vargo")
    d = feed(oid=x["id"])
    d["games"][0].update(title=x["team"] + " vs " + x["opponent"], scheduled_at=x["start"])
    d["players"][0]["last_name"] = x["nick"]
    original, = underdog.parse(d)
    x.update(original, graded_line=original["line"])
    fx.install(monkeypatch.setattr)
    api.reset()
    try:
        yield fx, x, d
    finally:
        api.reset()


def _post(handler, legs, user, idem):
    raw = json.dumps(dict(legs=legs, idem=idem, entry_key="underdog", entry_type="standard")).encode()
    h = SimpleNamespace(rfile=BytesIO(raw), send=lambda code, doc: (code, doc), load_test=lambda: False)
    return handler(h, server, {}, user, False, "Fixture", len(raw))


def test_recheck_rejects_withdrawn_terms_and_preserves_both_receipts(member_board):
    fx, x, d = member_board
    original = dict(x)
    legs = [leg_of(api.record_of(r)) for r in (x, fx.by("orlo"))]
    tracked = _post(api.post_track, legs, "owner", "initial-0001")
    assert tracked[0] == 200 and tracked[1]["ok"]
    store = api.store()
    before = store.mine("owner")["receipts"]
    assert len(before) == 2
    for state, reasons in [("higher", ["moved", "side"]), ("lower", ["moved"]), ("both", ["moved", "side"]),
                           ("price", ["moved"]), ("suspended", ["gone"]), ("deleted", ["gone"]), ("restored", [])]:
        changed = deepcopy(d)
        ln = changed["over_under_lines"][0]
        if state in ("deleted", "suspended"):
            ln["status"] = state
        elif state == "price":
            ln["options"][0]["payout_multiplier"] = ".85"
        else:
            for opt in ln["options"]:
                if state in (opt["choice"], "both"):
                    opt["status"] = "suspended"
        rows = underdog.parse(changed)
        if rows:
            if x not in fx.rows:
                fx.rows.append(x)
            x.update(rows[0])
            x["unavailable"] = server.side_unavailable(x)
        elif x in fx.rows:
            fx.rows.remove(x)
        server._GB.clear()
        server._RESULTS.clear()
        code, doc = _post(api.post_recheck, legs, "other", "recheck-" + state)
        assert code == 200
        assert [p["code"] for p in doc["legs"][legs[0]["id"]]["problems"]] == reasons
        assert doc["entries"]["underdog"]["trackable"] is (not reasons)
        if reasons:
            assert _post(api.post_track, legs, "other", "attempt-" + state)[0] == 409
        assert _post(api.post_track, legs, "owner", "initial-0001") == tracked
        assert store.mine("owner")["receipts"] == before
    assert api.offer_rev(x) == api.offer_rev(original) and not store.mine("other")["receipts"]
    fx.rows.remove(x)
    fx.settle(x, actual=19)
    fx.settle(fx.by("orlo"), actual=20)
    assert store.settle_once()["first"] == 2
    after = store.mine("owner")["receipts"]
    assert [(r["player"], r["status"]) for r in after] == [("vargo", "hit"), ("orlo", "miss")]
