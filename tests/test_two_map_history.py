"""tm-1 two-map BO3 history (two_map_history.py; owner 2026-11-30). Unit tests on fixture rows only (no network, no Postgres):

- map order: a Maps 1-2 line counts a series only when the two picked maps were maps 1 and 2 (either order); maps 1 + 3 never count;
- scope: a Map 1 or Maps 1-3 line shows the totals with no Over / Under / Push and no hit rate;
- duplicates: duplicate database rows, the same map twice, the same series twice -> counted once;
- missing stats: a missing kills or headshot value leaves the series out, never 0; a headshot row of 0 with 12+ kills is no row;
- forfeits / defaults, BO1 / BO2 / BO5, cancelled and incomplete series are left out;
- pushes (a whole line equal to the total), the hit rate = Overs / (Overs + Unders), pushes apart;
- small samples (n < 10 with the count, 0), newest first, at most 10;
- the read: exact HLTV id, HLTV rows only, bounded; one read per player under a crowd; a failed read keeps the last good answer;
- a real HLTV extract (player 284, 12 months to 2026-11-05) gives the same totals as an independent count of its raw rows."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from fractions import Fraction as F
from pathlib import Path

import pytest

import hltv
import hltv_maps
import two_map_history as T

import hltv_store as _hs
_STORE_SAVE, _STORE_LOAD = _hs.save, _hs.load                       # the real ones (the autouse fixture stubs them)
TODAY = date(2026, 11, 30)
REAL = json.loads((Path(__file__).parent / "fixtures" / "tmh_hltv_rows_284.json").read_text())


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(hltv, "_CACHE", {})
    monkeypatch.setattr(hltv, "_META", {})
    monkeypatch.setattr(hltv, "_FLIGHTS", {})
    import hltv_store
    monkeypatch.setattr(hltv_store, "save", lambda *a, **k: None)
    monkeypatch.setattr(hltv_store, "load", lambda *a, **k: None)
    monkeypatch.setattr(T, "LOADER", None)


def row(mid, day, n, name, k, hs=None, d=15, own=13, opp=8, opp_name="Opp", won=2, lost=1, fmt="bo3", ff=0, nums=(1, 2, 3)):
    """One SQL row: (matchid, date, number, map, k, d, hs, own, opp, opponent, won, lost, format, forfeited_maps, numbers)."""
    return (mid, day, n, name, k, d, hs, own, opp, opp_name, won, lost, fmt, ff, list(nums) if nums is not None else None)


def bo3(mid, days_ago, maps, **kw):
    """maps: [(name, kills, hs), ...] in map order 1..n."""
    day = (TODAY - timedelta(days=days_ago)).isoformat()
    kw.setdefault("won", 2)
    kw.setdefault("lost", len(maps) - 2 if len(maps) >= 2 else 0)
    kw.setdefault("nums", tuple(range(1, len(maps) + 1)))
    return [row(mid, day, i, m, k, hs, **kw) for i, (m, k, hs) in enumerate(maps, 1)]


def series(rows):
    return T.series_of(rows)[0]


# ---------------------------------------------------------------- map order + scope
def test_maps_1_2_line_needs_the_pair_as_maps_1_and_2_never_map_1_plus_map_3():
    rows = (bo3(1, 3, [("Mirage", 20, 9), ("Nuke", 18, 8)])                               # maps 1-2, 2-0
            + bo3(2, 6, [("Mirage", 22, 10), ("Inferno", 15, 6), ("Nuke", 19, 7)])        # Mirage map 1, Nuke map 3
            + bo3(3, 9, [("Nuke", 17, 7), ("Mirage", 21, 9), ("Ancient", 14, 5)])         # either order
            + bo3(4, 12, [("Ancient", 12, 5), ("Mirage", 16, 6), ("Nuke", 25, 11)]))      # maps 2 + 3
    s = series(rows)
    q = T.qualify(s, "mirage", "nuke", "kills", "12", 38.5)
    assert [r["id"] for r in q["rows"]] == [1, 3]
    assert [(r["a"], r["an"], r["b"], r["bn"], r["total"]) for r in q["rows"]] == [(20, 1, 18, 2, 38), (21, 2, 17, 1, 38)]
    # Maps 1-3 line: every series with both maps, the third map never added
    q3 = T.qualify(s, "mirage", "nuke", "kills", "123", 55.5)
    assert [r["id"] for r in q3["rows"]] == [1, 2, 3, 4]
    assert [r["total"] for r in q3["rows"]] == [38, 41, 38, 41]


@pytest.mark.parametrize("scope", ["1", "123", "map1", "maps13"])
def test_map_1_and_maps_1_3_lines_show_totals_with_no_over_under(scope):
    s = series(bo3(1, 3, [("Mirage", 20, 9), ("Nuke", 18, 8)]) + bo3(2, 5, [("Nuke", 20, 9), ("Mirage", 21, 8), ("Dust 2", 9, 2)]))
    q = T.qualify(s, "mirage", "nuke", "kills", scope, 20.5)
    assert q["n"] == 2 and not q["comparable"]
    assert all(r["at"] is None for r in q["rows"])
    assert q["over"] is None and q["under"] is None and q["push"] is None and q["hit_rate"] is None
    assert q["avg"] == "39.5" and q["median"] == "39.5"


def test_maps_1_2_with_no_line_is_not_compared():
    s = series(bo3(1, 3, [("Mirage", 20, 9), ("Nuke", 18, 8)]))
    q = T.qualify(s, "mirage", "nuke", "kills", "12", None)
    assert q["n"] == 1 and not q["comparable"] and q["rows"][0]["at"] is None


# ---------------------------------------------------------------- duplicates
def test_duplicate_rows_and_the_same_series_twice_count_once():
    a = bo3(7, 3, [("Mirage", 20, 9), ("Nuke", 18, 8)])
    rows = a + [a[0], a[1]] + a                                     # the join returned every row three times
    s = series(rows)
    assert len(s) == 1 and [m["n"] for m in s[0]["maps"]] == [1, 2]
    q = T.qualify(s + s, "mirage", "nuke", "kills", "12", 37.5)     # the same series handed in twice
    assert q["n"] == 1 and q["rows"][0]["total"] == 38


# ---------------------------------------------------------------- missing stats
def test_missing_kills_leaves_the_series_out_never_zero():
    rows = (bo3(1, 3, [("Mirage", None, None), ("Nuke", 18, 8)])
            + bo3(2, 4, [("Mirage", 20, 9), ("Nuke", 18, 8)], d=None)          # no deaths: not a verified map (perf_live)
            + bo3(3, 5, [("Mirage", 19, 9), ("Nuke", 21, 8)]))
    s = series(rows)
    assert s[0]["maps"][0]["kills"] is None and s[1]["maps"][0]["kills"] is None
    q = T.qualify(s, "mirage", "nuke", "kills", "12", 30.5)
    assert [r["id"] for r in q["rows"]] == [3] and q["rows"][0]["total"] == 40


def test_missing_round_score_is_not_a_verified_map():
    rows = [row(1, "2026-11-20", 1, "Mirage", 20, 9, own=None), row(1, "2026-11-20", 2, "Nuke", 18, 8)]
    assert T.qualify(series(rows), "mirage", "nuke", "kills", "12", 30.5)["n"] == 0


def test_headshots_need_a_real_headshot_row_on_both_maps():
    rows = (bo3(1, 3, [("Mirage", 20, None), ("Nuke", 18, 8)])          # no headshot row on Mirage
            + bo3(2, 4, [("Mirage", 14, 0), ("Nuke", 18, 8)])           # 0 with 12+ kills: no headshot row
            + bo3(3, 5, [("Mirage", 9, 0), ("Nuke", 18, 7)])            # 0 with 9 kills: a real 0
            + bo3(4, 6, [("Mirage", 20, 9), ("Nuke", 18, 8)]))
    s = series(rows)
    hs = T.qualify(s, "mirage", "nuke", "hs", "12", 12.5)
    assert [(r["id"], r["total"]) for r in hs["rows"]] == [(3, 7), (4, 17)]
    kills = T.qualify(s, "mirage", "nuke", "kills", "12", 30.5)        # the kills line counts all four
    assert kills["n"] == 4


# ---------------------------------------------------------------- formats, forfeits, cancelled
@pytest.mark.parametrize("kw,ok,why", [
    ({"fmt": "bo3"}, True, None),
    ({"fmt": None}, True, None),                                   # the backfill's NULL format: a 2-1 with maps 1..3 is a BO3
    ({"fmt": "nuke", "won": 13, "lost": 7, "nums": (1,)}, False, "format"),   # BO1 (a map code)
    ({"fmt": "bo5", "won": 3, "lost": 0}, False, "format"),
    ({"fmt": "bo2", "won": 1, "lost": 1, "nums": (1, 2)}, False, "format"),
    ({"fmt": None, "won": 3, "lost": 1, "nums": (1, 2, 3, 4)}, False, "incomplete"),   # a NULL-format BO5 result
    ({"fmt": None, "won": 1, "lost": 1, "nums": (1, 2)}, False, "incomplete"),
    ({"won": 0, "lost": 0, "nums": ()}, False, "incomplete"),       # cancelled
    ({"won": None, "lost": None}, False, "incomplete"),
    ({"ff": 1, "nums": (1, 2)}, False, "forfeit"),                 # a default map
    ({"ff": None}, False, "forfeit"),                              # forfeit count unknown
    ({"nums": (1, 3)}, False, "incomplete"),                       # a gap in the map numbers
    ({"nums": (1, 2)}, False, "incomplete"),                       # 2-1 with two maps stored
])
def test_only_completed_bo3s_count(kw, ok, why):
    rows = bo3(1, 3, [("Mirage", 20, 9), ("Nuke", 18, 8), ("Inferno", 15, 5)], **kw)
    got, skipped = T.series_of(rows)
    assert bool(got) is ok, (kw, got, skipped)
    if not ok:
        assert skipped == {why: 1}


def test_a_map_with_no_match_maps_row_leaves_the_series_out():
    rows = bo3(1, 3, [("Mirage", 20, 9), ("Nuke", 18, 8)])
    rows[1] = rows[1][:2] + (None,) + rows[1][3:]
    got, skipped = T.series_of(rows)
    assert not got and skipped == {"incomplete": 1}


def test_series_result_from_the_players_side():
    s = series(bo3(1, 3, [("Mirage", 20, 9), ("Nuke", 18, 8), ("Inferno", 15, 5)], won=1, lost=2, opp_name="Vitality"))
    assert (s[0]["result"], s[0]["won"], s[0]["lost"], s[0]["opp"]) == ("L", 1, 2, "Vitality")


# ---------------------------------------------------------------- pushes, hit rate, small samples, order, cap
def test_push_on_a_whole_line_and_hit_rate_leaves_pushes_apart():
    rows = (bo3(1, 1, [("Mirage", 20, 9), ("Nuke", 20, 8)])         # 40 = push at 40
            + bo3(2, 2, [("Mirage", 25, 9), ("Nuke", 20, 8)])       # 45 over
            + bo3(3, 3, [("Mirage", 15, 9), ("Nuke", 20, 8)])       # 35 under
            + bo3(4, 4, [("Mirage", 21, 9), ("Nuke", 20, 8)]))      # 41 over
    q = T.qualify(series(rows), "mirage", "nuke", "kills", "12", 40)
    assert [r["at"] for r in q["rows"]] == ["Push", "Over", "Under", "Over"]
    assert (q["over"], q["under"], q["push"], q["hit_rate"]) == (2, 1, 1, "66.7")
    assert q["avg"] == "40.3" and q["median"] == "40.5"
    # .5 line: no push
    q5 = T.qualify(series(rows), "mirage", "nuke", "kills", "12", 40.5)
    assert q5["push"] == 0 and q5["hit_rate"] == "50.0"


def test_all_pushes_have_no_hit_rate():
    q = T.qualify(series(bo3(1, 1, [("Mirage", 20, 9), ("Nuke", 20, 8)])), "mirage", "nuke", "kills", "12", 40)
    assert q["push"] == 1 and q["hit_rate"] is None


def test_small_sample_and_zero():
    rows = [r for i in range(3) for r in bo3(i + 1, i + 1, [("Mirage", 20 + i, 9), ("Nuke", 18, 8)])]
    q = T.qualify(series(rows), "mirage", "nuke", "kills", "12", 38.5)
    assert q["n"] == 3 and len(q["rows"]) == 3
    z = T.qualify(series(rows), "mirage", "ancient", "kills", "12", 38.5)
    assert z["n"] == 0 and z["rows"] == [] and z["avg"] is None and z["median"] is None and z["hit_rate"] is None


def test_newest_first_and_at_most_ten():
    rows = [r for i in range(14) for r in bo3(100 + i, 30 - i, [("Mirage", 20, 9), ("Nuke", 10 + i, 8)])]
    rows.reverse()                                                  # whatever order the rows arrive in
    q = T.qualify(series(rows), "mirage", "nuke", "kills", "12", 30.5)
    assert q["n"] == 10
    assert [r["id"] for r in q["rows"]] == list(range(113, 103, -1))
    assert [r["date"] for r in q["rows"]] == sorted((r["date"] for r in q["rows"]), reverse=True)


def test_same_day_series_order_by_match_id():
    rows = bo3(5, 1, [("Mirage", 20, 9), ("Nuke", 20, 8)]) + bo3(9, 1, [("Mirage", 21, 9), ("Nuke", 20, 8)])
    assert [r["id"] for r in T.qualify(series(rows), "mirage", "nuke", "kills", "12", 40.5)["rows"]] == [9, 5]


def test_same_map_twice_is_not_a_pair():
    s = series(bo3(1, 1, [("Mirage", 20, 9), ("Nuke", 20, 8)]))
    assert T.qualify(s, "mirage", "mirage", "kills", "12", 40.5)["n"] == 0


def test_rounding_is_half_up_on_the_exact_ratio():
    assert T.half_up(81, 2) == "40.5" and T.half_up(121, 3) == "40.3" and T.half_up(200, 3) == "66.7" and T.half_up(1, 8) == "0.1"
    assert T.half_up(3, 40) == "0.1" and T.half_up(1, 40) == "0.0"


def test_a_read_cut_by_its_limit_drops_the_oldest_match():
    rows = bo3(1, 1, [("Mirage", 20, 9), ("Nuke", 20, 8)]) + bo3(2, 2, [("Mirage", 20, 9), ("Nuke", 20, 8)])
    assert [s["id"] for s in T.series_of(rows, truncated=True)[0]] == [1]
    assert [s["id"] for s in T.series_of(rows)[0]] == [1, 2]


def test_build_keeps_12_months_only():
    rows = bo3(1, 10, [("Mirage", 20, 9), ("Nuke", 20, 8)]) + bo3(2, 400, [("Mirage", 20, 9), ("Nuke", 20, 8)])
    doc = T.build(rows, TODAY, 7)
    assert [s["id"] for s in doc["series"]] == [1] and doc["source"] == "HLTV" and doc["since"] == "2025-11-30"


# ---------------------------------------------------------------- a real HLTV extract
def _independent(rows, a, b, scope, line):
    """The rule re-counted straight from the raw rows (no module code): completed BO3 (format bo3 or NULL, 2-0 / 2-1, no forfeit,
    maps exactly 1..n), both maps played with kills, deaths and both round scores; Maps 1-2: the pair is maps 1 and 2."""
    by = {}
    for r in rows:
        by.setdefault(r[0], []).append(r)
    out = []
    for mid, rs in by.items():
        f = rs[0]
        if f[12] not in (None, "bo3") or f[10] is None or f[11] is None or max(f[10], f[11]) != 2 or min(f[10], f[11]) > 1 or f[13] != 0:
            continue
        if sorted(f[14] or []) != list(range(1, f[10] + f[11] + 1)):
            continue
        got = {}
        for r in rs:
            key = "".join(c for c in r[3].lower() if c.isalnum())
            if r[2] is not None and r[4] is not None and r[5] is not None and r[7] is not None and r[8] is not None:
                got[key] = (r[2], r[4])
        if a in got and b in got and (scope != "12" or {got[a][0], got[b][0]} == {1, 2}):
            out.append((f[1], mid, got[a][1] + got[b][1]))
    out.sort(reverse=True)
    return out[:10]


@pytest.mark.parametrize("a,b,scope", [("dust2", "nuke", "12"), ("ancient", "nuke", "12"), ("dust2", "nuke", "123"), ("inferno", "nuke", "12"),
                                       ("anubis", "dust2", "12"), ("mirage", "nuke", "12")])
def test_real_extract_matches_an_independent_count(a, b, scope):
    rows = [tuple(r) for r in REAL["rows"]]
    doc = T.build(rows, date.fromisoformat(REAL["today"]), REAL["hltv_id"])
    q = T.qualify(doc["series"], a, b, "kills", scope, 33.5)
    want = _independent(rows, a, b, scope, 33.5)
    assert [(r["date"], r["id"], r["total"]) for r in q["rows"]] == want
    if want:
        tot = [w[2] for w in want]
        avg = F(sum(tot), len(tot))
        assert q["avg"] == T.half_up(avg.numerator, avg.denominator)
        o, u = sum(t > 33.5 for t in tot), sum(t < 33.5 for t in tot)
        if scope == "12":
            assert (q["over"], q["under"]) == (o, u)


def test_real_extract_left_out_counts():
    rows = [tuple(r) for r in REAL["rows"]]
    doc = T.build(rows, date.fromisoformat(REAL["today"]), REAL["hltv_id"])
    assert len(doc["series"]) == 79 and doc["left_out"] == {"forfeit": 1, "format": 1}
    assert len({s["id"] for s in doc["series"]}) == len(doc["series"])
    assert all([m["n"] for m in s["maps"]] == sorted(m["n"] for m in s["maps"]) for s in doc["series"])


# ---------------------------------------------------------------- the read: id, bounds, cache, failures
class Cur:
    def __init__(self, rows, fail_source=False):
        self.rows, self.fail_source, self.sql, self.params = rows, fail_source, [], []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.sql.append(sql)
        self.params.append(params)
        if self.fail_source and "mo.source" in sql:
            raise RuntimeError('column mo.source does not exist')

    def fetchall(self):
        return self.rows


class Con:
    def __init__(self, cur):
        self.cur, self.closed = cur, False

    def cursor(self):
        return self.cur

    def rollback(self):
        pass

    def close(self):
        self.closed = True


def test_read_uses_the_exact_hltv_id_hltv_rows_only_and_is_bounded(monkeypatch):
    cur = Cur(REAL["rows"])
    con = Con(cur)
    seen = []
    monkeypatch.setattr(hltv, "_connect", lambda: con)
    monkeypatch.setattr(hltv, "_player_ids", lambda c, nick, team: seen.append((nick, team)) or [284])
    pid, rows = T._load("JACKZ", "OG", "2025-11-30")
    assert pid == 284 and seen == [("JACKZ", "OG")] and con.closed and len(cur.sql) == 1
    assert cur.params[0] == {"ids": [284], "since": "2025-11-30", "lim": T.MAX_ROWS}
    sql = cur.sql[0]
    for part in ("mo.source = 'hltv'", "LIMIT %(lim)s", "ps.sideid = 0", "ps.playerid = ANY(%(ids)s)", "sq.format", "mo.forfeited_maps",
                 "mm.number", "map_headshots", "mapid = 0"):
        assert part in sql, part
    assert "lower(" not in sql and "LIKE" not in sql.upper()


def test_read_on_an_older_database_without_the_source_column(monkeypatch):
    cur = Cur(REAL["rows"], fail_source=True)
    monkeypatch.setattr(hltv, "_connect", lambda: Con(cur))
    monkeypatch.setattr(hltv, "_player_ids", lambda c, nick, team: [7])
    pid, rows = T._load("x", "y", "2025-11-30")
    assert pid == 7 and rows and "mo.source" not in cur.sql[-1]


def test_no_exact_hltv_id_is_none(monkeypatch):
    monkeypatch.setattr(hltv, "_connect", lambda: Con(Cur([])))
    monkeypatch.setattr(hltv, "_player_ids", lambda c, nick, team: [])
    monkeypatch.setattr(hltv, "dsn", lambda: "postgres://test")
    assert T.for_player("nobody", "None")["state"] == "none"


def _loader(nick, team, since):
    return REAL["hltv_id"], [tuple(r) for r in REAL["rows"] if r[1] >= since]


def test_700_concurrent_callers_make_one_read():
    calls = []
    gate = threading.Event()

    def slow(nick, team, since):
        calls.append(1)
        gate.wait(2)
        return _loader(nick, team, since)
    with ThreadPoolExecutor(max_workers=700) as ex:
        futs = [ex.submit(T.for_player, "JACKZ", "OG", slow, date(2026, 11, 5)) for _ in range(700)]
        threading.Timer(0.5, gate.set).start()
        out = [f.result(timeout=60) for f in futs]
    assert len(calls) == 1, len(calls)
    assert all(o["state"] == "ok" and len(o["series"]) == 79 for o in out)


def test_own_cache_key_separate_from_the_map_totals():
    T.for_player("JACKZ", "OG", _loader, date(2026, 11, 5))
    assert T._key("JACKZ", "OG") in hltv._CACHE and hltv_maps._key("JACKZ", "OG") not in hltv._CACHE


def test_a_failed_read_keeps_the_last_good_answer(monkeypatch):
    good = T.for_player("JACKZ", "OG", _loader, date(2026, 11, 5))
    assert good["state"] == "ok"
    key = T._key("JACKZ", "OG")
    hltv._CACHE[key] = (0.0, good, True)

    def down(*a):
        raise TimeoutError("connection timed out")
    again = T.for_player("JACKZ", "OG", down)
    assert again == good
    assert T.for_player("nobody", "None", down)["state"] == "unavailable"


def test_all_read_slots_busy_is_unavailable_not_none(monkeypatch):
    monkeypatch.setattr(T, "SLOT_WAIT", 0.05)
    held = [T.SLOTS.acquire(timeout=1) for _ in range(2)]
    try:
        assert T.for_player("JACKZ", "OG", _loader)["state"] == "unavailable"
    finally:
        for h in held:
            if h:
                T.SLOTS.release()


def test_series_reads_never_take_the_map_cards_read_slots(monkeypatch):
    """review 2026-11-30: the series read has its own slots. Every series slot busy -> player-maps still reads; every player-maps
    slot busy -> the series read still runs. (Shared slots: a cold burst of distinct players made live map cards unavailable.)"""
    assert T.SLOTS is not hltv_maps.SLOTS
    monkeypatch.setattr(T, "SLOT_WAIT", 0.05)
    monkeypatch.setattr(hltv_maps, "SLOT_WAIT", 0.05)
    held = [T.SLOTS.acquire(timeout=1) for _ in range(2)]
    try:
        assert hltv_maps.for_player("JACKZ", "OG", loader=lambda n, t, s: (1, []))["state"] == "none"   # read ran (not unavailable)
    finally:
        for h in held:
            if h:
                T.SLOTS.release()
    held = [hltv_maps.SLOTS.acquire(timeout=1) for _ in range(3)]
    try:
        assert T.for_player("JACKZ", "OG", _loader)["state"] == "ok"
    finally:
        for h in held:
            if h:
                hltv_maps.SLOTS.release()


def test_a_cold_burst_of_players_fails_no_more_map_cards_with_the_history_on(monkeypatch):
    """review 2026-11-30: 20 distinct players opened within 2 s (3 members each), 0.4 s reads: every member reads player-maps,
    then the series. The player-maps failures with the history on stay at the off count (the series reads use their own slots;
    with shared slots this burst failed 0 -> 18 map-card loads)."""
    import random
    import threading
    import time

    def burst(with_series):
        hltv._CACHE.clear()
        hltv._META.clear()
        bad = []

        def lm(nick, team, since):
            time.sleep(0.4)
            return 1, []

        def member(i):
            time.sleep(random.Random(i).random() * 2.0)
            nick = f"cold{i % 20}"
            if hltv_maps.for_player(nick, "t", loader=lm)["state"] == "unavailable":
                bad.append(nick)
            elif with_series:
                T.for_player(nick, "t", lambda n, t, s: (time.sleep(0.4), _loader(n, t, s))[1])
        ts = [threading.Thread(target=member, args=(i,)) for i in range(60)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        return len(bad)
    off = burst(False)
    on = burst(True)
    assert on <= off + 3, (off, on)


def test_the_last_good_answer_survives_a_restart_on_the_data_disk(monkeypatch, tmp_path):
    """the real hltv_store save / load (not the stubs), in a temp data dir: a good answer is saved; after a restart (empty
    memory) a failed read serves it, never 'unavailable' and never 'none'"""
    import hltv_store
    monkeypatch.setattr(hltv_store, "save", _STORE_SAVE)
    monkeypatch.setattr(hltv_store, "load", _STORE_LOAD)
    monkeypatch.setattr(hltv_store, "DB_PATH", tmp_path / ".cache" / "hltv_store.db")
    monkeypatch.setattr(hltv_store, "_local", threading.local())
    monkeypatch.setattr(hltv_store, "_LAST", {})
    good = T.for_player("JACKZ", "OG", _loader, date(2026, 11, 5))
    assert good["state"] == "ok" and (tmp_path / ".cache" / "hltv_store.db").exists()
    monkeypatch.setattr(hltv, "_CACHE", {})                        # a restart: nothing in memory
    monkeypatch.setattr(hltv, "_META", {})

    def down(*a):
        raise TimeoutError("connection timed out")
    again = T.for_player("JACKZ", "OG", down)
    assert again == good
    hltv_store._local.con.close()


def test_never_a_grade_input():
    """display only: no grading module imports it and it is not in picklog's model hash"""
    import re
    root = Path(__file__).resolve().parent.parent
    for f in ("sim.py", "cs2_scout.py", "hltv.py", "perf.py", "perf_live.py", "scope.py", "grader.py", "picklog.py", "learning.py", "pick_verdict.py"):
        p = root / f
        if p.exists():
            assert "two_map_history" not in p.read_text(encoding="utf-8", errors="ignore"), f
    assert not re.search(r"two_map_history", (root / "picklog.py").read_text(encoding="utf-8", errors="ignore"))
