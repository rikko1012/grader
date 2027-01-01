"""The seal limits entry. Verification and publication share one bounded window."""
import json
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import nhl_pp_columns as columns, nhl_pp_turns as turns, price_options, splits
from sports.tests.test_nhl_pp_interrupted_columns_1231 import replay  # noqa: F401
from sports.tests.test_nhl_pp_middle_1230 import board as middle  # noqa: F401
from sports.tests.test_nhl_pp_turns_1230 import board, clock, db  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import NOW, QUOTED, item, offer


def batch_case(monkeypatch, mode, *, stall=None, mixed=None, entry=None, lose_pin=False, legacy=False):
    """In-memory frames. The resolver and pin callbacks stand in for the two live files."""
    import history_point

    ordinary = mode == "ordinary"
    at, now = NOW.isoformat(), int(NOW.timestamp())
    stop, seal = (3., 3.) if ordinary else (4.25, 3.55)
    tick = [seal - .1 if entry is None else entry]
    refs, rows, proofs, lines, ready = [], [], {}, {}, {}
    waited = SimpleNamespace(at=now, last={}, had=set())
    for i in range(202):
        # Earlier rows have waited longer, but only the last two start
        # within an hour. The last one is outside the eligible prefix.
        start = wire.iso(now + turns.SOON + 200 - i)
        full = ordinary or (mixed is not None and i == 200)
        o = offer(offer_id=str(i+1), player_id=f"nhl:prizepicks:{9000+i}", player=f"Skater {i}",
                  event_id=f"nhl:prizepicks:{3000+i}", start=start,
                  scope="full_game" if full else "first_period")
        entry = item(o)
        key = wire.digest([entry[0], entry[1][1]])
        proof = dict(sport="nhl", source="nhl", resolved=True, checked_at=at, team_id=1, opponent_id=2, role="D",
                     source_start=start, event_id=f"nhl:nhl:{4000+i}", player_id=f"nhl:nhl:{8000+i}",
                     proof=dict(provider_event_id=o["event_id"], provider_player_id=o["player_id"],
                                player_observed_at=QUOTED, event_observed_at=QUOTED))
        basis = ("event_id", "player_id", "role", "team_id", "opponent_id", "source_start")
        binding = wire.digest([proof[k] for k in basis])
        detail = not full or bool(splits.supported("nhl", o))
        lines[i] = json.dumps([binding, proof["player_id"], None, None,
                               [["nhl:nhl:555", wire.iso(now - 86400), 2]], {key:[detail,[1]]}])
        proofs[o["offer_id"]] = proof
        ready[key] = (None, i)
        waited.last[key[:16]] = now - (900 if i < 200 else 0)
        refs.append(entry)
        rows.append(dict(offer=o, _ladder_key=key, price_ladder_only=not full))
        if full and mixed == "locked":
            rows[-1]["source_lock"] = at
        if full and mixed == "stale":
            proof["checked_at"] = QUOTED
    calls, computed, encoded = [], [], []
    current = columns._current

    def resolve(o, *args, **kwargs):
        calls.append((o["offer_id"], tick[0]))
        tick[0] += .61 if stall == "resolve" else .004
        return proofs[o["offer_id"]]

    def checked(*args):
        computed.append(tick[0])
        return current(*args)

    def estimate(*args, **kwargs):
        tick[0] += .11
        return None

    def size(value):
        encoded.append(tick[0])
        return price_options._size(value)

    monkeypatch.setattr(columns.identity, "resolve", resolve)
    monkeypatch.setattr(columns, "_current", checked)
    if stall == "estimate":
        monkeypatch.setattr(history_point, "estimate", estimate)
    reader = SimpleNamespace(at=at, seen=wire.ts(QUOTED), ready=ready, lines=lines, group_periods=True,
                             hits=399 if mixed == "cold" else 977, first=0,
                             periods_only=mode in ("interrupted", "early_full"), early_full=mode=="early_full",
                             late_left={"interrupted":400, "early_full":280}.get(mode))
    args = (reader, [lambda:True, lambda: not (lose_pin and encoded)], waited, {}, [], [], {})
    eligible = set(map(id, rows[:-1])) if mode in ("ordinary", "interrupted") else None
    result = columns.batch(args, refs, rows, QUOTED, at, stop, lambda: tick[0], size,
                           ordinary=ordinary, eligible=eligible, seal_until=None if legacy else seal)
    return result, calls, computed, encoded, waited.had, tick[0]


@pytest.mark.parametrize("mode", ["interrupted", "early_full", "no_finish"])
def test_each_admitted_finish_charges_one_window_and_prioritizes_the_soon_game(monkeypatch, mode):
    result, calls, computed, encoded, had, tick = batch_case(monkeypatch, mode)
    assert len(result) == len(had) == 146
    assert calls[0][0] == "201" and result[0][3]["offer"]["offer_id"] == "201"
    assert calls[0][1] < 3.55 and all(t < 4.05-.015 for _, t in calls)
    assert max(computed + encoded) < 4.05-.015 and 3.55 < tick < 4.05
    if mode == "interrupted":
        assert "202" not in {key for key, _ in calls}


