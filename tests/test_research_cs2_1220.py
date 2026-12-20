"""research-1220 CS2 research data layer (research_core / research_cs2 / research_api) on the 2026-11-05 HLTV extract fixture
(tests/fixtures/research_cs2_fixture.json.gz: ZywOo's 12 months, the league defense aggregate, every player against Aurora).

- the gamelog carries every split field; HS rows follow the 0-with-12+-kills rule; finish ranks and team kills are consistent;
- the split chance with no filter is EXACTLY the official chance (kills normal and headshot beta-binomial), at the line and at a
  stepper line; a filter moves it; under 8 maps is flagged thin;
- Role, Defense (rule, rank, labels), tiers, Similar (past lines, model miss), odds buckets, exact-score derivation;
- routes: flag off = the unknown-route answer byte for byte; members only; the board row's own player; /line bytes unchanged;
  700 concurrent members = one HLTV read."""
import gzip
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pytest

import dist_view
import line_chance
import research_cache
import research_core as rc
import research_cs2 as R

FX = json.load(gzip.open(Path(__file__).parent / "fixtures" / "research_cs2_fixture.json.gz", "rt", encoding="utf-8"))
AS_OF = date.fromisoformat(FX["as_of"])


def _x(line=38.5, lam=40.2, prop="kills", scope="12", **kw):
    if prop == "hs":
        dist = {"kind": "hs_bb", "lam_kills": lam, "hs_per_kill": 0.42, "scope": scope, "c": 1.457}
    else:
        dist = {"kind": "normal", "lam": lam, "sd": round(1.457 * lam ** 0.5, 4)}
    pmf = dist_view.pmf(dist)
    o, u, q = line_chance._three(pmf, line)
    mean = sum(k * v for k, v in pmf.items())
    side, pm = line_chance._cs2_side(o, u, prop, mean, line)
    p = round(pm, 3) if side == "over" else round(1 - pm, 3)
    x = {"id": "pp:1", "nick": FX["nick"], "player": FX["nick"], "team_name": FX["team"], "opp_name": FX["opp"]["name"], "prop": prop,
         "scope": scope, "line": line, "graded_line": line, "dist": dist, "model_outcomes": {"over": o, "under": u, "push": q}, "p": p,
         "side": "More" if side == "over" else "Less", "perf_on": True, "bo": 3, "match_id": "hltv:1"}
    x.update(kw)
    return x


@pytest.fixture(scope="module")
def base():
    return R.build_player(FX["pid"], FX["rows"], FX["mates"], FX["ranks"], AS_OF)


@pytest.fixture(scope="module")
def league():
    return R.build_league(FX["league"]["def"], FX["league"]["events"], FX["league"]["ranks"], AS_OF)


# ---------------------------------------------------------------------------------------------------------- gamelog

def test_gamelog_rows_carry_every_split_field(base, league):
    gl = R.gamelog(base, _x(), 38.5, 0.6, {}, league["tiers"])
    s = gl["series"]
    assert len(s) == 86 and [r["date"] for r in s] == sorted((r["date"] for r in s), reverse=True)
    need = {"id", "date", "event", "tier", "env", "bo", "opp", "opp_rank", "result", "score", "maps_won", "maps_lost", "maps_played",
            "win_p", "rounds", "high_round", "blowout", "values", "maps"}
    assert all(need <= set(r) for r in s)
    assert gl["map_fields"] == list(R.FIELDS_MAP) and all(len(m) == len(R.FIELDS_MAP) for r in s for m in r["maps"])
    assert gl["rules"]["high_round"] == R.HIGH_ROUND_RULE and "hit rate" not in json.dumps(gl).lower()
    assert len(json.dumps(gl)) <= rc.PAYLOAD_BUDGET
    for r in s:
        for m in r["maps"]:
            n, key, k, d, a, hs, adr, kast, rating, rounds, own, opp, team_k, fin, ot, blow = m
            assert hs is None or (k is not None and hs <= k and not (hs == 0 and k >= 12))
            assert fin is None or 1 <= fin <= 5
            assert team_k is None or k is None or team_k >= k
            assert ot == (rounds is not None and rounds > 24) and blow == (abs(own - opp) >= 8)
        v = r["values"]
        if "kills:12" in v:
            assert v["kills:12"] == sum(m[2] for m in r["maps"] if m[0] in (1, 2))
    # missing never shown as 0: a series without map 3 has no Maps 1-3 value at all
    assert any("kills:123" not in r["values"] for r in s)


