"""The pre-cutover index is a pointer only. Exercise both primary keys and the live score proof."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import sqlite3
import sys
from types import SimpleNamespace

import pytest

import cs2_peer_legacy as legacy
import research_cs2 as R
import research_focus as focus


NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)
START = "2026-11-17T11:00:00.000+00:00"
LOG = "2026-11-16T17:05:08+00:00"
SLUG = "inner-circle-esports-vs-betclic-apogee-esports-17-11-2026"
KEY = ("2400283", "ex1st")
FIELDS = ("id player_id player team opponent match_slug match_start logged_at book prop scope line "
          "line_type lambda actual status on_board result actual_maps market_id").split()


def insert(db, table, row):
    db.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values()))


@pytest.fixture
def case(tmp_path, monkeypatch):
    path = tmp_path / "archive #1.db"
    index = tmp_path / "pointers.json"
    monkeypatch.setenv("SCOUT_CS2_LEGACY_1231", "1")
    monkeypatch.setattr(legacy, "PATH", index)
    monkeypatch.setitem(sys.modules, "picklog", SimpleNamespace(DB=path))
    monkeypatch.setitem(sys.modules, "cs2_roles", SimpleNamespace(card_role=lambda *a, **kw: None))
    legacy.index.cache_clear()
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE picks(id INTEGER PRIMARY KEY, player_id INTEGER, player TEXT, team TEXT, opponent TEXT,
                match_slug TEXT, match_start TEXT, logged_at TEXT, book TEXT, prop TEXT, scope TEXT, line REAL,
                line_type TEXT, lambda REAL, actual REAL, status TEXT, on_board INTEGER, result TEXT,
                actual_maps TEXT, market_id TEXT, test INTEGER);
            CREATE TABLE forecasts(id INTEGER PRIMARY KEY, pick_id INTEGER, kind TEXT, logged_at TEXT,
                match_start TEXT, line REAL, lambda REAL);
            CREATE INDEX forecasts_pick ON forecasts(pick_id,id);
        """)

    # Two-map Ex1st series. The provider and official player IDs intentionally differ.
    p = dict(id=30209, player_id=33655, player="Ex1st", team="Betclic", opponent="Inner Circle",
             match_slug=SLUG, match_start=START, logged_at=LOG, book="underdog", prop="hs", scope="12",
             line=16.5, line_type="standard", actual=9., status="settled", on_board=1, test=2,
             actual_maps='["de_nuke","de_mirage"]', market_id="market-30209")
    p["lambda"] = 15.77
    schedule = dict(original=START, start_lo=START, start_hi=START, relisted=[], decision="grade",
                    original_from="underdog listing at the first forecast", rule_verified=True,
                    source="BO3.gg match start_date")
    proof = dict(rounds=[18, 22], won=[False, False], per_map=[[6, 3], [11, 6]], schedule=schedule)
    e = dict(proof, source="hltv", identity="canonical match", hltv_match=2400283, maps_used=[1, 2],
             hltv_checked=True, hltv_total=9, bo3_detail=dict(deepcopy(proof), source="bo3"))
    v = dict(id=2400283, player_id=20960, player="ex1st", team="Betclic", team_id=12916,
             date="2026-11-17", won=0, lost=2,
             maps=[[1, "nuke", 6, 15, None, 3, 5, 13], [2, "mirage", 11, 18, None, 6, 9, 13]])
    x = dict(opp_name="Inner Circle", prop="hs", scope="12")
    data = dict(team_id=13117, series=[v])
    ref = [2400283, 20960, 12916, 13117, "hs", "12", 30209, 179012]

    def pin(rows):
        index.write_text(json.dumps(rows), encoding="utf8")
        legacy.index.cache_clear()

    def save(*, result=None, first=None):
        p["result"] = json.dumps(e) if result is None else result
        f = dict(id=179012, kind="first", pick_id=p["id"],
                 **{k: p[k] for k in ("logged_at", "match_start", "line", "lambda")})
        f.update(first or {})
        with closing(sqlite3.connect(path)) as db:
            insert(db, "picks", p)
            insert(db, "forecasts", f)
            db.commit()
        # Compute independently of the production stamp function.
        payload = json.dumps([ref, [p[k] for k in FIELDS]], separators=(",", ":"), allow_nan=False)
        pointer = [*ref, hashlib.sha256(payload.encode()).hexdigest()]
        pin([pointer])
        return pointer

    def read(*, now=NOW, deadline=1., clock=lambda: 0.):
        return legacy.restore(R, x, data, now, deadline, clock)

    yield SimpleNamespace(path=path, index=index, pin=pin, save=save, read=read, p=p, e=e,
                          v=v, x=x, data=data, ref=ref, schedule=schedule)
    legacy.index.cache_clear()


