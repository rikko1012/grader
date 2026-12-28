"""A short PP turn can recheck saved periods without displacing regular logs or reading a single box early."""
from datetime import timedelta

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member_research as mr, nhl_pp_keep
from sports.tests.test_nhl_pp_facts_1227 import db, publish
from sports.tests.test_nhl_pp_keep_1227 import clock, logs
from sports.tests.test_pp_nhl_period_research_1226 import NOW, offer, attach, rows


@pytest.mark.parametrize("seconds,enabled,binding,expected", [
    (1, "1", True, 4), (3, "1", True, 0), (1, "0", True, 0), (1, "1", False, 0)])
def test_period_checks_only_before_a_slow_cold_read(db, monkeypatch, clock, seconds, enabled, binding, expected):
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "1")
    monkeypatch.setenv("SPORTS_NHL_PP_READY_1228", enabled)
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
