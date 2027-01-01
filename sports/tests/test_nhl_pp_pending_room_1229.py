"""NHL pending proofs and refreshed primary games always own their bytes first."""
from copy import deepcopy

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import nhl_pending, price_options as prices
from sports.tests.test_nhl_pp_facts_1227 import db, publish  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import NOW

FLAG = "SPORTS_NHL_PP_PENDING_ROOM_1229"


def pending_row(i):
    return dict(row_id=str(i), offer=dict(platform=wire.UD, event_id="a", player_id=str(i),
                stat="shots_on_goal", scope="full_game"), quote=dict(missing_reason="refresh_pending"),
                research_log=dict(games=[[str(j), "2026-12-01", "Montr\u00e9al", j] for j in range(20)]))


@pytest.mark.parametrize("count", [14, 64])
def test_exact_worker_capacity_keeps_every_pending_row_and_form(monkeypatch, count):
    monkeypatch.setenv(FLAG, "1")
    task = nhl_pending.Pending(NOW)
    task.done = [pending_row(i) for i in range(count)]
    task.position_forms = [(task.done[0], ["form", ["packet"]])]
    expected = deepcopy(task.done)
    forms = prices._size({"nhl_position_form": task.position_forms[0][1]})
    limit = wire.MAX_WIRE + 16_384 + forms + sum(prices._size(r) + 1 for r in task.done)
    tag = {}
    assert not prices._nhl_size_room(limit - 1, task, True, tag)
    assert not prices._nhl_size_room(limit, task, False, tag)
    assert tag == {}
    assert prices._nhl_size_room(limit, task, True, tag) and tag == {"size_tail_1p": True}
    assert task.done == expected
    board = {"rows": [], "counts": {}, "research_prices": {wire.PP: tag}}
    task.publish(board, 7000, limit, priced_size=lambda doc: wire.MAX_WIRE)
    expected[0]["nhl_position_form"] = task.position_forms[0][1]
    assert board["rows"] == expected and board["counts"]["nhl_pending_logs"] == count
    monkeypatch.setenv(FLAG, "0")
    assert not prices._nhl_size_room(limit * 2, task, True, {})


def test_unsupported_pending_shape_and_peers_still_veto(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    task = nhl_pending.Pending(NOW)
    for batch in ([pending_row(i) for i in range(65)], [None], [object()]):
        task.done = batch
        assert not prices._nhl_size_room(9_000_000, task, True, {})
    task.done = [pending_row(0)]
    task.peers.append(object())
    assert not prices._nhl_size_room(9_000_000, task, True, {})


@pytest.mark.parametrize("repriced", [True, False])
def test_reprice_charges_all_pending_ids_and_matched_originals(db, monkeypatch, repriced):
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setattr(prices, "perf_counter", lambda: 0.)
    prior, _ = publish(db)
    pp = prior["research_prices"][wire.PP]
    pp["size_tail_1p"] = True
    prior["rows"] = [pending_row(i) for i in range(208)]
    originals = deepcopy(prior)
    rows = [pending_row(i) for i in range(217)]
    for row in rows:
        row.pop("research_log")
    result = dict(sport="nhl", rows=rows, feeds=prior["feeds"], counts={})
    free = wire.MAX_WIRE + 16_384 + 1024 * len(rows) + sum(map(prices._size, prior["rows"]))

    def renew(delta):
        doc = deepcopy(result)
        cap = prices._size(doc) + free + delta
        prices.attach(doc, {wire.PP: pp} if repriced else {}, NOW, cap, previous=prior)
        assert prices._size(doc) <= cap and doc["rows"] == rows and prior == originals
        return doc

    large, tight = renew(0), renew(-1)
    assert large["counts"]["nhl_pp_1p_sent_logs"] == 4
    assert tight["counts"]["nhl_pp_1p_sent_logs"] == 0
    for a, b in zip(large["research_prices"][wire.PP]["other"], tight["research_prices"][wire.PP]["other"], strict=True):
        assert a[:2] == b[:2]
        if a[2][3]["scope"] == "full_game":
            assert a == b
        else:
            assert b[2] is None
    monkeypatch.setenv(FLAG, "0")
    assert renew(0) == tight


def test_reprice_rejects_duplicates_oversize_and_expired_measurement(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    prior = {"rows": [pending_row(i) for i in range(256)], "research_prices": {}}
    block = {"other": []}
    def allowed(rows):
        return prices._nhl_rebase({"rows": rows}, prior, block, 9_000_000, wire.MAX_WIRE) is prior
    monkeypatch.setattr(prices, "perf_counter", lambda: 0.)
    assert allowed(prior["rows"])
    assert not allowed(prior["rows"] + [pending_row(256)])
    assert not allowed(prior["rows"][:90] + [pending_row(3)])
    ticks = iter([0., .012])
    monkeypatch.setattr(prices, "perf_counter", lambda: next(ticks, .012))
    assert not allowed(prior["rows"])


@pytest.mark.parametrize("forms", [8, 9, 16, 17])
def test_role_room_reserves_each_period_and_all_58_reprices(monkeypatch, forms):
    from offer_contracts import nhl_position
    from sports.new_sports import member
    from sports.tests.test_nhl_peer_deadline_1231 import ASOF, at, forward, seal

    monkeypatch.setenv(FLAG, "1")
    task = nhl_pending.Pending(NOW)
    task.done = [pending_row(i) for i in range(58)]
    board = {"rows": [], "counts": {}}
    games = [[f"nhl:nhl:{5000-j}", at(-86400*j), 2, j % 3] for j in range(1, 21)]
    for i in range(forms):
        row, proof, _, _ = forward(i)
        row["link"] = {k: proof[k] for k in ("event_id", "player_id")}
        full = seal(dict(row["offer"], offer_id=f"full-{i}", scope="full_game", label="Shots on Goal"))
        main = dict(row_id=wire.rid(full), offer=full, identity=dict(row["link"], source="nhl"),
                    forecast={"id": str(i)}, join=dict(quote_fresh=True, offer_revision=full["revision"],
                    forecast_receipt_id=str(i), quote_observed_at=full["observed_at"], evaluated_at=ASOF,
                    expires_at=row["quote"]["expires_at"]))
        packet = nhl_position.packet(row, main, games, proof["role"], ASOF)
        assert packet
        task.position_forms.append((row, packet))
        board["rows"].extend((main, row))

    expected = deepcopy(board["rows"] + task.done)
    needed = sum(len(member._canon({"nhl_position_form": v})) for _, v in task.position_forms)
    limit = wire.MAX_WIRE + 16_384 + needed + sum(len(member._canon(r)) + 1 for r in task.done)
    tag = {}
    assert not prices._nhl_size_room(limit - 1, task, True, tag)
    assert not prices._nhl_size_room(limit, task, False, tag)
    assert not tag
    if forms > 16:
        assert not prices._nhl_size_room(limit * 2, task, True, tag) and not tag
        return
    assert prices._nhl_size_room(limit, task, True, tag) and tag == {"size_tail_1p": True}
    task.publish(board, 7000, limit, priced_size=lambda doc: wire.MAX_WIRE)
    assert board["counts"]["nhl_pending_logs"] == 58 and board["counts"]["nhl_position_forms"] == forms
    for i in range(forms):
        main, row = board["rows"][2*i:2*i+2]
        assert nhl_position.checked(row, main, NOW.timestamp())[0]["games"] == games
        assert not nhl_position.checked(row, main, NOW.timestamp()+180)
        row.pop("nhl_position_form")
    assert board["rows"] == expected