def test_real_lookup_uses_two_primary_keys_and_only_projects_a_copy(case, monkeypatch):
    case.save()
    before = deepcopy(case.data)
    plan = []
    connect = sqlite3.connect

    class Audit(sqlite3.Connection):
        def execute(self, sql, params=()):
            if "FROM target" in sql:
                assert super().execute("PRAGMA query_only").fetchone()[0] == 1
                plan.extend(r[3] for r in super().execute("EXPLAIN QUERY PLAN " + sql, params))
            return super().execute(sql, params)

    def audited(url, **kw):
        assert url.endswith("?mode=ro") and kw["uri"] and kw["timeout"] <= .05
        return connect(url, factory=Audit, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(legacy.sqlite3, "connect", audited)
        rows, pending = case.read()
    assert not pending and list(rows) == [KEY]
    assert sum("USING INTEGER PRIMARY KEY" in s for s in plan) == 2
    assert case.data == before
    assert rows[KEY]["player_id"] == 20960 and rows[KEY]["match_slug"] == "hltv-2400283"
    with closing(connect(case.path)) as db:
        assert db.execute("SELECT player_id,match_slug FROM picks").fetchall() == [(33655, SLUG)]
    raw = R.similar(case.x, case.data, {}, list(rows.values()))
    public = focus._public(raw, "cs2", "similar", {})["data"]["rows"]
    assert len(public) == 1
    r = public[0]
    assert (r["line"], r["projection"], r["value"], r["book"], r["at"]) == (16.5, 15.8, 9, "underdog", LOG)
    assert not {"id", "player_id", "team_id", "first_id", "result_json", "market_id", "match_slug"}.intersection(r)


def test_first_forecast_stays_public_on_member_open_but_not_when_private(case):
    case.save()
    with closing(sqlite3.connect(case.path)) as db:
        for test, board, visible in [(0, 1, True), (0, 0, False), (0, 2, False), (1, 1, False), (2, 2, False)]:
            db.execute("UPDATE picks SET test=?,on_board=?", (test, board))
            db.commit()
            rows, pending = case.read()
            assert bool(rows) is visible and not pending


@pytest.mark.parametrize("first", [
    {"id": 179013}, {"pick_id": 30208}, {"kind": "update"}, {"logged_at": START},
    {"match_start": LOG}, {"line": 16.}, {"lambda": 15.78},
])
def test_first_forecast_must_match_even_with_valid_pick_hash(case, first):
    case.save(first=first)
    assert case.read() == ({}, False)


@pytest.mark.parametrize("field,value", [
    ("player_id", 20960), ("player", "someone"), ("team", "Other"), ("opponent", "Other"),
    ("match_slug", "other-vs-other"), ("market_id", "other"), ("book", "prizepicks"),
    ("actual", 10.), ("status", "void"), ("result", "{}"), ("actual_maps", "[]"),
])
def test_fingerprint_rejects_changed_ledger(case, field, value):
    case.save()
    with closing(sqlite3.connect(case.path)) as db:
        db.execute(f"UPDATE picks SET {field}=?", (value,))
        db.commit()
    assert case.read() == ({}, False)


@pytest.mark.parametrize("field,value", [
    ("id", 2400284), ("player_id", 33655), ("player", "other"), ("team_id", 99999),
    ("team", "Betclic Academy"), ("date", "2026-11-16"), ("date", "2026-12-05"),
    ("team_id", None), ("team_id", True), ("player_id", 20960.0),
])
def test_wrong_or_ambiguous_live_identity(case, field, value):
    case.save()
    case.v[field] = value
    assert case.read() == ({}, False)


@pytest.mark.parametrize("change", ["opp_id", "opp_name", "scope", "prop", "nick", "pid", "same"])
def test_no_reuse_for_another_cohort_or_duplicate_player(case, change):
    case.save()
    if change == "opp_id":
        case.data["team_id"] = 99999
    elif change in ("scope", "prop", "opp_name"):
        case.x[change] = {"scope": "1", "prop": "kills", "opp_name": "Inner Circle Academy"}[change]
    else:
        extra = dict(case.v)
        if change == "nick":
            extra.update(player_id=99, player="Ex1st")
        if change == "pid":
            extra.update(player="Different")
        case.data["series"].append(extra)
    assert case.read() == ({}, False)


def test_verified_push_and_prizepicks_unchanged_schedule(case):
    case.p.update(book="prizepicks", line=9., status="push")
    case.schedule.update(decision="unchanged", rule_verified=False,
                         original_from="prizepicks listing at the first forecast")
    case.e["bo3_detail"]["schedule"] = deepcopy(case.schedule)
    case.save()
    rows, pending = case.read()
    assert not pending and rows[KEY]["status"] == "push"
    assert R.similar(case.x, case.data, {}, list(rows.values()))["rows"][0]["vs_line"] == "push"


def test_official_schedule_alone_needs_exact_match_and_all_stats(case):
    for key in ("bo3_detail", "hltv_checked", "hltv_total"):
        del case.e[key]
    case.schedule.update(source="HLTV schedule time of match 2400283")
    case.p.update(prop="kills", actual=17.)
    case.x["prop"] = case.ref[4] = "kills"
    case.save()
    rows, pending = case.read()
    assert not pending and rows[KEY]["actual"] == 17.


def test_two_map_receipt_when_official_series_has_three_maps(case):
    case.v["maps"][0][6:8] = [13, 5]
    case.v["maps"].append([3, "inferno", 17, 12, None, 14, 8, 13])
    case.v.update(won=1, lost=2)
    case.e["won"][0] = case.e["bo3_detail"]["won"][0] = True
    case.e["per_map"].append([17, 14])
    case.e["rounds"].append(21)
    case.e["won"].append(False)
    case.save()
    rows, pending = case.read()
    assert not pending and rows[KEY]["actual"] == 9.
    case.v["maps"][2][5] = 13
    assert case.read() == ({}, False)


@pytest.mark.parametrize("update", [
    {"status": "open"}, {"status": "void"}, {"status": "push"}, {"line": 9.},
    {"line": 0.}, {"lambda": -1.}, {"actual": 10.}, {"line_type": "goblin"}, {"book": "owner"},
    {"market_id": "  "}, {"match_slug": "hltv-2400283"}, {"match_slug": "not-a-match"},
    {"actual_maps": '["de_mirage","de_nuke"]'}, {"actual_maps": '["de_nuke","de_nuke"]'},
    {"actual_maps": '["de_nuke"]'}, {"actual_maps": "[null,2]"}, {"actual_maps": "x" * 1025},
    {"logged_at": "2026-11-17T10:30:01Z"}, {"logged_at": "2026-11-17T10:30:01"},
    {"logged_at": START}, {"match_start": "2026-11-18T11:00:00Z"},
])
def test_rejects_even_rehashed_invalid_pick(case, update):
    case.p.update(update)
    case.save()
    assert case.read() == ({}, False)


@pytest.mark.parametrize("update", [
    {"rule_pending": True}, {"forfeited_maps": 1}, {"provisional": True}, {"review": True},
    {"source": "bo3"}, {"identity": "hltv id"}, {"hltv_match": 2400284}, {"hltv_match": 2400283.0},
    {"maps_used": [2, 1]}, {"maps_used": [True, 2]}, {"won": [0, 0]}, {"won": [False, True]},
    {"rounds": [22, 18]}, {"per_map": [[11, 6], [6, 3]]}, {"per_map": [[6, 4], [11, 5]]},
    {"hltv_checked": 1}, {"hltv_total": 8}, {"bo3_detail": None},
])
def test_no_unconfirmed_or_unordered_official_receipt(case, update):
    case.e.update(update)
    case.save()
    assert case.read() == ({}, False)


@pytest.mark.parametrize("update", [
    {"per_map": [[6, 3], [10, 6]]}, {"per_map": [[6, 3]]}, {"rounds": [None, None]},
    {"won": [False, True]}, {"source": "hltv"}, {"schedule": {}}, {"review": True},
])
def test_even_equal_headshot_totals_cannot_override_a_second_source_conflict(case, update):
    case.e["bo3_detail"].update(update)
    case.save()
    assert case.read() == ({}, False)


@pytest.mark.parametrize("column,value", [
    (0, 2), (0, True), (1, "mirage"), (2, 5), (2, None), (5, None), (5, 8),
    (5, True), (6, 4), (7, 12), (7, 14),
])
def test_changed_official_maps_refuse_the_index(case, column, value):
    case.save()
    case.v["maps"][0][column] = value
    assert case.read() == ({}, False)


@pytest.mark.parametrize("change", [
    {"start_lo": LOG}, {"original": LOG}, {"relisted": [START]}, {"rule_verified": False},
    {"original_from": "different listing"}, {"source": "HLTV schedule time of match 2400284"},
    {"decision": "void"}, {"start_hi": "2026-11-17T11:01:00Z"},
    {"start_lo": "2026-11-17T11:00:00", "start_hi": "2026-11-17T11:00:00"},
])
def test_unbound_moved_or_unapproved_schedule(case, change):
    case.schedule.update(change)
    case.e["bo3_detail"]["schedule"] = deepcopy(case.schedule)
    case.save()
    assert case.read() == ({}, False)


def test_clock_boundary_and_no_future_result(case):
    case.p["logged_at"] = "2026-11-17T05:30:00-05:00"
    case.save()
    assert case.read()[0][KEY]["line"] == 16.5
    assert case.read(now=datetime(2026, 11, 17, 11, tzinfo=timezone.utc)) == ({}, False)
    assert case.read(now=datetime(2026, 11, 17, 10, tzinfo=timezone.utc)) == ({}, False)


def test_no_lookup_when_disabled_or_unrelated(case, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(legacy, "index", lambda: pytest.fail("Unexpected read"))
        patch.setenv("SCOUT_CS2_LEGACY_1231", "0")
        assert case.read() == ({}, False)
        patch.setenv("SCOUT_CS2_LEGACY_1231", "1")
        case.v["date"] = "2026-12-05"
        assert case.read() == ({}, False)


def test_damaged_oversized_or_duplicate_index_fails_closed(case):
    pointer = case.save()
    for value in (None, {}, [None], [False], [pointer, pointer], [pointer[:-1]], [[True, *pointer[1:]]],
                  [[*pointer[:-1], "0"*64]], [[*pointer[:-1], "q"*64]], [[*pointer[:-1], None]]):
        case.pin(value)
        assert case.read() == ({}, False)
    for raw in (b"{", b"\xff", b"[" * 4000, b" " * 1_500_001):
        case.index.write_bytes(raw)
        legacy.index.cache_clear()
        assert case.read() == ({}, False)
    case.index.unlink()
    legacy.index.cache_clear()
    assert case.read() == ({}, False)


def test_one_pick_cannot_be_bound_twice(case):
    pointer = case.save()
    case.pin([pointer, [2400284, *pointer[1:]]])
    case.data["series"].append(dict(case.v, id=2400284))
    assert case.read() == ({}, False)


def test_malformed_json_and_missing_fields_never_escape(case):
    case.save()
    for doc in ("{}", "[]", "null", "1", '{"source":"hltv","source":"hltv"}',
                "{" + '"identity":"canonical match",' + case.p["result"][1:], "[" * 4000, "NaN", "abc" * 3000):
        case.p["result"] = doc
        assert not legacy.confirms(R, case.p, case.v, "Inner Circle", ("hs", "12"), NOW)
    for k in case.e:
        case.p["result"] = json.dumps({a: b for a, b in case.e.items() if a != k})
        assert not legacy.confirms(R, case.p, case.v, "Inner Circle", ("hs", "12"), NOW)


@pytest.mark.parametrize("origin,key", [
    ("v", "player"), ("v", "team"), ("x", "opp_name"),
    ("p", "player"), ("p", "team"), ("p", "opponent"),
])
def test_only_text_identity_can_authenticate_an_alias(case, origin, key):
    case.save()
    target = getattr(case, origin)
    target[key] = [target[key]]
    if origin == "p":
        assert not legacy.confirms(R, case.p, case.v, "Inner Circle", ("hs", "12"), NOW)
    else:
        assert case.read() == ({}, False)


def test_bad_types_across_all_receipt_layers(case):
    for layer in (None, "bo3_detail", "schedule"):
        for key in (case.e if layer is None else case.e[layer]):
            for invalid in (None, {}, [1], "", -1, float("nan")):
                receipt = deepcopy(case.e)
                target = receipt if layer is None else receipt[layer]
                target[key] = invalid
                pick = dict(case.p, result=json.dumps(receipt))
                assert not legacy.confirms(R, pick, case.v, "Inner Circle", ("hs", "12"), NOW), (layer, key)


def test_no_query_on_expired_budget_or_missing_ledger(case):
    case.save()
    assert case.read(deadline=0.) == ({}, True)
    case.path.unlink()
    assert case.read() == ({}, False)
    assert not case.path.exists()


def test_optional_read_obeys_own_short_deadline_and_discards_timeout(case):
    case.save()
    ticks = iter([0., .01])
    assert case.read(clock=lambda: next(ticks, .33), deadline=10.) == ({}, True)
    ticks = iter([0., .01])
    assert case.read(clock=lambda: next(ticks, .05), deadline=.05) == ({}, True)


def test_interrupted_optional_lookup_discards_partial_rows(case, monkeypatch):
    case.save()
    fetch = legacy.fetch

    def interrupted(*args):
        yield from fetch(*args)
        raise sqlite3.OperationalError("interrupted")

    monkeypatch.setattr(legacy, "fetch", interrupted)
    assert case.read() == ({}, True)


@pytest.mark.parametrize("mode", ["both", "disabled", "busy", "revoked", "corrupt", "primary_busy", "modern"])
def test_card_merges_without_replacing_known_prices(case, monkeypatch, mode):
    case.save()
    recent = dict(case.v, id=2401001, date="2026-12-18")
    case.data["series"].insert(0, recent)
    recent_key = ("2401001", "ex1st")
    current = dict(case.p, match_slug="hltv-2401001", player_id=20960, line=11.5,
                   match_start="2026-12-18T13:00:00Z", logged_at="2026-12-18T04:00:00Z")
    current["lambda"] = 11.75
    calls = []

    def primary(ids, **kwargs):
        assert ids == {"2401001"} and kwargs["market"] == ("hs", "12")
        if mode == "primary_busy":
            raise sqlite3.OperationalError("busy")
        return [current]

    def verified(*args):
        assert args[3] == [current]
        return {recent_key: current}

    original = legacy.fetch

    def ledger(*args):
        calls.append(1)
        if mode == "busy":
            raise sqlite3.OperationalError("busy")
        yield from original(*args)

    monkeypatch.setattr(legacy, "fetch", ledger)
    monkeypatch.setattr(focus, "_picks", primary)
    monkeypatch.setattr(focus, "_verified", verified)
    monkeypatch.setattr(R, "prices", lambda: {})
    monkeypatch.setattr(R, "opponent_rows", lambda name: case.data)
    if mode == "disabled":
        monkeypatch.setenv("SCOUT_CS2_LEGACY_1231", "0")
    if mode == "revoked":
        with closing(sqlite3.connect(case.path)) as db:
            db.execute("UPDATE picks SET on_board=0")
            db.commit()
    if mode == "corrupt":
        case.pin([["invalid"]])
    if mode == "modern":
        case.data["series"] = [recent]
    before = deepcopy(case.data)
    doc = focus._peer_doc(None, None, case.x)
    public = focus._public(doc, "cs2", "similar", {})["data"]
    assert bool(public.get("archive_pending")) == (mode in ("busy", "primary_busy"))
    assert case.data == before and bool(calls) == (mode in ("both", "busy", "revoked"))
    rows = public["rows"]
    assert len(rows) == (1 if mode == "modern" else 2)
    assert rows[0]["line"] == (None if mode == "primary_busy" else 11.5)
    assert all(r["value"] == 9 and len(r["maps"]) == 2 for r in rows)
    if mode != "modern":
        assert rows[1]["line"] == (16.5 if mode == "both" else None)
        assert rows[1]["projection"] == (15.8 if mode == "both" else None)
        assert rows[1]["series_group"] != rows[0]["series_group"]
    assert all(not set(row).intersection({"id", "player_id", "team_id", "first_id", "market_id", "match_slug"})
               for row in rows)
