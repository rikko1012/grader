"""A price, a pool leg and a returned slip must describe the same currently usable offer."""
import json
import pytest

import server
import workspace_api as api
import workspace_auto as auto
import workspace_books as books
import workspace_ev as ev
import workspace_price_slips as price
import workspace_sports as sports
from tests.test_auto_withdrawal_1226 import KEY, NBA, doc, example, ready, slips  # noqa: F401
from tests.test_auto_slips_cost import _nba_board


def board(monkeypatch):
    monkeypatch.setattr(api, "_slip_table", lambda _: {"sport_bands": {}})
    records = _nba_board(monkeypatch, n_ev=4, per=1)
    snap = sports._SNAP["nba"] = books.records(server, "nba")[1]
    return records, snap


def offer(now):
    row = dict(key="nba|prizepicks|r", line=12.5, revision="a", side="over", basis="market",
               p_market=.61, ev=.04, sources=[{"kind": "sportsbook", "age_s": 10}])
    leg = dict(sport="nba", book="prizepicks", row_id="r", line=12.5, revision="a", side="over",
               line_type="standard", start=books._iso(now + 3600))
    return leg, {"as_of": now, "rows": [row]}


@pytest.mark.parametrize("alias", [False, True])
def test_generated_leg_uses_the_actual_revision_field(ready, alias):
    leg, prices = offer(ready.now)
    assert price.positive_pool([leg], prices)
    if alias:
        leg["rev"] = "a"
    leg["revision"] = "b"
    assert not price.positive_pool([leg], prices)
    assert price.ev_expiry([leg], prices) is None


def test_unchanged_line_repriced_at_the_book_cannot_back_a_generated_slip(ready, monkeypatch):
    board(monkeypatch)
    entry = {"app": "prizepicks", "entry": "power", "n": 2}
    args = (server, entry, NBA, ["nba"], (), ready.now)
    current, _ = auto._entry_slips(*args)
    assert current["slips"]
    generate = api._generate

    def rerated(*a, **k):
        status, raw = generate(*a, **k)
        d = json.loads(raw)
        for slip in d["slips"]:
            slip["legs"][0]["revision"] = "replaced-while-generating"
        return status, json.dumps(d).encode()

    monkeypatch.setattr(api, "_generate", rerated)
    assert not auto._entry_slips(*args)[0]["slips"]


def test_one_leg_with_no_supporting_price_cannot_borrow_the_others_deadline(ready):
    leg, prices = offer(ready.now)
    assert price.ev_expiry([leg], prices) > ready.now
    assert price.ev_expiry([leg, dict(leg, row_id="removed")], prices) is None


def test_conflicting_prices_for_one_id_are_not_cherry_picked(ready):
    leg, prices = offer(ready.now)
    prices["rows"].append(dict(prices["rows"][0], revision="b", ev=-.1))
    assert not price.positive_pool([leg], prices)
    assert price.ev_expiry([leg], prices) is None


def test_a_selected_offer_expires_at_the_builders_existing_lead_boundary(ready):
    leg, prices = offer(ready.now)
    lock = int(ready.now) + api.sq.LEAD_S + 3
    leg["start"] = books._iso(lock)
    prices["rows"][0]["start_utc"] = books._iso(lock + 3600)
    assert price.positive_pool([leg], prices)
    assert price.ev_expiry([leg], prices) == lock - api.sq.LEAD_S


def test_a_board_aged_out_inside_the_warm_window_drops_its_slips(ready, monkeypatch):
    monkeypatch.setenv("AUTOBUILD_POOL_AGE", "1")
    _, snap = board(monkeypatch)
    snap["at"] = ready.now - api.POOL_MAX_AGE_S + 1
    assert slips(doc())
    ready.now += 2
    assert not slips(doc())
    snap["at"] = ready.now
    assert slips(doc())


def test_verified_local_starter_hold_overrides_unchanged_remote_tags(ready, monkeypatch):
    records, snap = board(monkeypatch)
    snap["etags"] = {"primary": '"unchanged"'}
    assert slips(doc())
    # Like workspace_sports._retained_starters, replace the local body and
    # index while retaining the exact external tags, item count and clock.
    updated = {}
    for row, _ in records:
        row["scout"]["hold"] = {"label": "Held", "code": "starter"}
        k = row["offer"]["platform"], row["offer"]["offer_id"]
        updated[k] = dict(snap["index"][k], rec=json.dumps(row))
    snap.update(index=updated, body=json.dumps({"records": [r for r, _ in records]}).encode(),
                gen=2, starter_notices={("game", "player"): True})
    assert not slips(doc())


def test_new_source_hold_policy_invalidates_the_stored_doc(ready, monkeypatch):
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "0")
    monkeypatch.setattr(auto, "ev_part", lambda *a: example(ready.now + 50) if not api.sq.source_holds_on()
                        else {"state": "ok", "entries": []})
    assert slips(doc())
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    assert not slips(doc())


@pytest.mark.parametrize("why", ["expires", "withdrawn"])
def test_waiter_rechecks_the_body_after_a_concurrent_close(ready, monkeypatch, why):
    monkeypatch.setattr(auto, "ev_part", lambda *a: example(int(ready.now) + 1))
    shared = server.shared

    def overlap(k, fn, ttl):
        answer = shared(k, fn, ttl=ttl)
        if k[0] == "ws_auto_doc":
            if why == "expires":
                ready.now = int(ready.now) + 1
            else:
                sports._SNAP["nba"] = {"body": b"new empty board"}
        return answer

    monkeypatch.setattr(server, "shared", overlap)
    assert auto.serve(server, NBA) == (503, auto._BUSY)


def test_same_publication_new_board_rule_cannot_keep_a_retired_pick(ready, monkeypatch):
    board(monkeypatch)
    epoch = [1]
    monkeypatch.setattr(api.gen_sports, "board_on", lambda: True)
    monkeypatch.setattr(api.gen_sports, "laid_over", lambda *a: None)
    monkeypatch.setattr(api.gen_sports, "with_board", lambda sport, recs, *a: recs)
    monkeypatch.setattr(api.grade_every, "mark", lambda sport: epoch[0] if sport == "nba" else None)
    monkeypatch.setattr(api, "_board_mark", lambda srv, sport, *a: api.grade_every.mark(sport))
    original = api.grade_every.for_slips

    def published(sport, rows):
        if sport == "nba" and epoch[0] == 2:
            return [dict(r, scout=dict(r["scout"], letter_held=True)) for r in rows]
        return original(sport, rows)

    monkeypatch.setattr(api.grade_every, "for_slips", published)
    assert slips(doc())
    epoch[0] += 1
    assert not slips(doc())
