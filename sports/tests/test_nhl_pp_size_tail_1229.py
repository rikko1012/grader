"""A size-stopped PP pass may fill compact 1P room only after the ordinary queue has ended."""
from types import SimpleNamespace
from datetime import datetime, timedelta
import pytest
from offer_contracts import new_sports_prices as wire
from sports.new_sports import nhl_pp_keep, price_options, splits, store
from sports.tests.test_nhl_pp_facts_1227 import db, publish  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import NOW
from sports.tests.test_nhl_pp_window_1229 import slate  # noqa: F401

FLAG = "SPORTS_NHL_PP_SIZE_TAIL_1229"


@pytest.fixture
def expanded(db, monkeypatch):
    # The standard 2,157-offer pinned slate normally has one past game.
    # Repeat its synthetic fixture on distinct dates to exercise actual wire pressure.
    write, binding = store.append, {}

    def more(path, rows, *args, **kwargs):
        assert len(rows) == 410
        def spread():
            for row in rows:
                for i in range(10):
                    key = row["player_id"], i
                    game = dict(row, event_id=f"nhl:nhl:{2025020412-i}",
                                start=(datetime.fromisoformat(row["start"]) - timedelta(days=2*i)).isoformat())
                    if path.parent.name == "splits":
                        game["context"] = dict(game["context"], base=binding[key])
                    else:
                        binding[key] = splits.binding(game)
                    yield game
        data = list(spread())
        for i in range(0, len(data), 1024):
            write(path, data[i:i+1024], *args, **kwargs)
    monkeypatch.setattr(store, "append", more)


def compare(before, after):
    assert before.visits == after.visits == []
    assert before.logs.items() <= after.logs.items()
    assert before.late == after.late == []
    for a, b in zip(before.raw[wire.PP]["other"], after.raw[wire.PP]["other"], strict=True):
        assert a[:2] == b[:2] and (not a[2] or a[2] == b[2])
        if a[2] != b[2]:
            assert b[2][3]["scope"] == "first_period"
            end = wire.ts(b[2][1]) + wire.ANALYSIS_LIFE
            assert not wire.extra("nhl", after.raw[wire.PP]["seen"], b, end)[0].get("research_log")


@pytest.mark.parametrize("slate", [1300], indirect=True)
def test_only_size_stop_can_use_verified_compact_tail(expanded, slate, monkeypatch):
    attach = price_options.attach
    cap = 1_750_000

    def capped(doc, sources, now, max_bytes, **kwargs):
        attach(doc, sources, now, cap, **kwargs)
        assert len(price_options._encode(doc)) <= cap

    def run(enabled, **changes):
        with monkeypatch.context() as flags:
            flags.setattr(price_options, "attach", capped)
            flags.setenv(FLAG, str(int(enabled)))
            return slate(True, **dict(dict(lead=1.50, seconds_left=8.), **changes))

    old, new = run(False), run(True)
    compare(old, new)
    assert "size_tail_1p" not in old.raw[wire.PP] and new.raw[wire.PP]["size_tail_1p"] is True
    assert old.counts["nhl_pp_size_deferred"] == 1026
    assert old.counts["nhl_pp_1p_sent_logs"] == 0
    assert new.counts["nhl_pp_1p_sent_logs"] == 17
    assert new.counts["nhl_pp_1p_size_deferred"] == 615 - 17
    assert new.counts["nhl_pp_size_deferred"] == 1026 - 17
    assert new.counts["nhl_pp_box_reads"] == new.counts["nhl_pp_detail_reads"] == 0
    assert len(new.logs) == len(old.logs) + 17
    assert old.elapsed < new.elapsed <= old.elapsed + .012
    assert new.logs.items() <= slate(True, pressure=False).logs.items()
    # Charge 2.5 ms per proof. The fifth one finishes after 12 ms.
    limited = run(True, companion=.0025)
    compare(old, limited)
    assert limited.counts["nhl_pp_1p_sent_logs"] == 4
    # A later size cutoff after 1P has started cannot displace any of those logs.
    cap = 1_900_000
    before, after = run(False), run(True)
    assert before.counts["nhl_pp_1p_sent_logs"] > 0 and after.raw == before.raw