def test_tiers_and_ranks_follow_the_stated_rules(league):
    assert league["tiers"][rc.norm("PGL Masters Bucharest 2026")] == "S"
    assert set(league["tiers"].values()) <= {"S", "A", "B", "C", "D"}
    assert R.tier_of(12) == "S" and R.tier_of(13) == "A" and R.tier_of(121) == "D" and R.tier_of(None) is None
    idx = R._rank_index([(1, "2026-10-01", 5), (1, "2026-10-08", 3)])
    assert R.rank_at(idx, 1, "2026-10-07") == 5 and R.rank_at(idx, 1, "2026-09-01") is None
    assert R.rank_at(idx, 1, "2026-09-01", later=True) == 5


# ---------------------------------------------------------------------------------------------------------- split

@pytest.mark.parametrize("prop,line,lam", [("kills", 38.5, 40.2), ("kills", 36.0, 34.9), ("hs", 15.5, 38.0)])
def test_split_without_filters_is_exactly_the_official_chance(base, prop, line, lam):
    x = _x(line=line, lam=lam, prop=prop)
    sp = R.split(base, x, {}, None, {}, {}, AS_OF)
    c = sp["split_chance"]
    assert c["available"] and c["form_ratio"] == 1.0
    assert c["side"] == c["official"]["side"] and c["p_side"] == c["official"]["p_side"] == x["p"]
    for step in (line - 2, line + 1):                      # the stepper: the same as line_chance at that line
        sp2 = R.split(base, x, {"line": str(step)}, None, {}, {}, AS_OF)
        ref = line_chance.cs2_at(x, step)
        assert sp2["split_chance"]["p_side"] == ref["p_side"] and sp2["split_chance"]["side"] == ref["side"]


def test_split_filters_move_the_sample_and_the_chance(base):
    x = _x()
    all_ = R.split(base, x, {}, None, {}, {}, AS_OF)
    lan = R.split(base, x, {"env": "lan", "last": "20"}, None, {}, {}, AS_OF)
    assert lan["n"] == 20 and lan["of"] == all_["of"] and lan["filters"] == {"env": "lan", "last": "20"}
    assert lan["split_chance"]["p_side"] != all_["split_chance"]["p_side"]
    thin = R.split(base, x, {"won": "0", "since": "2026-09-01"}, None, {}, {}, AS_OF)
    assert thin["maps"] < rc.MIN_SPLIT_MAPS and thin["thin"] is True and thin["split_chance"]["thin"] is True
    hist = R.split(base, x, {"stat": "hs:12", "lo": "10", "hi": "14"}, None, {}, {}, AS_OF)
    assert all(9 < r[0] <= 14 or r[1] >= 10 for r in hist["histogram"]) and hist["slider_market"] == "hs:12" and "line_market" in hist


def test_split_without_a_verified_distribution_has_no_chance(base):
    x = _x()
    x["model_outcomes"] = {"over": 0.9, "under": 0.1, "push": 0.0}       # not the distribution behind the printed chance
    c = R.split(base, x, {}, None, {}, {}, AS_OF)["split_chance"]
    assert c == {"available": False, "reason": "Grader's saved distribution for this line is not available."}


def test_parse_filters_is_canonical_and_drops_junk():
    f = rc.parse_filters({"bo": "3,1,x", "env": "LAN", "winp_lo": "0.4", "rank_hi": "nan", "opp": "Team <script>", "since": "2026-1-1",
                          "last": "10", "no_high": "1", "stat": "evil"}, R.MARKETS)
    assert f == {"bo": (1, 3), "env": "lan", "winp_lo": 0.4, "last": "10", "no_high": True}
    assert rc.filter_key(f) == rc.filter_key(dict(reversed(list(f.items()))))