@pytest.mark.parametrize("mixed", ["verified", "locked", "stale", "cold"])
def test_mixed_turn_never_publishes_a_locked_or_stale_full_game(monkeypatch, mixed):
    result, calls, computed, encoded, had, tick = batch_case(monkeypatch, "early_full", mixed=mixed)
    assert len(result) == len(had) == (145 if mixed == "stale" else 146)
    assert 3.55 < tick < 4.05 and max(computed + encoded) < 4.05 - .015
    assert all(t < 4.05 - .015 for _, t in calls)
    if mixed in ("verified", "cold"):
        assert result[0][3]["offer"]["scope"] == "full_game"
    else:
        assert all(r[3]["offer"]["scope"] == "first_period" for r in result)
        assert ("201" in {key for key, _ in calls}) == (mixed == "stale")


@pytest.mark.parametrize("entry", [3.55, 3.551])
def test_expired_entry_never_starts_a_column(monkeypatch, entry):
    result, calls, computed, encoded, had, tick = batch_case(monkeypatch, "no_finish", entry=entry)
    assert not (result or calls or computed or encoded or had) and tick == entry


def test_a_late_pin_loss_discards_the_entire_verified_prefix(monkeypatch):
    result, calls, computed, encoded, had, tick = batch_case(monkeypatch, "no_finish", entry=3.549, lose_pin=True)
    assert calls and computed and encoded and not result and not had
    assert max(computed + encoded) < 3.549 + .585 and 3.55 < tick <= 3.549 + .600


def test_legacy_column_order_keeps_longest_wait_first(monkeypatch):
    result, calls, _, _, had, tick = batch_case(monkeypatch, "no_finish", legacy=True)
    assert calls[0][0] == "1" and len(result) == len(had) == 146
    assert [r[3]["offer"]["offer_id"] for r in result] == [str(i) for i in range(1, 147)]
    assert tick < 4.05


@pytest.mark.parametrize("stall", ["resolve", "estimate"])
def test_pause_cannot_start_the_next_step_or_count_a_turn(monkeypatch, stall):
    result, calls, computed, encoded, had, _ = batch_case(
        monkeypatch, "ordinary" if stall == "estimate" else "interrupted", stall=stall)
    assert len(calls) == 1 and not result and not had and not encoded
    assert len(computed) == int(stall == "estimate")


def test_real_interrupted_period_finish_charges_the_first_stall_once(replay, clock, monkeypatch):
    original = columns._current
    complete = replay("fast")[0]
    for delay, pause, expected in ((.004, 0., 146), (.001, .140, 285), (.004, .460, 31), (.004, .61, 0)):
        starts = []
        def slow(*args):
            starts.append(clock[0])
            clock[0] += delay + (pause if len(starts) == 1 else 0)
            return original(*args)

        with monkeypatch.context() as mp:
            mp.setattr(columns, "_current", slow)
            actual, counts, _ = replay()
        assert starts and starts[0] < 3.55 - .015
        assert max(starts) < min(starts[0] + .600 - .015, 4.25 - .075)
        assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 0
        added = counts.get("nhl_pp_column_logs", 0)
        assert added == expected and counts["nhl_pp_1p_sent_logs"] == 192 + added
        assert counts["nhl_pp_sent_logs"] == 1254 + added
        for got, want in zip(actual["other"], complete["other"], strict=True):
            assert got[:2] == want[:2] and (not got[2] or got == want)
        if not expected:
            assert len(starts) == 1 and not added
        else:
            assert clock[0] <= min(starts[0] + .600, 4.25)


def test_rejected_short_prefix_resumes_regular_turn_only_before_cutoff(middle, clock, monkeypatch):
    run, _, _ = middle
    prefix, turn = columns.prefix, turns.Turns.turn
    for suspend in (False, True):
        rejected, resumed = [], []

        def short(ordered, offset, reader, tail):
            # The first cold line leaves only 199 consecutive warm prices.
            assert prefix(ordered, offset, reader, tail)
            blocked = dict(tail)
            blocked[id(ordered[offset + 199])] = True
            assert prefix(ordered, offset, reader, blocked) is None
            rejected.append(ordered[offset]["_ladder_key"])
            if suspend:
                clock[0] = 3.01

        def observe(self, row):
            if rejected:
                resumed.append(row["_ladder_key"])
            return turn(self, row)

        with monkeypatch.context() as mp:
            mp.setattr(columns, "prefix", short)
            mp.setattr(turns.Turns, "turn", observe)
            run(seconds=5, cut=543.5, cost=.005)
        assert len(rejected) == 1
        assert (not resumed) if suspend else resumed[:1] == rejected
