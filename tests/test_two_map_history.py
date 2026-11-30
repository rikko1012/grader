"""tm-1 two-map BO3 history (two_map_history.py; owner 2026-11-30). Unit tests on fixture rows only (no network, no Postgres):

- map order: a Maps 1-2 line compares a series only when the two picked maps were maps 1 and 2 (either order); a series with the pair
  at maps 1 + 3 or 2 + 3 is shown as research context (r5b), never compared, never in the hit rate / Over / Under / pushes;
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


def row(mid, day, n, name, k, hs=None, d=15, own=13, opp=8, opp_name="Opp", won=2, lost=1, fmt="bo3", ff=0, nums=(1, 2, 3), veto=None):
    """One SQL row: (matchid, date, number, map, k, d, hs, own, opp, opponent, won, lost, format, forfeited_maps, numbers, veto)."""
    return (mid, day, n, name, k, d, hs, own, opp, opp_name, won, lost, fmt, ff, list(nums) if nums is not None else None,
            list(veto) if veto is not None else None)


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
def test_maps_1_2_line_compares_only_maps_1_and_2_other_positions_are_context():
    """r5b (owner 2026-11-30): the selected pair at maps 1 + 3 or 2 + 3 is shown (map numbers + selected-map total) as research
    context, never compared with the Maps 1-2 line: no Over / Under / Push, not in the hit rate, the counts or the pushes"""
    rows = (bo3(1, 3, [("Mirage", 20, 9), ("Nuke", 18, 8)])                               # maps 1-2, 2-0
            + bo3(2, 6, [("Mirage", 22, 10), ("Inferno", 15, 6), ("Nuke", 19, 7)])        # Mirage map 1, Nuke map 3
            + bo3(3, 9, [("Nuke", 17, 7), ("Mirage", 21, 9), ("Ancient", 14, 5)])         # either order
            + bo3(4, 12, [("Ancient", 12, 5), ("Mirage", 16, 6), ("Nuke", 25, 11)]))      # maps 2 + 3
    s = series(rows)
    q = T.qualify(s, "mirage", "nuke", "kills", "12", 38.5)
    assert [r["id"] for r in q["rows"]] == [1, 2, 3, 4] and q["n"] == 4                   # newest first, every row shown
    assert [(r["a"], r["an"], r["b"], r["bn"], r["total"]) for r in q["rows"]] == [(20, 1, 18, 2, 38), (22, 1, 19, 3, 41),
                                                                                    (21, 2, 17, 1, 38), (16, 2, 25, 3, 41)]
    assert [r["prop_maps"] for r in q["rows"]] == [True, False, True, False]
    assert [r["at"] for r in q["rows"]] == ["Under", None, "Under", None]               # the 41s are above 38.5: never an Over
    assert (q["prop_maps"], q["other_positions"]) == (2, 2)
    assert (q["over"], q["under"], q["push"], q["hit_rate"]) == (0, 2, 0, "0.0")
    assert (q["avg"], q["median"], q["ctx_avg"], q["ctx_median"]) == ("38.0", "38.0", "41.0", "41.0")
    assert q["left_out"] == {}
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
    # r5b: every row is research context (no row at "the prop's maps"), the averages cover every row shown
    assert not any(r["prop_maps"] for r in q["rows"]) and (q["prop_maps"], q["other_positions"]) == (0, 2)
    assert q["ctx_avg"] is None and q["ctx_median"] is None


def test_maps_1_2_with_no_line_is_not_compared():
    s = series(bo3(1, 3, [("Mirage", 20, 9), ("Nuke", 18, 8)]))
    q = T.qualify(s, "mirage", "nuke", "kills", "12", None)
    assert q["n"] == 1 and not q["comparable"] and q["rows"][0]["at"] is None
    assert q["rows"][0]["prop_maps"] and q["prop_maps"] == 1 and (q["over"], q["push"], q["hit_rate"]) == (None, None, None)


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
    ({"fmt": "nuke", "won": 13, "lost": 7, "nums": (1,)}, False, "not_bo3"),   # BO1 (a map code)
    ({"fmt": "bo5", "won": 3, "lost": 0}, False, "not_bo3"),
    ({"fmt": "bo2", "won": 1, "lost": 1, "nums": (1, 2)}, False, "not_bo3"),
    ({"fmt": None, "won": 3, "lost": 1, "nums": (1, 2, 3, 4)}, False, "cancelled"),   # a NULL-format BO5 result
    ({"fmt": None, "won": 1, "lost": 1, "nums": (1, 2)}, False, "cancelled"),
    ({"won": 0, "lost": 0, "nums": ()}, False, "cancelled"),        # cancelled
    ({"won": None, "lost": None}, False, "cancelled"),
    ({"ff": 1, "nums": (1, 2)}, False, "forfeit_ambiguous"),       # a default map with no veto to name it
    ({"ff": 1, "nums": (1, 2), "veto": ("Mirage", "Nuke", "Inferno")}, False, "forfeit_ambiguous"),   # the player has a row on "map 3"
    ({"ff": 2, "nums": (1, 2)}, False, "forfeit_ambiguous"),       # the gap holds 1 number, HLTV counts 2 forfeits
    ({"ff": None}, False, "incomplete"),                           # forfeit count unknown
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
def _key(name):
    return "".join(c for c in str(name or "").lower() if c.isalnum())


def _independent(rows, a, b, scope, line):
    """The rule re-counted straight from the raw rows (no module code): completed BO3 (format bo3 or NULL, 2-0 / 2-1); the
    forfeited numbers = 1..(won + lost) minus the match_maps numbers, exactly forfeited_maps of them, and with a forfeit the veto
    (picked + leftover, 3 distinct maps) must hold every played map at its own number; a player row with no number must be a
    forfeited map; both selected maps played with kills, deaths and both round scores; Maps 1-2: the pair is maps 1 and 2."""
    by = {}
    for r in rows:
        by.setdefault(r[0], []).append(r)
    out = []
    for mid, rs in by.items():
        f = rs[0]
        if f[12] not in (None, "bo3") or f[10] is None or f[11] is None or max(f[10], f[11]) != 2 or min(f[10], f[11]) > 1 or f[13] is None:
            continue
        total = f[10] + f[11]
        nums = list(f[14] or [])
        if len(set(nums)) != len(nums) or any(n < 1 or n > total for n in nums):
            continue
        gap = sorted(set(range(1, total + 1)) - set(nums))
        if len(gap) != f[13]:
            continue
        played = {(r[2], _key(r[3])) for r in rs if r[2] is not None}
        if len({n for n, _ in played}) != len(played) or len({k for _, k in played}) != len(played) or any(n not in nums for n, _ in played):
            continue
        ffk = set()
        if gap:
            v = [_key(x) for x in (f[15] if len(f) > 15 and f[15] else [])]
            if len(v) != 3 or len(set(v)) != 3 or any(n > 3 or v[n - 1] != k for n, k in played):
                continue
            ffk = {v[n - 1] for n in gap}
        if any(r[2] is None and _key(r[3]) not in ffk for r in rs):
            continue
        got = {}
        for r in rs:
            if r[2] is not None and r[4] is not None and r[5] is not None and r[7] is not None and r[8] is not None:
                got[_key(r[3])] = (r[2], r[4])
        if a in got and b in got:                          # r5b: every position is shown; Maps 1-2 compares maps 1 + 2 only
            out.append((f[1], mid, got[a][1] + got[b][1], scope == "12" and {got[a][0], got[b][0]} == {1, 2}))
    out.sort(reverse=True)
    return out[:10]


@pytest.mark.parametrize("a,b,scope", [("dust2", "nuke", "12"), ("ancient", "nuke", "12"), ("dust2", "nuke", "123"), ("inferno", "nuke", "12"),
                                       ("anubis", "dust2", "12"), ("mirage", "nuke", "12")])
def test_real_extract_matches_an_independent_count(a, b, scope):
    rows = [tuple(r) for r in REAL["rows"]]
    doc = T.build(rows, date.fromisoformat(REAL["today"]), REAL["hltv_id"])
    q = T.qualify(doc["series"], a, b, "kills", scope, 33.5)
    want = _independent(rows, a, b, scope, 33.5)
    assert [(r["date"], r["id"], r["total"], r["prop_maps"]) for r in q["rows"]] == want
    main = [w[2] for w in want if w[3] or scope != "12"]
    if main:
        avg = F(sum(main), len(main))
        assert q["avg"] == T.half_up(avg.numerator, avg.denominator)
    if scope == "12":
        cmp = [w[2] for w in want if w[3]]
        assert (q["over"], q["under"], q["push"]) == (sum(t > 33.5 for t in cmp), sum(t < 33.5 for t in cmp), sum(t == 33.5 for t in cmp))
        assert [r["at"] is None for r in q["rows"]] == [not w[3] for w in want]


def test_real_extract_left_out_counts():
    rows = [tuple(r) for r in REAL["rows"]]
    doc = T.build(rows, date.fromisoformat(REAL["today"]), REAL["hltv_id"])
    assert len(doc["series"]) == 80 and doc["left_out"] == {"not_bo3": 1}        # r5: the 2026-04-09 series (map 1 forfeited) counts
    ff = [s for s in doc["series"] if s.get("ff")]
    assert [(s["id"], s["ff"], [(m["n"], m["key"]) for m in s["maps"]], s["won"], s["lost"]) for s in ff] ==         [(2393147, [{"n": 1, "key": "overpass"}], [(2, "ancient")], 2, 0)]
    assert [(e["id"], e["why"]) for e in doc["excluded"]] == [(2387558, "not_bo3")]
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
        if getattr(self, "fail_veto", False) and "map_vetoes" in sql:
            raise RuntimeError('relation "map_vetoes" does not exist')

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
                 "mm.number", "map_headshots", "mapid = 0", "map_vetoes v", "v.action IN ('picked', 'leftover')", "ORDER BY v.step"):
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
    assert all(o["state"] == "ok" and len(o["series"]) == 80 for o in out)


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
    monkeypatch.setattr(hltv_maps, "SLOT_WAIT", 0.05)
    held = [hltv_maps.SLOTS.acquire(timeout=1) for _ in range(3)]
    try:
        assert T.for_player("JACKZ", "OG", _loader)["state"] == "unavailable"
    finally:
        for h in held:
            if h:
                hltv_maps.SLOTS.release()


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


# ---------------------------------------------------------------- r5 (owner 2026-11-30): forfeits, per-pair reasons
FF = Path(__file__).parent / "fixtures" / "tmh_forfeits_extract.json"
V3 = ("Mirage", "Nuke", "Inferno")                                     # veto order: pick 1 = map 1, pick 2 = map 2, leftover = map 3


def ff_series(mid, days_ago, played, ff_n, veto=V3, won=2, lost=1, **kw):
    """A BO3 with forfeited map numbers ff_n: played = [(number, name, kills, hs)], numbers = the played ones."""
    day = (TODAY - timedelta(days=days_ago)).isoformat()
    nums = tuple(n for n, *_ in played)
    return [row(mid, day, n, m, k, hs, won=won, lost=lost, ff=len(ff_n), nums=nums, veto=veto, **kw) for n, m, k, hs in played]


def test_map_3_forfeited_maps_1_and_2_count_for_a_maps_1_2_line():
    rows = ff_series(1, 3, [(1, "Mirage", 20, 9), (2, "Nuke", 18, 8)], [3])
    s = series(rows)
    assert s[0]["ff"] == [{"n": 3, "key": "inferno"}] and [m["n"] for m in s[0]["maps"]] == [1, 2]
    assert (s[0]["won"], s[0]["lost"], s[0]["result"]) == (2, 1, "W")              # the result stays the series score
    q = T.qualify(s, "mirage", "nuke", "kills", "12", 37.5)
    assert q["n"] == 1 and q["rows"][0]["total"] == 38 and q["rows"][0]["at"] == "Over" and q["left_out"] == {}
    # the forfeited map selected: left out with the reason, never a value (r5b: at any positions, Maps 1-2 included)
    for scope in ("12", "123", "1"):
        x = T.qualify(s, "mirage", "inferno", "kills", scope, 30.5)
        assert x["n"] == 0 and x["left_out"] == {"selected_map_forfeited": 1}, scope
    x = T.qualify(s, "nuke", "inferno", "kills", "123", 30.5)
    assert x["n"] == 0 and x["left_out"] == {"selected_map_forfeited": 1}


def test_a_forfeited_map_1_means_no_maps_1_2_pair():
    """rule: for a Maps 1-2 line the pair must be maps 1 and 2; a forfeited map 1 (or 2) was not played, so the series has no
    Maps 1-2 pair: the forfeited map selected -> 'selected_map_forfeited'; maps 2 + 3 -> shown as research context (r5b), not compared"""
    rows = ff_series(1, 3, [(2, "Nuke", 18, 8), (3, "Inferno", 21, 9)], [1])
    s = series(rows)
    assert s[0]["ff"] == [{"n": 1, "key": "mirage"}]
    q = T.qualify(s, "mirage", "nuke", "kills", "12", 37.5)
    assert q["n"] == 0 and q["left_out"] == {"selected_map_forfeited": 1}
    q = T.qualify(s, "nuke", "inferno", "kills", "12", 37.5)
    assert q["n"] == 1 and q["left_out"] == {} and q["rows"][0]["total"] == 39 and q["rows"][0]["at"] is None
    assert not q["rows"][0]["prop_maps"] and (q["prop_maps"], q["other_positions"]) == (0, 1)
    assert (q["over"], q["under"], q["push"], q["hit_rate"], q["avg"], q["ctx_avg"]) == (0, 0, 0, None, None, "39.0")
    q = T.qualify(s, "nuke", "inferno", "kills", "123", 37.5)                       # no-Over/Under scopes: maps 2 + 3 count
    assert q["n"] == 1 and q["rows"][0]["total"] == 39 and q["rows"][0]["at"] is None and not q["comparable"]


def test_map_2_forfeited_maps_1_and_3_count_only_without_over_under():
    s = series(ff_series(1, 3, [(1, "Mirage", 20, 9), (3, "Inferno", 15, 5)], [2]))
    q12 = T.qualify(s, "mirage", "inferno", "kills", "12", 30.5)                  # r5b: shown as context, never compared
    assert q12["n"] == 1 and q12["rows"][0]["at"] is None and (q12["over"], q12["under"], q12["push"], q12["hit_rate"]) == (0, 0, 0, None)
    assert T.qualify(s, "mirage", "nuke", "kills", "12", 30.5)["left_out"] == {"selected_map_forfeited": 1}
    for scope in ("1", "123"):
        q = T.qualify(s, "mirage", "inferno", "kills", scope, 30.5)
        assert q["n"] == 1 and q["rows"][0]["total"] == 35 and q["over"] is None and q["hit_rate"] is None


def test_two_forfeits_never_yield_a_pair():
    s = series(ff_series(1, 3, [(1, "Mirage", 20, 9)], [2, 3]))
    assert s[0]["ff"] == [{"n": 2, "key": "nuke"}, {"n": 3, "key": "inferno"}]
    for a, b in (("mirage", "nuke"), ("nuke", "inferno"), ("mirage", "inferno")):
        for scope in ("1", "12", "123"):
            assert T.qualify(s, a, b, "kills", scope, 30.5)["n"] == 0, (a, b, scope)
    assert T.qualify(s, "nuke", "inferno", "kills", "123", 30.5)["left_out"] == {"selected_map_forfeited": 1}


def test_a_2_0_with_map_1_forfeited_keeps_the_series_score():
    s = series(ff_series(1, 3, [(2, "Nuke", 18, 8)], [1], won=2, lost=0))
    assert (s[0]["won"], s[0]["lost"], s[0]["result"], s[0]["ff"]) == (2, 0, "W", [{"n": 1, "key": "mirage"}])


def test_a_player_row_on_the_forfeited_map_is_never_a_played_map():
    """HLTV lists player stats for a map it records as forfeited (extract match 2389824): no match_maps row, the veto names it"""
    rows = ff_series(1, 3, [(1, "Mirage", 20, 9), (2, "Nuke", 18, 8)], [3])
    rows.append(row(1, rows[0][1], None, "Inferno", 16, 6, ff=1, nums=(1, 2), veto=V3, own=None, opp=None))
    s = series(rows)
    assert [m["key"] for m in s[0]["maps"]] == ["mirage", "nuke"] and s[0]["ff"] == [{"n": 3, "key": "inferno"}]
    assert T.qualify(s, "mirage", "nuke", "kills", "12", 37.5)["n"] == 1
    # a row with no number on a map the veto does NOT name as forfeited: the order is not known -> forfeit_ambiguous
    bad = ff_series(2, 3, [(1, "Mirage", 20, 9), (2, "Nuke", 18, 8)], [3])
    bad.append(row(2, bad[0][1], None, "Ancient", 16, 6, ff=1, nums=(1, 2), veto=V3))
    got, skipped = T.series_of(bad)
    assert not got and skipped == {"forfeit_ambiguous": 1}


@pytest.mark.parametrize("veto", [None, ("Mirage", "Nuke"), ("Nuke", "Mirage", "Inferno"), ("Mirage", "Mirage", "Inferno"),
                                  ("Mirage", "Nuke", "Inferno", "Ancient")])
def test_a_forfeit_the_veto_cannot_name_is_ambiguous(veto):
    rows = ff_series(1, 3, [(1, "Mirage", 20, 9), (2, "Nuke", 18, 8)], [3], veto=veto)
    ex = []
    got, skipped = T.series_of(rows, excluded=ex)
    assert not got and skipped == {"forfeit_ambiguous": 1}
    assert ex == [{"id": 1, "date": rows[0][1], "why": "forfeit_ambiguous", "maps": [{"n": 1, "key": "mirage"}, {"n": 2, "key": "nuke"}]}]
    # both selected maps were played in it: the pair lists it as left out; a pair not in it does not
    assert T.qualify(got, "mirage", "nuke", "kills", "12", 37.5, excluded=ex)["left_out"] == {"forfeit_ambiguous": 1}
    assert T.qualify(got, "mirage", "ancient", "kills", "123", 37.5, excluded=ex)["left_out"] == {}


def test_missing_stats_on_a_selected_map_is_its_own_reason():
    rows = bo3(1, 3, [("Mirage", None, None), ("Nuke", 18, 8)]) + bo3(2, 4, [("Mirage", 20, 9), ("Nuke", 18, 8)])
    q = T.qualify(series(rows), "mirage", "nuke", "kills", "12", 37.5)
    assert q["n"] == 1 and q["left_out"] == {"selected_map_missing_stats": 1}
    hs = T.qualify(series(bo3(3, 3, [("Mirage", 14, 0), ("Nuke", 18, 8)])), "mirage", "nuke", "hs", "12", 10.5)
    assert hs["n"] == 0 and hs["left_out"] == {"selected_map_missing_stats": 1}


def test_left_out_counts_every_series_not_only_the_newest_ten():
    rows = [r for i in range(12) for r in bo3(100 + i, 10 + i, [("Mirage", 20, 9), ("Nuke", 18, 8)])]
    rows += bo3(1, 300, [("Mirage", None, None), ("Nuke", 18, 8)])
    rows += bo3(2, 301, [("Mirage", 20, 9), ("Nuke", 18, 8)], fmt="bo5", won=3, lost=0)
    doc = T.build(rows, TODAY, 7)
    q = T.qualify(doc["series"], "mirage", "nuke", "kills", "12", 37.5, excluded=doc["excluded"])
    assert q["n"] == 10 and q["left_out"] == {"selected_map_missing_stats": 1, "not_bo3": 1}
    assert list(q["left_out"]) == [r for r in T.REASONS if r in q["left_out"]]   # fixed order (the card's order)


def test_series_level_reasons_count_for_a_pair_only_when_both_maps_were_played():
    rows = bo3(1, 3, [("Mirage", 20, 9), ("Nuke", 18, 8), ("Inferno", 15, 5)], won=1, lost=1)      # not finished
    rows += bo3(2, 4, [("Mirage", 20, 9)], fmt="mrg", won=13, lost=7, nums=(1,))                     # a BO1
    doc = T.build(rows, TODAY, 7)
    assert doc["left_out"] == {"cancelled": 1, "not_bo3": 1} and not doc["series"]
    ex = doc["excluded"]
    assert T.qualify([], "mirage", "nuke", "kills", "12", 37.5, excluded=ex)["left_out"] == {"cancelled": 1}
    assert T.qualify([], "mirage", "inferno", "kills", "12", 37.5, excluded=ex)["left_out"] == {"cancelled": 1}   # r5b: any positions
    assert T.qualify([], "mirage", "inferno", "kills", "123", 37.5, excluded=ex)["left_out"] == {"cancelled": 1}
    assert T.qualify([], "mirage", "ancient", "kills", "123", 37.5, excluded=ex)["left_out"] == {}


@pytest.mark.parametrize("scope", ["1", "123", "map1", "maps13", None, "", "maps45"])
def test_only_a_maps_1_2_line_is_ever_compared(scope):
    """period matching: a selected-map total never gets Over / Under / Push or a hit rate against a Map 1, Maps 1-3 or unknown line"""
    rows = ff_series(1, 3, [(1, "Mirage", 20, 9), (2, "Nuke", 18, 8)], [3]) + bo3(2, 4, [("Mirage", 25, 9), ("Nuke", 22, 8), ("Inferno", 9, 2)])
    for line in (37.5, 38, 0.5, 100):
        q = T.qualify(series(rows), "mirage", "nuke", "kills", scope, line)
        assert q["n"] == 2 and not q["comparable"]
        assert all(r["at"] is None for r in q["rows"])
        assert (q["over"], q["under"], q["push"], q["hit_rate"]) == (None, None, None, None)


def _independent_all(rows, a, b, scope):
    """_independent per series (no cap): every qualifying (date, id, total), newest first"""
    by, keep = {}, []
    for r in rows:
        by.setdefault(r[0], []).append(r)
    for rs in by.values():
        keep += _independent(rs, a, b, scope, None)
    return sorted(keep, reverse=True)


def test_the_extract_forfeits_are_identified_unambiguously():
    """every BO3-shaped forfeited series of the 2026-11-05 HLTV extract (282; one player's rows each): the gap holds exactly
    forfeited_maps numbers in all 282; the veto names the forfeited maps in 280; the 2 left are 'forfeit_ambiguous' (7-step
    all-picked vetoes); match 2389824 (player stats on the forfeited map 3) is kept with maps 1 and 2"""
    import collections
    d = json.loads(FF.read_text())
    rows = [tuple(r) for r in d["rows"]]
    by = collections.defaultdict(list)
    for r in rows:
        by[r[0]].append(r)
    assert len(by) == d["series"] == 282
    for mid, rs in by.items():
        f = rs[0]
        gap = set(range(1, f[10] + f[11] + 1)) - set(f[14] or [])
        assert len(gap) == f[13], mid                                          # the gap rule: unambiguous numbers in all 282
    ex = []
    got, skipped = T.series_of(rows, excluded=ex)
    assert len(got) == 280 and skipped == {"forfeit_ambiguous": 2}
    assert sorted(e["id"] for e in ex) == [2389173, 2390481]
    assert collections.Counter(tuple(f["n"] for f in s["ff"]) for s in got) == {(1,): 137, (2,): 84, (3,): 50, (2, 3): 5, (1, 2): 3, (1, 3): 1}
    for s in got:
        assert not {m["n"] for m in s["maps"]} & {f["n"] for f in s["ff"]}
        assert not {m["key"] for m in s["maps"]} & {f["key"] for f in s["ff"]}
    m = [s for s in got if s["id"] == 2389824][0]
    assert [(x["n"], x["key"]) for x in m["maps"]] == [(1, "mirage"), (2, "inferno")] and m["ff"] == [{"n": 3, "key": "dust2"}]
    keys = sorted({x["key"] for s in got for x in s["maps"]})
    n_pairs = 0
    for a in keys:
        for b in keys:
            if a == b:
                continue
            for scope in ("12", "123"):
                q = T.qualify(got, a, b, "kills", scope, 30.5, cap=1000)
                want = _independent_all(rows, a, b, scope)
                assert [(r["date"], r["id"], r["total"], r["prop_maps"]) for r in q["rows"]] == want, (a, b, scope)
                n_pairs += bool(want)
    assert n_pairs > 20


def test_read_on_a_database_without_the_veto_table(monkeypatch):
    cur = Cur(REAL["rows"])
    cur.fail_veto = True
    monkeypatch.setattr(hltv, "_connect", lambda: Con(cur))
    monkeypatch.setattr(hltv, "_player_ids", lambda c, nick, team: [7])
    pid, rows = T._load("x", "y", "2025-11-30")
    assert pid == 7 and rows and "map_vetoes" not in cur.sql[-1] and "mo.source = 'hltv'" in cur.sql[-1] and len(cur.sql) == 2
    cur2 = Cur(REAL["rows"], fail_source=True)
    cur2.fail_veto = True
    monkeypatch.setattr(hltv, "_connect", lambda: Con(cur2))
    T._load("x", "y", "2025-11-30")
    assert "map_vetoes" not in cur2.sql[-1] and "mo.source" not in cur2.sql[-1]


def test_v1_answers_are_never_served():
    assert T._key("JACKZ", "OG")[0] == "htmh2" and T.build([], TODAY, 1)["v"] == 2


def test_review_the_veto_is_read_only_for_rows_of_a_forfeited_series():
    """r5 review: map_vetoes has no index defined in this repo, and the veto subquery runs once per player-map row. It sits
    inside CASE WHEN mo.forfeited_maps > 0, so it is evaluated only for the rows of a forfeited series; every other series
    never needed the veto. The answer is the same when the read returns NULL for those rows (real 284 extract + forfeits)."""
    sql = T._SQL
    assert sql.count("map_vetoes") == 1 and "CASE WHEN mo.forfeited_maps > 0 THEN " + T._VETO_SQL + " END" in sql
    assert sql.replace(T._VETO_SQL, "NULL").count("map_vetoes") == 0            # the no-veto-table fallback still applies
    ff = json.loads((Path(__file__).parent / "fixtures" / "tmh_forfeits_extract.json").read_text())["rows"]
    for rows in (REAL["rows"], ff):
        guarded = [list(r[:15]) + [r[15] if (r[13] or 0) > 0 else None] for r in rows]
        ex1, ex2 = [], []
        assert T.series_of(rows, excluded=ex1) == T.series_of(guarded, excluded=ex2) and ex1 == ex2


# ---------------------------------------------------------------- r5b (owner 2026-11-30): selected-map positions
POS = Path(__file__).parent / "fixtures" / "tmh_positions_extract.json"


def test_a_maps_1_3_row_is_shown_but_not_compared_and_not_in_the_hit_rate():
    """a Maps 1-2 prop, the pair at maps 1 + 3: the row is shown with its map numbers and total, '—' result, outside every count;
    its total equal to the line is never a push and a total above the line is never an Over"""
    s = series(bo3(1, 3, [("Mirage", 20, 9), ("Inferno", 15, 6), ("Nuke", 19, 7)]))     # 39 at maps 1 + 3
    for line in (39, 30.5, 45.5):
        q = T.qualify(s, "mirage", "nuke", "kills", "12", line)
        assert q["n"] == 1 and q["comparable"] and q["rows"][0]["total"] == 39
        assert (q["rows"][0]["an"], q["rows"][0]["bn"], q["rows"][0]["at"], q["rows"][0]["prop_maps"]) == (1, 3, None, False)
        assert (q["over"], q["under"], q["push"], q["hit_rate"]) == (0, 0, 0, None), line
        assert (q["prop_maps"], q["other_positions"], q["avg"], q["median"], q["ctx_avg"], q["ctx_median"]) == (0, 1, None, None, "39.0", "39.0")
    q = T.qualify(s, "inferno", "nuke", "kills", "12", 30.5)                            # maps 2 + 3
    assert q["rows"][0]["at"] is None and (q["rows"][0]["an"], q["rows"][0]["bn"]) == (2, 3) and q["over"] == 0


def test_mixed_rows_keep_newest_first_and_count_only_the_compared_rows():
    rows = (bo3(1, 1, [("Nuke", 20, 9), ("Inferno", 9, 2), ("Mirage", 20, 9)])          # 40, maps 1 + 3: context
            + bo3(2, 2, [("Mirage", 18, 9), ("Nuke", 18, 8)])                           # 36, maps 1 + 2: Under 37.5
            + bo3(3, 3, [("Ancient", 9, 2), ("Mirage", 19, 9), ("Nuke", 21, 8)])        # 40, maps 2 + 3: context
            + bo3(4, 4, [("Nuke", 21, 9), ("Mirage", 19, 9), ("Ancient", 7, 2)])        # 40, maps 1 + 2: Over
            + bo3(5, 5, [("Mirage", 20, 9), ("Nuke", 17, 9)]))                          # 37 maps 1 + 2: Under
    q = T.qualify(series(rows), "mirage", "nuke", "kills", "12", 37.5)
    assert [(r["id"], r["at"]) for r in q["rows"]] == [(1, None), (2, "Under"), (3, None), (4, "Over"), (5, "Under")]
    assert (q["n"], q["prop_maps"], q["other_positions"]) == (5, 3, 2)
    assert (q["over"], q["under"], q["push"], q["hit_rate"]) == (1, 2, 0, "33.3")
    assert (q["avg"], q["median"]) == ("37.7", "37.0")                                 # (36 + 40 + 37) / 3: the compared series
    assert (q["ctx_avg"], q["ctx_median"]) == ("40.0", "40.0")


def test_the_cap_counts_rows_shown_so_context_rows_take_slots():
    """newest first, at most 10 rows shown whatever their positions: 6 newest context + 6 older compared -> 6 + 4 shown"""
    rows = [r for i in range(6) for r in bo3(100 + i, 1 + i, [("Mirage", 20, 9), ("Inferno", 9, 2), ("Nuke", 19, 7)])]
    rows += [r for i in range(6) for r in bo3(200 + i, 20 + i, [("Mirage", 20, 9), ("Nuke", 19, 7)])]
    q = T.qualify(series(rows), "mirage", "nuke", "kills", "12", 38.5)
    assert q["n"] == 10 and (q["prop_maps"], q["other_positions"]) == (4, 6)
    assert [r["id"] for r in q["rows"]] == [100, 101, 102, 103, 104, 105, 200, 201, 202, 203]
    assert (q["over"], q["under"], q["push"]) == (4, 0, 0) and q["hit_rate"] == "100.0"


def test_a_whole_line_context_total_is_never_a_push():
    rows = bo3(1, 1, [("Mirage", 20, 9), ("Inferno", 9, 2), ("Nuke", 18, 7)]) + bo3(2, 2, [("Mirage", 20, 9), ("Nuke", 18, 7)])
    q = T.qualify(series(rows), "mirage", "nuke", "kills", "12", 38)
    assert [r["at"] for r in q["rows"]] == [None, "Push"] and q["push"] == 1 and q["hit_rate"] is None


@pytest.mark.parametrize("scope", ["1", "123"])
def test_map_1_and_maps_1_3_props_show_no_result_anywhere(scope):
    rows = (bo3(1, 1, [("Mirage", 20, 9), ("Nuke", 18, 8)]) + bo3(2, 2, [("Mirage", 22, 10), ("Inferno", 15, 6), ("Nuke", 19, 7)])
            + bo3(3, 3, [("Ancient", 12, 5), ("Mirage", 16, 6), ("Nuke", 25, 11)]))
    q = T.qualify(series(rows), "mirage", "nuke", "kills", scope, 38.5)
    assert q["n"] == 3 and not q["comparable"] and all(r["at"] is None and not r["prop_maps"] for r in q["rows"])
    assert (q["over"], q["under"], q["push"], q["hit_rate"], q["prop_maps"]) == (None, None, None, None, 0)
    assert q["avg"] == T.half_up(38 + 41 + 41, 3) and q["ctx_avg"] is None


def test_positions_extract_matches_an_independent_count():
    """every 20th completed 2-1 BO3 of the HLTV extract (205 real series): for every ordered pair of its maps, both scopes, the
    rows, the compared flag (pair = maps 1 and 2), Over / Under / Push and the averages equal a count straight from the raw rows"""
    d = json.loads(POS.read_text())
    rows = [tuple(r) for r in d["rows"]]
    got, skipped = T.series_of(rows)
    assert len(got) == d["series"] == 205 and skipped == {}
    keys = sorted({m["key"] for s in got for m in s["maps"]})
    kinds = {"mixed": 0, "context_only": 0, "compared_only": 0}
    for a in keys:
        for b in keys:
            if a == b:
                continue
            for scope in ("12", "123"):
                q = T.qualify(got, a, b, "kills", scope, 33.5, cap=1000)
                want = _independent_all(rows, a, b, scope)
                assert [(r["date"], r["id"], r["total"], r["prop_maps"]) for r in q["rows"]] == want, (a, b, scope)
                cmp = [w[2] for w in want if w[3]]
                if scope == "12":
                    assert (q["over"], q["under"], q["push"]) == (sum(t > 33.5 for t in cmp), sum(t < 33.5 for t in cmp), 0)
                    assert (q["prop_maps"], q["other_positions"]) == (len(cmp), len(want) - len(cmp))
                    if cmp and len(cmp) < len(want):
                        kinds["mixed"] += 1
                    elif want and not cmp:
                        kinds["context_only"] += 1
                    elif cmp:
                        kinds["compared_only"] += 1
    assert all(kinds.values()) and kinds["mixed"] > 20, kinds
