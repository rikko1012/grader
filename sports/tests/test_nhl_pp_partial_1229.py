"""A late skater must not invalidate everybody else's verified game logs."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member_research, nhl_pp_keep as keep
from sports.tests.test_nhl_pp_facts_1227 import db, publish  # noqa: F401
from sports.tests.test_nhl_pp_keep_1227 import box_correction, clock, logs, reread, split_correction, sql
from sports.tests.test_pp_nhl_period_research_1226 import NOW, attach, offer, rows


@pytest.fixture(autouse=True)
def enabled(monkeypatch, clock):
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "1")
    monkeypatch.setattr(keep, "time", SimpleNamespace(monotonic=lambda: clock[0]))


def pair(db, seconds):
    now = NOW + timedelta(seconds=seconds)
    offers = []
    for i, name in enumerate(("Fixture Player", "Second Fixture")):
        args = dict(player_id=f"nhl:prizepicks:{423+i}", player=name, observed_at=wire.iso(now.timestamp() - 1))
        offers.append(offer("goals", scope="full_game", label="Goals", offer_id=str(8000+i), **args))
        offers.append(offer("shots_on_goal", offer_id=str(8100+i), **args))
    doc = attach(db, offers, now=now)
    return doc["counts"], rows(doc, now)


def limited(db, monkeypatch, clock):
    """A coverage write sends two skaters through a comparison budget big enough for one."""
    _, players = member_research.discover.load()
    players.append(dict(players[0], id="nhl:nhl:3", name="Second Fixture"))
    _, old = pair(db, 0)
    assert len(old) == 4 and all(logs(old))
    reread(db)
    added, lookup, compared = keep.Source.added, keep.Kept.lookup, []

    def compare(self, pid, mark):
        result = added(self, pid, mark)
        compared.append(pid)
        clock[0] += 1.6
        return result

    def read(self, row, *args):
        result = lookup(self, row, *args)
        if self.spare and row["offer"]["scope"] == "first_period":
            clock[0] += 3  # the remaining lines won't reach the ordinary reader
        return result

    monkeypatch.setattr(keep.Source, "added", compare)
    monkeypatch.setattr(keep.Kept, "lookup", read)
    counts, short = pair(db, 60)
    assert counts["nhl_pp_fact_hits"] == 2 and counts["nhl_pp_facts_waiting"] == 2
    assert counts["nhl_pp_facts_carried"] == 2 and len(compared) == 1
    assert logs(short)[:2] == logs(old)[:2] and not any(logs(short)[2:])
    assert all("link" not in r for r in short[2:])
    return old, compared


def test_next_turn_only_compares_the_deferred_skater(db, monkeypatch, clock):
    old, compared = limited(db, monkeypatch, clock)
    counts, current = pair(db, 120)
    assert counts["nhl_pp_fact_hits"] == 4 and counts["nhl_pp_facts_waiting"] == 0
    assert counts["nhl_pp_1p_fact_hits"] == 2 and not counts.get("nhl_pp_box_reads")
    assert not counts.get("nhl_pp_detail_reads") and logs(current) == logs(old)
    assert [r["link"] for r in current] == [r["link"] for r in old]
    for row in current[1::2]:
        checked = wire.iso(NOW.timestamp() + 120)
        assert nhl_period.checked(row["offer"], row["research_log"], checked)
        assert row["period_until"] == wire.ts(checked) + wire.ANALYSIS_LIFE
    assert len(set(compared)) == 2


def test_new_write_cannot_reuse_prior_comparison(db, monkeypatch, clock):
    old, _ = limited(db, monkeypatch, clock)
    box_correction(db)
    counts, current = pair(db, 120)
    assert counts["nhl_pp_facts_waiting"] == 2
    assert all("link" not in r for r in current[:2]) and not any(logs(current)[:2])
    assert logs(current)[2:] == logs(old)[2:]


def test_fresh_read_cannot_push_deferred_skater_past_the_unchecked_prefix(db, monkeypatch, clock):
    _, players = member_research.discover.load()
    players.append(dict(players[0], id="nhl:nhl:3", name="Second Fixture"))
    _, old = pair(db, 0)
    sql(db / "history.db", ("DELETE FROM observations WHERE player=?", ("nhl:nhl:3",)))
    load, lookup = keep.Kept._load, keep.Kept.lookup

    def slow(self):
        clock[0] += 1.6
        load(self)

    def read(self, *args):
        clock[0] += 3
        return lookup(self, *args)

    with monkeypatch.context() as m:
        m.setattr(keep.Kept, "_load", slow)
        m.setattr(keep.Kept, "lookup", read)
        counts, short = pair(db, 60)
    assert counts["nhl_pp_facts_waiting"] == 4 and counts["nhl_pp_facts_carried"] == 2
    assert logs(short)[0] == logs(old)[0] and not any(logs(short)[1:])
    _, current = pair(db, 120)
    assert logs(current)[:2] == logs(old)[:2] and not any(logs(current)[2:])
    assert all("link" not in row for row in current[2:])


@pytest.mark.parametrize("fault", ["ambiguous", "role", "team", "expired"])
def test_verified_suffix_still_needs_live_proof(db, monkeypatch, clock, fault):
    old, _ = limited(db, monkeypatch, clock)
    _, players = member_research.discover.load()
    if fault == "ambiguous":
        players.append(dict(players[0], id="nhl:nhl:57"))
    elif fault == "role":
        players[0]["role"] = "C"
    elif fault == "team":
        players[0]["team_id"] = 2
    counts, current = pair(db, 60 + keep.LIFE if fault == "expired" else 120)
    if fault == "expired":
        # A new read can still produce the same games. The expired cache contributed none.
        assert not counts.get("nhl_pp_fact_hits") and logs(current) == logs(old)
    else:
        # A new full-game goals read can cover another skater position. Periods require the exact role.
        assert counts["nhl_pp_fact_hits"] == 2
        assert not logs(current)[1] and "link" not in current[1]
        if fault != "role":
            assert not logs(current)[0] and "link" not in current[0]
        assert logs(current)[2:] == logs(old)[2:]


def test_slow_split_check_does_not_displace_unchanged_box(db, monkeypatch, clock):
    _, old = publish(db)
    split_correction(db)
    load, lookup = keep.Kept._load, keep.Kept.lookup

    def slow(self):
        clock[0] += 1.6
        load(self)

    def read(self, *args):
        clock[0] += 3
        return lookup(self, *args)

    with monkeypatch.context() as m:
        m.setattr(keep.Kept, "_load", slow)
        m.setattr(keep.Kept, "lookup", read)
        doc, current = publish(db, 100)
    assert doc["counts"]["nhl_pp_fact_hits"] == 1 and doc["counts"]["nhl_pp_facts_waiting"] == 4
    assert current[0]["link"] == old[0]["link"] and logs(current)[:1] == logs(old)[:1]
    assert not any(logs(current)[1:]) and not any("link" in row for row in current[1:])
    fresh, corrected = publish(db, 200)
    assert fresh["counts"]["nhl_pp_1p_fact_hits"] == 0 and logs(corrected) != logs(old)