@pytest.mark.parametrize("slate", [1300], indirect=True)
def test_preview_cannot_borrow_a_changed_binding_or_more_time(expanded, slate, monkeypatch):
    attach, lookup = price_options.attach, nhl_pp_keep.Kept.lookup

    def capped(doc, sources, now, max_bytes, **kwargs):
        attach(doc, sources, now, 1_750_000, **kwargs)

    def exercise(case):
        seen = []

        def guard(self, row, proof, detail, warm):
            if warm != "reserve":
                return lookup(self, row, proof, detail, warm)
            seen.append(row["row_id"])
            if case in ("wall", "deadline"):
                end = nhl_pp_keep.time.monotonic() + .025 if case == "wall" else self.read_until
                nhl_pp_keep.time.monotonic = lambda: end
            if case == "role":
                proof = dict(proof, role="G")
            if case == "ladder":
                row = dict(row, _ladder_key="not-a-price")
            value = lookup(self, row, proof, detail, warm)
            if case == "pin":
                self.pinned = self.pinned[0], lambda: False
            return value

        with monkeypatch.context() as flags:
            flags.setattr(price_options, "attach", capped)
            flags.setenv(FLAG, str(int(case != "off")))
            flags.setattr(nhl_pp_keep.Kept, "lookup", guard)
            result = slate(True, lead=1.50, seconds_left=8.)
        assert bool(seen) == (case != "off")
        assert len(seen) == len(set(seen)) <= 64
        return result

    baseline = exercise("off")
    for case in ("role", "ladder", "pin", "wall", "deadline"):
        current = exercise(case)
        assert current.raw == baseline.raw and current.visits == baseline.visits == []


def test_pending_underdog_proofs_take_precedence_even_with_an_empty_price_wire():
    pending = SimpleNamespace(done=[], peers=[], position_forms=[(None, ["example", "packet"])])
    def room(*args):
        return price_options._nhl_size_room(*args, {})
    assert room(wire.MAX_WIRE + 20_000, pending, True)
    assert not room(wire.MAX_WIRE + 16_384, pending, True)
    assert not room(wire.MAX_WIRE + 20_000, pending, False)
    assert not room(wire.MAX_WIRE + 20_000, None, True)
    pending.done.append(object())
    assert not room(wire.MAX_WIRE + 20_000, pending, True)
    pending.done.clear()
    pending.peers.append(object())
    assert not room(wire.MAX_WIRE + 20_000, pending, True)


@pytest.mark.parametrize("repriced", [False, True])
def test_rebase_omits_only_optional_1p_when_primary_restoration_needs_space(db, repriced):
    prior, _ = publish(db)
    block = prior["research_prices"][wire.PP]
    feeds = prior["feeds"]
    sources = {wire.PP: block} if repriced else {}

    def renew(limit):
        result = dict(sport="nhl", feeds=feeds, counts={}, rows=[])
        price_options.attach(result, sources, NOW, limit, previous=prior)
        assert len(price_options._encode(result)) <= limit
        return result

    # With no marker, all existing periods must survive, even on a tight rebase.
    assert renew(wire.MAX_WIRE)["counts"]["nhl_pp_1p_sent_logs"] == 4
    block["size_tail_1p"] = True
    raw = price_options._encode(prior)
    large = renew(wire.MAX_WIRE + 30_000)
    small = renew(wire.MAX_WIRE)
    assert large["counts"]["nhl_pp_1p_sent_logs"] == 4
    assert small["counts"]["nhl_pp_1p_sent_logs"] == 0
    assert small["counts"]["nhl_pp_sent_logs"] == 1
    for a, b in zip(large["research_prices"][wire.PP]["other"], small["research_prices"][wire.PP]["other"], strict=True):
        assert a[:2] == b[:2]
        if a != b:
            assert a[2][3]["scope"] == "first_period" and b[2] is None
    assert price_options._encode(prior) == raw


def test_rebase_protects_entire_pending_original_row_and_never_removes_a_lock(db):
    prior, _ = publish(db)
    block = prior["research_prices"][wire.PP]
    block["size_tail_1p"] = True
    block["other"][-1][2][2] = "earlier lock"
    doc = {"rows": [{"row_id":"r", "quote":{"missing_reason":"refresh_pending"}}]}
    prior["rows"] = [{"row_id":"r", "history":"x"*2000}]
    size = wire.MAX_WIRE + 16_384 + 1024 + price_options._size(prior["rows"][0])
    assert price_options._nhl_rebase(doc, prior, block, size, wire.MAX_WIRE) is prior
    before = price_options._encode(prior)
    reduced = price_options._nhl_rebase(doc, prior, block, size - 1, wire.MAX_WIRE)
    assert reduced["research_prices"][wire.PP]["other"][-1] == block["other"][-1]
    assert reduced["research_prices"][wire.PP]["other"][1][2] is None
    assert price_options._encode(prior) == before