# ---------------------------------------------------------------------------------------------------------- role / defense

def test_role_block(base):
    ro = R.role(base, _x(), 38.5, 0.62, AS_OF)
    lst = ro["team_kill_share"]
    assert [e["share"] for e in lst] == sorted((e["share"] for e in lst), reverse=True)
    assert ro["spot"] == 1 and lst[0]["me"] and ro["of"] == len(lst)
    assert sum(ro["finish"][str(i)] for i in range(1, 6)) == ro["finish"]["n"] == ro["maps"]
    wl = ro["wins_losses"]
    assert ro["if_win_lose"]["expected"] == round(0.62 * wl["win"]["avg"] + 0.38 * wl["loss"]["avg"], 1)
    assert set(ro["per_map"]) <= {"ancient", "anubis", "cache", "dust2", "inferno", "mirage", "nuke", "train", "overpass", "vertigo"}
    assert R.role(base, _x(), 38.5, None, AS_OF)["if_win_lose"]["expected"] is None      # no price: no blend, never a guess


def test_defense_table_rule(league):
    t = league["defense"]["teams"]
    lg = league["defense"]["league"]["kills"]
    for k, e in t.items():
        s = e["stats"]["kills"]
        if e["maps"] < rc.DEFENSE_MIN_MAPS:
            assert s["rank"] is None and s["label"] is None
            continue
        assert s["label"] == ("Soft" if s["pct"] >= 5 else "Tough" if s["pct"] <= -5 else "Neutral")
        assert s["pct"] == round(100 * (s["allowed"] - lg) / lg, 1) or abs(s["pct"] - 100 * (s["allowed"] - lg) / lg) < 0.2
    rk = R.rankings(league, "kills")
    assert [r["rank"] for r in rk["teams"]] == list(range(1, len(rk["teams"]) + 1))
    assert rk["teams"][0]["allowed"] >= rk["teams"][-1]["allowed"] and set(rk["teams"][0]["spider"]) == set(R.STATS)
    d = R.defense_for(league, FX["opp"]["name"], "hs")
    assert d["stat"] == "hs" and d["focus"] == d["stats"]["hs"]
    rows = [("prizepicks", "pp:1", _x(), {"scout": {"side": "over", "p_side": 0.57, "grade": "B"}}),
            ("prizepicks", "pp:2", _x(opp_name=rk["teams"][0]["team"]), {"scout": {"side": "over", "p_side": 0.6, "grade": "B+"}})]
    soft = R.softest_tonight(league, rows)
    assert soft[0]["id"] == "pp:2" and soft[0]["label"] == "Soft"


# ---------------------------------------------------------------------------------------------------------- similar / odds / matchup

def test_similar_lines_and_model_miss(monkeypatch):
    research_cache.clear()
    monkeypatch.setattr(R, "OPP_LOADER", lambda o, s: (FX["opp"]["id"], FX["opp"]["rows"]))
    od = R.opponent_rows(FX["opp"]["name"], AS_OF)
    sid = od["series"][0]["id"]
    who = od["series"][0]["player"]
    picks = [{"player": who, "prop": "kills", "scope": "12", "line": 20.5, "line_type": "standard", "lambda": 22.0, "actual": 25,
              "match_slug": f"hltv-{sid}"},
             {"player": who, "prop": "kills", "scope": "12", "line": 18.5, "line_type": "goblin", "lambda": 22.0, "actual": 25,
              "match_slug": f"hltv-{sid}"}]
    si = R.similar(_x(), od, {sid: (od["series"][0]["team"], FX["opp"]["name"], 0.7)}, picks, 0.6)
    row = next(r for r in si["rows"] if r["id"] == sid and r["player"] == who)
    assert row["line"] == 20.5 and row["projection"] == 22.0 and row["win_p"] == 0.7
    assert row["vs_line"] == (None if row["value"] is None else "over" if row["value"] > 20.5 else "under" if row["value"] < 20.5 else "push")
    assert si["model_vs_team"] == {"n": 1, "avg_miss": 3.0, "direction": "undershot", "basis": si["model_vs_team"]["basis"]}
    spots = [r["spot"] for r in si["rows"] if r["id"] == sid and r["spot"] is not None]
    assert sorted(spots)[0] == 1


