"""A slow cold lookup should not lose verified period logs. Fixed local clocks, real pinned files."""
from datetime import timedelta
from functools import wraps
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member_research as mr, nhl_pp_keep, nhl_pp_facts, price_options
from sports.tests.test_nhl_pp_facts_1227 import db  # noqa: F401
from sports.tests.test_nhl_pp_ready_1228 import _packed
from sports.tests.test_pp_nhl_period_research_1226 import NOW, attach, rows

FLAG = "SPORTS_NHL_PP_SAVED_TAIL_1229"


@pytest.mark.parametrize("case", ["stall", "complete", "unpin", "player", "revision", "expire",
                                  "cpu", "no_seal", "no_room", "missing_pin"])
def test_only_ready_periods_can_use_unspent_companion_time(db, monkeypatch, case):
    monkeypatch.setenv("SPORTS_NHL_PP_TURNS_1230", "0")      # the later order needs no allowance: every saved period goes first
    offers = _packed(db)
    seed = attach(db, offers)
    assert seed["counts"]["nhl_pp_facts_kept"] == 405
    path = db / nhl_pp_facts.NAME
    prev = path.read_bytes()
    at = NOW + timedelta(seconds=60)
    seen = wire.iso(at.timestamp() - 1)
    # A regular new full-game market after the 405 unchanged offers.
    offers.append(dict(offers[0], stat="power_play_points", label="Power Play Points", offer_id="8080"))
    offers = [dict(o, observed_at=seen) for o in offers]
    initial, lookup = mr._attach, nhl_pp_keep.Kept.lookup

    def exercise(enabled):
        tick, cpu, visits, previews = [0.], [0.], [], []
        path.write_bytes(prev)

        def timed(self, row, proof, detail, warm):
            if row["offer"]["scope"] == "first_period":
                charge = .000625 if case == "cpu" else .00012
                tick[0] += charge
                cpu[0] += charge
            if warm == "reserve":
                previews.append(row["row_id"])
                if case == "player":
                    proof = dict(proof, player_id="nhl:nhl:999")
                if case == "revision":
                    row = dict(row, _ladder_key="other")
                if case == "missing_pin":
                    self.pinned = self.pinned[0], lambda: False
            result = lookup(self, row, proof, detail, warm)
            if case == "unpin" and previews and not warm:
                self.pinned = self.pinned[0], lambda: False
            return result

        def observed(directory, sport, pending, analysis, room, seconds, history, *extra):
            # Price preparation consumed part of the same three seconds.
            tick[0] = 2.10

            @wraps(history)
            def trace(path, league, pid, limit, **kw):
                visits.append((path, league, pid, limit, kw))
                result = history(path, league, pid, limit, **kw)
                if case != "complete":
                    tick[0] = 3.55 if case == "expire" else 3.41
                return result
            return initial(directory, sport, pending, analysis, room, seconds-2.10, trace, *extra)

        with monkeypatch.context() as m:
            m.setenv(FLAG, str(int(enabled)))
            m.setenv("SPORTS_NHL_PP_FINISH_1229", "1")
            m.setenv("SPORTS_NHL_PP_SEAL_1229", "0" if case=="no_seal" else "1")
            clock = SimpleNamespace(monotonic=lambda: tick[0])
            for module in (mr, nhl_pp_keep, price_options):
                m.setattr(module, "time", clock)
            m.setattr(mr, "process_time", lambda: cpu[0])
            m.setattr(nhl_pp_keep.Kept, "lookup", timed)
            m.setattr(mr, "_attach", observed)
            doc = attach(db, offers, now=at, seconds=6. if case=="no_room" else 8.)
        assert len(previews) == len(set(previews)) <= 64
        return doc, visits, previews

    old, old_reads, _ = exercise(False)
    new, new_reads, previews = exercise(True)
    assert old_reads == new_reads and new_reads
    assert len(new["research_prices"][wire.PP]["other"]) == 406
    assert len(price_options._encode(new["research_prices"])) < wire.MAX_WIRE
    for x, y in zip(old["research_prices"][wire.PP]["other"], new["research_prices"][wire.PP]["other"], strict=True):
        assert x[:2] == y[:2] and (not x[2] or x[2] == y[2])
        if x[2] != y[2]:
            assert y[2][3]["scope"] == "first_period"
            assert not wire.extra("nhl", seen, y, at.timestamp()+wire.ANALYSIS_LIFE)[0].get("research_log")
    for row in rows(new, at):
        assert not {"forecast", "policy", "units"} & set(row)
        if row["offer"]["scope"] == "first_period" and row.get("research_log"):
            assert nhl_period.checked(row["offer"], row["research_log"], at.isoformat())
    if case == "stall":
        assert old["counts"]["nhl_pp_1p_sent_logs"] == 64
        assert new["counts"]["nhl_pp_1p_sent_logs"] == 128
        assert new["counts"]["nhl_pp_1p_finish_logs"] == 64
    else:
        assert new["research_prices"] == old["research_prices"]
        if case in ("player", "revision", "unpin", "missing_pin", "expire"):
            assert previews
        if case in ("cpu", "no_seal", "no_room"):
            assert not previews


def test_reserve_lookup_cannot_cross_ordinary_deadline(monkeypatch):
    slot = object.__new__(nhl_pp_keep.Kept)
    slot.read_until = 3.
    monkeypatch.setattr(nhl_pp_keep, "time", SimpleNamespace(monotonic=lambda: 3.))
    monkeypatch.setattr(nhl_pp_facts.Facts, "lookup", lambda *a, **kw: pytest.fail("expired lookup"))
    row = {"offer": {"scope":"first_period"}}
    assert slot.lookup(row, {}, True, "reserve") is None
