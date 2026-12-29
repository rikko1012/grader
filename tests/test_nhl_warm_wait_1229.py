"""The optional warmer must not repeat or rewind a verified NHL reader's publication."""
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import time

import pytest

import league_ready as lr


@pytest.fixture
def race(monkeypatch):
    clock = [1_800_000_000.]
    monkeypatch.setattr(lr, "time", SimpleNamespace(time=lambda: clock[0], monotonic=time.monotonic))
    monkeypatch.setattr(lr.membudget, "optional_room", lambda: True)
    monkeypatch.setattr(lr.background_turn, "discovery_deferred", lambda: False)
    monkeypatch.setattr(lr, "_READY", {})
    monkeypatch.setattr(lr, "_DUE", set())
    monkeypatch.setattr(lr, "STATS", dict(lr.STATS))
    monkeypatch.setattr(lr.wr, "ONE", threading.Lock())

    def run(*, sport="nhl", same=False, change=None):
        t = clock[0]
        old = dict(body=b"old", at=t, built_at=t, hold_rev=1)
        snap = dict(old, at=t + 1, built_at=t + 1, price_due=t + 90, history_until=t + 60)
        if not same:
            snap.update(body=b"new", hold_rev=2)
        e = dict(at=t + 1.5, snap_at=snap["at"], src=hash(snap["body"]), hold_rev=snap["hold_rev"],
                 same=(1,), have={"ud"}, prices=(1,), hard=t + 60, until=t + 60, proof_until=t + 60)
        shared = dict(slot=snap, sources=(e["same"], e["have"], e["prices"]))
        seen = threading.Event()
        reads, builds, previews = [], [], []
        monkeypatch.setattr(lr, "_slot", lambda s: shared["slot"])

        def sources(s, now):
            if shared.get("supersede"):
                shared["slot"] = dict(snap, hold_rev=3, body=b"third")
            return shared["sources"]

        monkeypatch.setattr(lr, "_sources", sources)
        monkeypatch.setattr(lr, "_first_page", lambda srv, s, b, doc, src, end: previews.append((doc, end)))

        def snapshot(srv, s):
            reads.append(s)
            seen.set()
            return old

        def make(srv, s):
            builds.append(s)
            return None, None  # Fail closed if the replacement needs a real rebuild.

        lr._DUE.add(sport)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with lr.wr.ONE:
                job = pool.submit(lr.refresh, None, sport, make, snapshot)
                assert seen.wait(2)
                with lr._LOCKS[sport]:
                    clock[0] = t + 2
                    lr._READY[sport] = e  # A foreground request finishes before the warmer acquires ONE.
                    if change:
                        change(shared, e, clock)
                    before = dict(e)
            result = job.result(2)
        assert reads == [sport]
        assert lr._READY[sport] is e and e == before
        return result, builds, previews, snap, e

    return run


@pytest.mark.parametrize("same", [False, True])
def test_covered_replacement_skips_a_second_build_without_rewinding_any_clock(race, same):
    result, builds, previews, current, e = race(same=same)
    assert result and not builds
    assert len(previews) == 1 and previews[0][0] is current and previews[0][1] == e["hard"]
    assert "nhl" not in lr._DUE


@pytest.mark.parametrize("same", [False, True])
@pytest.mark.parametrize("case", [
    "missing", "different_body", "newer_publication", "hold", "future_clock",
    "switch", "withdrawal", "added_source", "new_prices", "late", "price_due",
    "history_due", "grade_proof", "row_end", "service_deadline", "near_expiry", "superseded",
])
def test_stale_warmer_never_certifies_a_mismatched_or_due_answer(race, case, same):
    def change(shared, e, clock):
        cur, now = shared["slot"], clock[0]
        if case == "missing":
            shared["slot"] = None
        elif case == "different_body":
            cur["body"] = b"third"
        elif case == "newer_publication":
            cur["at"] = now
        elif case == "hold":
            cur["hold_rev"] += 1
        elif case == "future_clock":
            e["at"] = now + .1
        elif case == "switch":
            shared["sources"] = ((2,), e["have"], e["prices"])
        elif case in ("withdrawal", "added_source"):
            shared["sources"] = (e["same"], set() if case == "withdrawal" else {"ud", "pp"}, e["prices"])
        elif case == "new_prices":
            shared["sources"] = (e["same"], e["have"], (2,))
        elif case == "late":
            clock[0] = cur["at"] + lr.WARM_S
        elif case == "price_due":
            cur["price_due"] = now
        elif case == "history_due":
            cur["history_until"] = now
        elif case == "grade_proof":
            e["proof_until"] = now
        elif case == "row_end":
            e["until"] = now
        elif case == "service_deadline":
            cur["built_at"] = now - 180
        elif case == "near_expiry":
            e["until"] = now + lr.wr.LEAD_S
        elif case == "superseded":
            shared["supersede"] = True

    result, builds, previews, _, _ = race(change=change, same=same)
    assert result is False and builds == ["nhl"] and not previews


def test_non_hockey_replacement_keeps_ordinary_refresh(race):
    result, builds, previews, _, _ = race(sport="cbb")
    assert result is False and builds == ["cbb"] and not previews