def test_odds_buckets_and_record_and_scores(base):
    mids = [s["id"] for s in base["series"]]
    prices = {m: (FX["team"], "Other", p) for m, p in zip(mids, [0.1, 0.3, 0.5, 0.7, 0.9] * 30)}
    out = R.by_odds(base, _x(), 0.72, prices)
    assert out["tonight_bucket"] == "60-80%" and sum(b["tonight"] for b in out["buckets"]) == 1
    assert out["coverage"]["with_price"] == sum(b["n"] for b in out["buckets"]) > 0
    m = R.matchup(_x(), base, {"p_team": 0.72}, prices)
    assert m["exact_score"]["available"] is False and m["record_at_odds"]["n"] > 0
    assert all(abs(s["win_p"] - 0.72) <= 0.1 for s in m["record_at_odds"]["series"])
    sc = rc.series_scores(0.5, 3)
    assert sc["scores"]["2-0"] == sc["scores"]["0-2"] == 0.25 and sc["expected_maps"] == 2.5
    p = rc.series_scores(0.8, 3)
    assert abs(p["p_map"] ** 2 * (3 - 2 * p["p_map"]) - 0.8) < 2e-4 and p["expected_maps"] < 2.5
    assert abs(sum(rc.series_scores(0.65, 5)["scores"].values()) - 1) < 1e-3
    assert rc.no_vig([1.5, 2.6], "decimal") == [round((1 / 1.5) / (1 / 1.5 + 1 / 2.6), 4), round((1 / 2.6) / (1 / 1.5 + 1 / 2.6), 4)]


# ---------------------------------------------------------------------------------------------------------- routes (real Handler)

def _shift(rows, idx, days):
    out = []
    for r in rows:
        r = list(r)
        r[idx] = (date.fromisoformat(str(r[idx])[:10]) + timedelta(days=days)).isoformat()
        out.append(r)
    return out


DELTA = (date.today() - timedelta(days=2) - AS_OF).days


def _loader(nick, team, since):
    return FX["pid"], _shift(FX["rows"], 1, DELTA), FX["mates"], _shift(FX["ranks"], 1, DELTA)


@pytest.fixture
def routes(monkeypatch, tmp_path):
    research_cache.clear()
    R.league_reset()
    monkeypatch.setattr(R, "LOADER", _loader)
    monkeypatch.setattr(R, "LEAGUE_LOADER", lambda a, b: (FX["league"]["def"], _shift(FX["league"]["events"], 1, DELTA),
                                                          _shift(FX["league"]["ranks"], 1, DELTA)))
    monkeypatch.setattr(R, "OPP_LOADER", lambda o, s: (FX["opp"]["id"], _shift(FX["opp"]["rows"], 1, DELTA)))
    monkeypatch.setattr(R, "PRICES_LOADER", lambda: [])
    monkeypatch.setattr(R, "PICKS_LOADER", lambda slugs: [])
    monkeypatch.setattr(R, "_league_path", lambda: str(tmp_path / "league" / "league.json"))
    monkeypatch.setattr(R, "FORM_LOADER", lambda team: {"team_id": 1, "series": [], "roster": [], "lineup": []})
    yield
    research_cache.clear()
    R.league_reset()


from tests.test_upgrade_browser import env  # noqa: E402,F401
from tests.test_v3_player_maps import _get, _cs2_row  # noqa: E402


def _graded(env):
    book, rid = _cs2_row(env)
    row = next(r for r in env.rows if r["id"] == rid)
    x = _x(line=row["line"], lam=40.2)
    row.update(dist=x["dist"], model_outcomes=x["model_outcomes"], p=x["p"], side=x["side"], perf_on=True)
    return book, rid


TABS = ("gamelog", "role", "defense", "form", "similar", "odds", "matchup", "maps")


