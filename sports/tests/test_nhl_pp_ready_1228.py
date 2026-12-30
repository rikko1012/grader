"""A short PP turn can recheck saved periods without displacing regular logs or reading a single box early."""
from datetime import timedelta

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member_research as mr, nhl_pp_keep, splits, store
from sports.tests.nhl_period_case import details
from sports.tests.test_nhl_pp_facts_1227 import db, publish
from sports.tests.test_nhl_pp_keep_1227 import clock, logs
from sports.tests.test_pp_nhl_period_research_1226 import NOW, offer, attach, rows


@pytest.mark.parametrize("seconds,enabled,binding,expected", [
    (1, "1", True, 4), (3, "1", True, 0), (1, "0", True, 0), (1, "1", False, 0)])
def test_period_checks_only_before_a_slow_cold_read(db, monkeypatch, clock, seconds, enabled, binding, expected):
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "1")
    monkeypatch.setenv("SPORTS_NHL_PP_READY_1228", enabled)
    monkeypatch.setenv("SPORTS_NHL_PP_TURNS_1230", "0")      # the 48 unread full games of the earlier order
    _, old = publish(db)
    now = NOW + timedelta(seconds=90)
    offers = [offer("goals", scope="full_game", label="Goals", offer_id="8000")]
    offers.extend(offer(k) for k in nhl_period.LABELS)
    offers.append(offer("assists", scope="full_game", label="Assists", offer_id="8001"))
    # Reduce the large queue to one existing full game, four verified
    # periods and the first cold candidate. Use the real pinned facts.
    load, lookup, calls = nhl_pp_keep.Kept._load, nhl_pp_keep.Kept.lookup, []
    def loaded(self):
        load(self)
        assert len(self.ready) == 5
        self.ready.update(dict.fromkeys(range(400)))
    def read(self, row, proof, detail, warm):
        o = row["offer"]
        if not binding and o["scope"] == "first_period":
            proof = dict(proof, player_id="nhl:nhl:999")
        calls.append((o["scope"], o["stat"]))
        if o["stat"] == "assists" and o["scope"] == "full_game":
            clock[0] += 5
        return lookup(self, row, proof, detail, warm)
    monkeypatch.setattr(nhl_pp_keep.Kept, "_load", loaded)
    monkeypatch.setattr(nhl_pp_keep.Kept, "lookup", read)
    attach_rows = mr.attach
    def large(directory, sport, pending, *args, **kw):
        # Keep extra queue entries outside wire assertions.
        repeated = [dict(pending[0]) for _ in range(400)]
        return attach_rows(directory, sport, pending + repeated, *args, **kw)
    monkeypatch.setattr(mr, "attach", large)
    monkeypatch.setattr(mr, "_pp_tail", lambda ordered: (ordered, {"hint"}))
    doc = attach(db, [dict(o, observed_at=wire.iso(now.timestamp()-1)) for o in offers], now=now, seconds=seconds)
    assert calls[0] == ("full_game", "goals") and calls[-1] == ("full_game", "assists")
    assert doc["counts"].get("nhl_pp_1p_sent_logs", 0) == expected
    assert doc["counts"]["nhl_pp_detail_reads"] == 0
    assert logs(rows(doc, now))[0] == logs(old)[0]

