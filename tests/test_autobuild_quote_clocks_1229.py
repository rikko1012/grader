"""Freshness evidence belongs to the selected draft, never to a member or a dedup key."""
import json
from datetime import datetime, timedelta

import pytest

import autobuild_log as log
import slip_quality as sq
import workspace_api as api
from tests.test_audit1128_autobuild import _nba_snap, _Srv
from tests.test_autobuild_receipt_1215 import isolate, page, slip  # noqa: F401
from tests.test_autobuild_stages import _opts
from tests.test_grade_donor_clock_1228 import clock, offer  # noqa: F401
from tests.test_grade_every_1223 import body
from tests.test_lol_selection_cycle_1227 import sample  # noqa: F401
from tests.test_newer_selection_time_1227 import selection


def test_draft_clocks_survive_a_hot_pool_without_leaking_to_members(clock, monkeypatch, tmp_path):
    monkeypatch.setattr(api, "data_dir", lambda: tmp_path)
    path = tmp_path / log.NAME
    a, b = offer(clock, name="a", p=.74), offer(clock, name="b", p=.71)
    at = clock.at.timestamp()
    a["scout"]["donor_until"] = at + 15.25
    b["event"]["lock_utc"] = (clock.at + timedelta(seconds=sq.LEAD_S + 55)).isoformat()
    b["offer"]["seen_at"] = (clock.at - timedelta(seconds=2.5)).isoformat()
    snap = _nba_snap([(a, "one", True), (b, "two", True)])
    snap["body"] = body(a, b)
    monkeypatch.setattr(api, "_sport_snap", lambda *args: snap)
    opts = _opts(platform="underdog", entry_type="standard", count=1)
    status, fresh = api._generate(_Srv(), opts, log=False)
    assert status == 200 and not path.exists()
    cached = api._SLIP_POOL["nba"][2]
    assert len(cached) == 2
    build = sq.build

    def elapsed(*args, **kw):
        clock.at += timedelta(seconds=2.75)
        return build(*args, **kw)

    monkeypatch.setattr(sq, "build", elapsed)
    status, wire = api._generate(_Srv(), opts)
    assert status == 200 and api._SLIP_POOL["nba"][2] is cached
    assert json.loads(wire)["slips"] == json.loads(fresh)["slips"]
    assert b'"seen_at"' not in wire and b'"quote_until"' not in wire
    assert set(vars(wire)) == {"receipt"}
    row, = page(path)
    assert datetime.fromisoformat(row["at"]) == clock.at
    assert {l["row_id"]: (l["seen_at"], l["quote_until"]) for l in row["legs"]} == {
        "a-underdog": (at - 90, at + 15.25), "b-underdog": (at - 2.5, at + 55)}
    assert all(l.get("quote_until") != at + 55 for l in cached)
    assert api._generate(_Srv(), opts)[0] == 200 and len(page(path)) == 1


def test_snapshot_only_model_deadline_follows_the_approved_publication(clock, monkeypatch):
    import workspace_newsports as ns
    monkeypatch.setattr(ns, "_SNAP", {})
    leg, snap, row = selection(clock)
    leg.update(seen_at=row["offer"]["observed_at"], side="over")
    original = dict(leg)
    draft = dict(platform="underdog", entry_type="standard", legs=[leg])
    for n in (8, 19):
        end = clock.at + timedelta(seconds=n)
        row["join"]["forecast_confirmed_at"] = (end - timedelta(seconds=ns.FORECAST_MAX_AGE_S)).isoformat()
        deadlines = {}
        batch = api._gen_batch({"slips": []}, ("nhl",), {"nhl": snap},
                               selected_slips=[draft], audit_deadlines=deadlines)
        assert batch and deadlines[id(leg)] == batch.receipt[1] == end.timestamp()
        assert leg == original


def test_lol_forecast_cuts_off_even_a_just_checked_quote(sample):
    import math
    clock, row, _, _ = sample
    r = json.loads(row["rec"])
    r["offer"]["seen_at"] = row["checked"]
    leg = sq.make_leg(r, None)
    deadlines = {}
    batch = api._gen_batch({"slips": []}, ("lol",), {"lol": api._gen_slot("lol")},
                           selected_slips=[{"legs": [leg]}], audit_deadlines=deadlines)
    end = math.nextafter(clock.at.timestamp() + 1, math.inf)
    assert batch and deadlines[id(leg)] == batch.receipt[1] == end
    assert log.quote_proof(dict(leg, quote_until=end)) == {"seen_at": clock.at.timestamp(), "quote_until": end}


def test_new_receipt_does_not_rewrite_history_or_change_a_decision(tmp_path):
    old, current = tmp_path / "old", tmp_path / "current"
    a = slip(seen_at="2026-12-10T16:00:00+02:00", quote_until=1796911290)
    b = slip(seen_at="2026-12-10T14:00:01Z", quote_until=1796911291)
    assert log.record(old, "a", {}, [slip()]) == 1
    original = old.read_bytes()
    assert log.record(old, "b", {}, [a]) == 0 and old.read_bytes() == original
    assert not any("seen_at" in l or "quote_until" in l for l in page(old)[0]["legs"])
    assert log.record(current, "a", {}, [a, b]) == 1
    log._SEEN.clear()
    log._SEEDED.clear()
    assert log.record(current, "b", {}, [b]) == 0
    audit, = page(current)
    assert audit["id"] == page(old)[0]["id"]
    assert audit["legs"][0]["seen_at"] == datetime.fromisoformat(a["legs"][0]["seen_at"]).timestamp()
    assert audit["legs"][0]["quote_until"] == 1796911290


@pytest.mark.parametrize("bad", [None, False, 0, -1, float("nan"), float("inf"), 10**400, "invalid", {}])
@pytest.mark.parametrize("key", ["seen_at", "quote_until"])
def test_malformed_clock_never_becomes_proof_or_breaks_a_log(tmp_path, key, bad):
    draft = slip(seen_at=1700000000., quote_until=1700000030.)
    draft["legs"][0][key] = bad
    path = tmp_path / "log"
    assert log.record(path, "a", {}, [draft]) == 1
    l = json.loads(path.read_bytes())["legs"][0]
    assert "seen_at" not in l and "quote_until" not in l
    assert not log.quote_proof(dict(seen_at=1700000000., quote_until=1700000000.))