def test_flag_off_is_the_unknown_route_byte_for_byte(env, routes, monkeypatch):
    monkeypatch.setenv("RESEARCH_TABS_1220", "0")
    book, rid = _graded(env)
    b = _get(env, f"/api/upgrade/no-such-route?sport=cs2&book={book}&id={rid}")
    for path in ("research", "research-split", "defense-rankings"):
        assert _get(env, f"/api/upgrade/{path}?sport=cs2&book={book}&id={rid}&tab=gamelog") == b


def test_routes_members_only_board_row_and_every_tab(env, routes, monkeypatch):
    monkeypatch.delenv("RESEARCH_TABS_1220", raising=False)
    seen = []

    def loader(nick, team, since):
        seen.append(nick)
        return _loader(nick, team, since)
    monkeypatch.setattr(R, "LOADER", loader)
    book, rid = _graded(env)
    R.league(block=True)
    path = f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab=gamelog&nick=s1mple"
    assert _get(env, path, cookie=False)[0] in (401, 404) and not seen
    st, body = _get(env, path)
    assert st == 200, body
    assert seen == ["vargo"]
    for tab in TABS:
        st, body = _get(env, f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab={tab}")
        assert st == 200, (tab, body[:300])
        doc = json.loads(body)
        assert "hit rate" not in body.decode().lower()
    assert _get(env, f"/api/upgrade/research?sport=cs2&book={book}&id=pp:nope&tab=role")[0] == 404
    assert _get(env, f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab=nope")[0] == 404
    st, body = _get(env, f"/api/upgrade/research-split?sport=cs2&book={book}&id={rid}")
    sp = json.loads(body)
    assert st == 200 and sp["split_chance"]["available"] and sp["split_chance"]["p_side"] == sp["split_chance"]["official"]["p_side"]
    st, body = _get(env, f"/api/upgrade/research-split?sport=cs2&book={book}&id={rid}&env=lan&last=10")
    assert st == 200 and json.loads(body)["n"] <= 10
    st, body = _get(env, "/api/upgrade/defense-rankings?sport=cs2&stat=kills")
    dr = json.loads(body)
    assert st == 200 and dr["teams"] and "softest_tonight" in dr
    assert _get(env, "/api/upgrade/defense-rankings?sport=cs2&stat=evil")[0] == 404


def test_hltv_down_is_503_never_data(env, routes, monkeypatch):
    def down(*a):
        raise TimeoutError("timed out")
    monkeypatch.setattr(R, "LOADER", down)
    book, rid = _graded(env)
    st, body = _get(env, f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab=gamelog")
    assert st == 503 and b"research_unavailable" in body


def test_line_doc_bytes_unchanged_by_the_flag(env, routes, monkeypatch):
    import server
    book, rid = _graded(env)
    path = f"/api/upgrade/line?sport=cs2&book={book}&id={rid}"
    monkeypatch.setenv("RESEARCH_TABS_1220", "0")
    off = _get(env, path)
    server._RESULTS.clear()
    monkeypatch.setenv("RESEARCH_TABS_1220", "1")
    on = _get(env, path)
    assert off[0] == on[0] == 200 and json.loads(off[1]) == json.loads(on[1])


def test_700_concurrent_members_one_read(env, routes, monkeypatch):
    calls = []

    def loader(nick, team, since):
        calls.append(1)
        time.sleep(0.4)
        return _loader(nick, team, since)
    monkeypatch.setattr(R, "LOADER", loader)
    book, rid = _graded(env)
    paths = [f"/api/upgrade/research?sport=cs2&book={book}&id={rid}&tab={t}" for t in ("gamelog", "role", "odds", "matchup")]
    # (the split route is rate-limited per member - SPLIT_PER_MIN - and this test's 700 requests share one member cookie)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=64) as ex:
        res = list(ex.map(lambda i: _get(env, paths[i % len(paths)]), range(700)))
    took = time.time() - t0
    bad = [s for s, _ in res if s != 200]
    assert len(bad) <= 0, bad[:5]
    assert len(calls) == 1, len(calls)
    print(f"700 members over 4 research tabs: {took:.2f}s, one HLTV read")