def _packed(db):
    """Real 405-offer queue on two pinned, synthetic stores."""
    _, roster = mr.discover.load()
    boxes, facts = details()
    box = next(b for b in boxes if b["player_id"] == roster[0]["id"])
    fact = next(b for b in facts if b["player_id"] == roster[0]["id"])
    offers, added, records = [], [], []
    for i in range(81):
        pid = "nhl:nhl:" + str(4000 + i)
        player = "Roster Player" + chr(65 + i // 26) + chr(65 + i % 26)
        roster.append(dict(roster[0], id=pid, name=player))
        b = dict(box, player_id=pid)
        added.append(b)
        records.append(dict(fact, player_id=pid, context=dict(fact["context"], base=splits.binding(b))))
        group = [offer("goals", scope="full_game", label="Goals")]
        group.extend(offer(k) for k in nhl_period.LABELS)
        offers.extend(dict(o, player_id="nhl:prizepicks:" + str(3000 + i), player=player,
                           offer_id=str(9900 + i * 10 + j)) for j, o in enumerate(group))
    store.append(db / "history.db", added)
    store.append(db / "splits" / "history.db", records)
    return offers


@pytest.mark.parametrize("case", ["normal", "delay", "off", "no_room", "partial", "timeout", "old", "pin", "changed"])
def test_delayed_prices_only_finish_pinned_proofs_inside_the_worker_budget(db, monkeypatch, clock, case):
    from sports.new_sports import nhl_sources, price_options
    from sports.tests.test_nhl_pp_facts_1227 import blocked

    monkeypatch.setattr(price_options, "time", mr.time)
    monkeypatch.setattr(nhl_pp_keep, "time", mr.time)
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "1")
    monkeypatch.setenv("SPORTS_NHL_PP_FINISH_1229", "0" if case == "off" else "1")
    offers = _packed(db)
    before = attach(db, offers)
    assert before["counts"]["nhl_pp_facts_kept"] == len(offers) == 405
    # The first pass has finished. Let price preparation consume 2.4s
    # and verification the final 600ms. No cold lookup may run after that.
    extra, load, lookup = wire.extra, nhl_pp_keep.Kept._load, nhl_pp_keep.Kept.lookup
    def prepare(*args):
        if case != "normal" and not clock[0]:
            clock[0] = 2.4
        return extra(*args)
    def loaded(self):
        load(self)
        if case == "pin":
            self.pinned = self.pinned[0], lambda: False
        if case != "normal":
            clock[0] += 1.85 if case == "timeout" else .61
    def read(self, *args):
        games = lookup(self, *args)
        if case == "partial":
            clock[0] += .01
        return games
    monkeypatch.setattr(wire, "extra", prepare)
    monkeypatch.setattr(nhl_pp_keep.Kept, "_load", loaded)
    monkeypatch.setattr(nhl_pp_keep.Kept, "lookup", read)
    monkeypatch.setattr(nhl_sources.Window, "single", blocked)
    now = NOW + timedelta(seconds=nhl_pp_keep.LIFE if case == "old" else 90)
    if case == "changed":
        # Identical prices but a different official ID on the first five.
        # A changed revision and a new market must not buy a cold read.
        mr.discover.load()[1][1]["id"] = "nhl:nhl:9090"
        offers[6]["revision"] = "b" * 64
        offers.append(dict(offers[10], label="Assists", stat="assists", offer_id="8010"))
    seconds = {"no_room": 6, "partial": 6.25}.get(case, 9)
    fresh = [dict(o, observed_at=wire.iso(now.timestamp() - 1)) for o in offers]
    doc = attach(db, fresh, now=now, seconds=seconds)
    counts = doc["counts"]
    assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 0
    assert counts["nhl_pp_sent_logs"] == counts["nhl_pp_fact_hits"]
    assert "_nhl_pp_finish_at" not in counts
    if case == "partial":
        assert counts["nhl_pp_finish_ms"] == 250
        assert 22 <= counts["nhl_pp_sent_logs"] <= 25
        assert seconds - 3 <= clock[0] < seconds - 3 + .011
        return
    if case not in ("delay", "changed", "normal"):
        assert counts["nhl_pp_sent_logs"] == 0 and "nhl_pp_finish_ms" not in counts
        return
    assert counts.get("nhl_pp_finish_ms", 0) == (0 if case == "normal" else 1250)
    current = rows(doc, now)
    expected = logs(rows(before))
    if case == "changed":
        expected[:5], expected[6] = [None] * 5, None
        expected.append(None)
    assert logs(current) == expected
    assert counts["nhl_pp_1p_sent_logs"] == (319 if case == "changed" else 324)
    assert all("forecast" not in r and "units" not in r for r in current)
    block = doc["research_prices"][wire.PP]
    first = block["other"][11]
    expiry = now.timestamp() + wire.ANALYSIS_LIFE
    assert "research_log" in extra("nhl", block["seen"], first, expiry - 1)[0]
    assert "research_log" not in extra("nhl", block["seen"], first, expiry)[0]
    assert not extra("nhl", block["seen"], first, wire.ts(block["seen"]) + wire.LIFE)
