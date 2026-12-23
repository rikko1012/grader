"""research-1220 CS2 research data layer (research_core / research_cs2 / research_api) on the 2026-11-05 HLTV extract fixture
(tests/fixtures/research_cs2_fixture.json.gz: ZywOo's 12 months, the league defense aggregate, every player against Aurora).

- the gamelog carries every split field; HS rows follow the 0-with-12+-kills rule; finish ranks and team kills are consistent;
- the split chance with no filter is EXACTLY the official chance (kills normal and headshot beta-binomial), at the line and at a
  stepper line; a filter moves it; under 8 maps is flagged thin;
- Role, Defense (rule, rank, labels), tiers, Similar (past lines, model miss), odds buckets, exact-score derivation;
- routes: tests/test_research_routes_1220.py."""
import gzip
import json
import re
from datetime import date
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


def test_postgres_types_give_plain_json_numbers():
    """psycopg returns date / Decimal / bool, not the fixture's strings and floats: every builder must give plain JSON numbers."""
    from decimal import Decimal

    def pg(row, dates=(), decs=()):
        row = list(row)
        for i in dates:
            if isinstance(row[i], str):
                row[i] = date.fromisoformat(row[i][:10])
        for i in decs:
            if isinstance(row[i], float):
                row[i] = Decimal(str(row[i]))
        return row
    b = R.build_player(FX["pid"], [pg(r, (1,), (15, 16, 17)) for r in FX["rows"]], FX["mates"], [pg(r, (1,)) for r in FX["ranks"]], AS_OF)
    lg = R.build_league([pg(r, (), (4, 6, 8, 10, 12)) for r in FX["league"]["def"]], [pg(r, (1,)) for r in FX["league"]["events"]],
                        [pg(r, (1,)) for r in FX["league"]["ranks"]], AS_OF)
    strict = lambda o: (_ for _ in ()).throw(TypeError(type(o).__name__))    # noqa: E731 - any non-JSON type fails the test
    x = _x()
    for doc in (R.gamelog(b, x, 38.5, 0.6, {}, lg["tiers"]), R.role(b, x, 38.5, 0.6, AS_OF), R.split(b, x, {"env": "lan"}, 0.6, {}, lg["tiers"], AS_OF),
                R.rankings(lg, "hs"), R.defense_for(lg, FX["opp"]["name"], "kills")):
        json.dumps(doc, default=strict)
    assert R.gamelog(b, x, 38.5, 0.6, {}, lg["tiers"])["series"][0]["maps"][0][6] == 57.4


# ---------------------------------------------------------------------------------------------------------- split

@pytest.mark.parametrize("prop,line,lam,step3", [("kills", 38.5, 40.2, None), ("kills", 36.0, 34.9, None), ("hs", 15.5, 38.0, None),
                                                 ("hs", 15.5, 45.0, [0.72538, 0.0])])
def test_split_without_filters_is_exactly_the_official_chance(base, prop, line, lam, step3):
    x = _x(line=line, lam=lam, prop=prop)
    if step3:                                              # a perf-cm3 grade: the printed chance has cm-3's step after the distribution
        import cs2_cm3
        o, u = x["model_outcomes"]["over"], x["model_outcomes"]["under"]
        pm = cs2_cm3.apply(o / (o + u), step3)
        x["dist"]["log_odds"], old = step3, x["p"]
        x["p"] = round(max(pm, 1 - pm), 3)
        assert x["p"] < old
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
    opp = FX["opp"]["name"]
    team = od["series"][0]["team"]
    slug = f"hltv-{sid}"
    picks = [{"player": who, "team": team, "opponent": opp, "prop": "kills", "scope": "12", "line": 20.5, "line_type": "standard",
              "lambda": 22.0, "actual": 25, "match_slug": slug, "book": "prizepicks"},
             {"player": who, "team": team, "opponent": opp, "prop": "kills", "scope": "12", "line": 18.5, "line_type": "goblin",
              "lambda": 22.0, "actual": 25, "match_slug": slug, "book": "prizepicks"}]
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


def test_model_miss_counts_this_market_once_and_only_players_facing_the_team(monkeypatch):
    """Review finding 2: one relevant kills Maps 1-2 pick (+2) beside a second book's copy, a headshot line, a Map 1 line and the
    opponent's own player gave n=4, -5.5 "overshot". The answer is n=1, +2.0 "undershot"."""
    research_cache.clear()
    monkeypatch.setattr(R, "OPP_LOADER", lambda o, s: (FX["opp"]["id"], FX["opp"]["rows"]))
    od = R.opponent_rows(FX["opp"]["name"], AS_OF)
    sid, who, team = od["series"][0]["id"], od["series"][0]["player"], od["series"][0]["team"]
    opp, slug = FX["opp"]["name"], f"hltv-{od['series'][0]['id']}"
    row = {"player": who, "team": team, "opponent": opp, "prop": "kills", "scope": "12", "line": 30.5, "line_type": "standard",
           "lambda": 30.0, "actual": 32, "match_slug": slug, "book": "prizepicks"}
    picks = [row, dict(row, book="underdog", line=31.5),                                   # the same pick, another book
             dict(row, prop="hs", line=12.5, **{"lambda": 20.0, "actual": 9}),            # another market
             dict(row, scope="1", line=15.5, **{"lambda": 25.0, "actual": 10}),           # another map scope
             dict(row, player="their_own", team=opp, opponent=team, **{"lambda": 40.0, "actual": 20})]   # the opponent's own player
    m = R.similar(_x(), od, {}, picks, 0.6)["model_vs_team"]
    assert m["n"] == 1 and m["avg_miss"] == 2.0 and m["direction"] == "undershot"
    assert R.similar(_x(prop="hs", line=15.5, lam=38.0), od, {}, picks, 0.6)["model_vs_team"]["n"] == 1      # the hs pick alone
    assert R.similar(_x(), od, {}, [], 0.6)["model_vs_team"] == dict(m, n=0, avg_miss=None, direction=None)
    # a series with no stored score has no result, never an "L"
    od2 = {"series": [dict(od["series"][0], won=None, lost=None)]}
    assert all(r["result"] is None for r in R.similar(_x(), od2, {}, [], 0.6)["rows"])


# ---------------------------------------------------------------------------------------------------------- split chance shrinkage

@pytest.mark.parametrize("q", [{"opp": "Nobody FC"}, {"since": "2027-01-01"}, {"bo": "1"}])
def test_a_filter_that_keeps_no_maps_gives_no_chance(base, q):
    """Review blocker: a filter keeping 0 series answered Under 78.0% (ratio 0.7742: the league average)."""
    for x in (_x(), _x(line=15.5, lam=38.0, prop="hs")):
        sp = R.split(base, x, q, None, {}, {}, AS_OF)
        assert sp["n"] == 0 and sp["split_chance"] == {"available": False, "reason": "No maps for this line in the filtered sample."}


def test_split_chance_shrinks_toward_the_player_not_the_league(base):
    rows = R.series_rows(base, "12")
    assert R.form_ratio(rows, rows, AS_OF)[:2] == (1.0, 1.0)
    assert R.form_ratio(rows, list(rows), AS_OF)[:2] == (1.0, 1.0)

    def raw_kpr(series):
        k = sum(m[2] for s in series for m in s["maps"] if m[2] is not None and m[9])
        r = sum(m[9] for s in series for m in s["maps"] if m[2] is not None and m[9])
        return k / r
    own = raw_kpr(rows)
    hot = [s for s in rows if s["maps"] and raw_kpr([s]) > own * 1.1][:6]
    cold = [s for s in rows if s["maps"] and raw_kpr([s]) < own * 0.9][:6]
    assert hot and cold
    assert R.form_ratio(rows, hot, AS_OF)[0] > 1.0 > R.form_ratio(rows, cold, AS_OF)[0]
    # one series at exactly the player's own rate moves nothing much: small filters centre on 1, not on the league average
    ratios = [R.form_ratio(rows, [s], AS_OF)[0] for s in rows if s["maps"]]
    assert 0.97 < sum(ratios) / len(ratios) < 1.03 and min(ratios) > 0.85 and max(ratios) < 1.15


def test_split_chance_maps_and_thin_follow_the_summary(base):
    for q in ({"rank_hi": "10", "no_high": "1"}, {"won": "0", "since": "2026-09-01"}, {"env": "lan", "last": "20"}, {"last": "5"}):
        sp = R.split(base, _x(), q, None, {}, {}, AS_OF)
        c = sp["split_chance"]
        assert c["maps"] == sp["maps"] and c["thin"] == sp["thin"], q
        assert not re.search(r"\b(he|him|his|she|her|hers)\b", c["basis"], re.I)


# ---------------------------------------------------------------------------------------------------------- prices / form / matchup

def test_prices_are_the_market_baseline_before_the_start(tmp_path, monkeypatch):
    """Review finding 4: the shadow candidate shares the baseline's logged_ts; a row logged after the start must not count."""
    import sqlite3
    import moneyline
    db = tmp_path / "ml.db"
    con = sqlite3.connect(db)
    con.executescript(moneyline._SCHEMA)
    rows = [("hltv:1", moneyline.MODEL_VERSION, "2026-11-01T10:00:00.000000Z", 0.60, "2026-11-01T12:00:00Z"),
            ("hltv:1", moneyline.MODEL_VERSION, "2026-11-01T11:30:00.000000Z", 0.62, "2026-11-01T12:00:00Z"),
            ("hltv:1", "ml-candidate-1", "2026-11-01T11:30:00.000000Z", 0.99, "2026-11-01T12:00:00Z"),
            ("hltv:1", moneyline.MODEL_VERSION, "2026-11-01T12:30:00.000000Z", 0.80, "2026-11-01T12:00:00Z"),     # after the start
            ("hltv:2", moneyline.MODEL_VERSION, "2026-11-02T09:00:00.000000Z", 0.40, None),                       # no start
            ("hltv:3", moneyline.MODEL_VERSION, "2026-11-03T09:00:00.000000Z", 0.30, "2026-11-03T10:00:00+00:00"),
            ("hltv:3", moneyline.MODEL_VERSION, "2026-11-03T09:40:00.000000Z", 0.35, "2026-11-03T09:30:00+00:00")]  # moved earlier
    for mid, mv, at, p, st in rows:
        con.execute("INSERT INTO ml_forecasts (match_id, model_version, logged_ts, prob_a, team_a, team_b, start) VALUES (?,?,?,?,?,?,?)",
                    (mid, mv, at, p, "Vitality", "Aurora", st))
    con.commit()
    con.close()
    monkeypatch.setattr(moneyline, "db_path", lambda: db)
    monkeypatch.setattr(R, "date", type("D", (), {"today": staticmethod(lambda: date(2026, 12, 1)), "fromisoformat": date.fromisoformat}))
    got = {r[0]: r[3] for r in R._load_prices()}
    assert got == {"hltv:1": 0.62, "hltv:3": 0.30}


def test_team_form_never_shows_a_missing_score_as_a_value(monkeypatch):
    research_cache.clear()
    raw = {"team_id": 7, "roster": [], "lineup": [], "series": [
        {"id": 1, "team1_id": 7, "team1": {"name": "A"}, "team2": {"name": "B"}, "team1_score": None, "team2_score": None,
         "start_date": "2026-11-01", "games": [{"map_name": "de_nuke", "number": 1, "winner_team_clan": {}, "winner_clan_score": None,
                                                 "loser_clan_score": None}]},
        {"id": 2, "team1_id": 7, "team1": {"name": "A"}, "team2": {"name": "C"}, "team1_score": 2, "team2_score": 0,
         "start_date": "2026-10-30", "games": []}]}
    monkeypatch.setattr(R, "FORM_LOADER", lambda team: raw)
    fo = R.team_form("A", None, date(2026, 11, 2))
    s0 = fo["series"][0]
    assert s0["score"] is None and s0["result"] is None and s0["maps"][0]["score"] is None and s0["maps"][0]["won"] is None
    assert fo["series"][1]["score"] == "2-0" and fo["series"][1]["result"] == "W" and fo["streak"] is None
    assert "None" not in json.dumps(fo)


def test_matchup_without_a_series_length_derives_no_scores(base):
    m = R.matchup(_x(bo=None), base, {"p_team": 0.6}, {})
    assert m["bo"] is None and m["derived_scores"] is None
    assert R.matchup(_x(bo=3), base, {"p_team": 0.6}, {})["derived_scores"]["basis"] == "derived"


# ---------------------------------------------------------------------------------------------------------- load: keys and read slots

def test_split_query_snaps_to_the_settling_grid(base):
    c = rc.canon_split_query
    assert c({"line": "38.3"})["line"] == c({"line": "38.7"})["line"] == c({"line": "38.5"})["line"] == 38.5
    assert c({"line": "38"})["line"] == 38.0 and c({"line": "nan"}) == {} and c({"line": "1e9"}) == {}
    assert c({"lo": "10.2", "hi": "14.8", "rank_lo": "3.5", "rank_hi": "20.9", "winp_lo": "0.4567", "junk": "x"}) == \
        {"lo": 11, "hi": 14, "rank_lo": 4, "rank_hi": 20, "winp_lo": 0.46}
    assert c({"lo": "10.004"}, 0.01)["lo"] == 10.01 and c({"line": "10.004"}, 0.01)["line"] == 10.005
    # the snapped request settles exactly like the raw one on whole-number values
    x = _x()
    for raw in ({"line": "37.2", "stat": "kills:12", "lo": "30.4", "hi": "44.6"}, {"line": "40.9", "rounds_lo": "40.5"}):
        a, b = R.split(base, x, raw, None, {}, {}, AS_OF), R.split(base, x, c(raw), None, {}, {}, AS_OF)
        assert (a["n"], a["over"], a["under"], a["push"]) == (b["n"], b["over"], b["under"], b["push"])
        assert a["split_chance"]["p_over"] == b["split_chance"]["p_over"]


def test_busy_read_slots_are_a_retry_never_a_kept_failure(monkeypatch):
    research_cache.clear()
    calls = []
    monkeypatch.setattr(R, "LOADER", lambda nick, team, since: calls.append(1) or (FX["pid"], FX["rows"], FX["mates"], FX["ranks"]))
    monkeypatch.setattr(R, "SLOT_WAIT", 0.05)
    held = [R.READ_SLOTS.acquire(timeout=1) for _ in range(2)]
    try:
        with pytest.raises(research_cache.Busy):
            R.player_base(FX["nick"], FX["team"], AS_OF)
        assert calls == []
    finally:
        for h in held:
            if h:
                R.READ_SLOTS.release()
    b = R.player_base(FX["nick"], FX["team"], AS_OF)              # not cached as a failure: the next request reads at once
    assert b["state"] == "ok" and calls == [1]


def test_slate_start_700_members_50_players_varied_filters(monkeypatch):
    """Review finding 7 (measured, not argued): 700 members open 50 different players at once, each with its own filters. The
    research read slots hold at most READ_SLOTS HLTV reads at a time, every answer is the player's data or a Busy retry (never a
    kept failure, never another player's data), each player is read once, and the varied split filters collapse to few keys."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    research_cache.clear()
    lock = threading.Lock()
    live, peak, reads = [0], [0], []

    def loader(nick, team, since):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
            reads.append(nick)
        time.sleep(0.05)
        with lock:
            live[0] -= 1
        return FX["pid"], FX["rows"], FX["mates"], FX["ranks"]
    monkeypatch.setattr(R, "LOADER", loader)
    players = [f"p{i}" for i in range(50)]

    def member(i):
        nick = players[i % 50]
        for _ in range(40):                       # the client retries a 503 after Retry-After (shortened here)
            try:
                b = R.player_base(nick, "Team", AS_OF)
                return "ok" if b["state"] == "ok" else "none"
            except research_cache.Busy:
                time.sleep(0.02)
        return "gave up"
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=128) as ex:
        got = list(ex.map(member, range(700)))
    took = time.time() - t0
    assert 1 <= peak[0] <= 2                                                       # RESEARCH_HLTV_SLOTS default
    assert got.count("ok") == 700, {k: got.count(k) for k in set(got)}
    assert sorted(set(reads)) == sorted(players) and len(reads) == 50          # one read per player, whatever the retries
    # a slider dragged across one point fires many raw values; the snapped requests share answers
    keys = set()
    for i in range(100):
        for q in ({"line": str(38 + i / 100)}, {"stat": "kills:12", "lo": str(20 + i / 100)}, {"winp_lo": str(0.4 + i / 10000)}):
            cq = rc.canon_split_query(q)
            keys.add(rc.filter_key(rc.parse_filters(cq, R.MARKETS)) + (cq.get("line"),))
    print(f"700 members x 50 players: {took:.2f}s, peak {peak[0]} HLTV reads at once, {len(reads)} reads; "
          f"300 slider positions -> {len(keys)} split keys")
    assert len(keys) == 2 + 2 + 2


def _hold_slots():
    held = []
    while R.READ_SLOTS.acquire(timeout=0.01):
        held.append(1)
    return held


def test_busy_slots_make_form_and_maps_a_retry_never_a_half_empty_tab(base, monkeypatch, tmp_path):
    """Form and maps catch a failed side as null; a busy read slot must instead be a 503 retry (a null side would be kept 90 s)."""
    from types import SimpleNamespace
    import research_api
    research_cache.clear()
    R.league_reset()
    monkeypatch.setattr(R, "SLOT_WAIT", 0.05)
    monkeypatch.setattr(R, "FORM_LOADER", None)
    monkeypatch.setattr(R, "LEAGUE_LOADER", lambda a, b: (FX["league"]["def"], FX["league"]["events"], FX["league"]["ranks"]))
    monkeypatch.setattr(R, "_league_path", lambda: str(tmp_path / "league" / "league.json"))
    held = _hold_slots()
    try:
        with pytest.raises(research_cache.Busy):
            R.maps_merged(_x(), base)
        st, body = research_api._compute(lambda: research_api._cs2_tab(SimpleNamespace(BOARD={}), _x(), "form"))()
        assert st == 503 and b"research_unavailable" in body
    finally:
        for _ in held:
            R.READ_SLOTS.release()
        research_cache.clear()
        R.league_reset()


def test_league_read_sets_a_session_timeout_on_the_autocommit_pool(monkeypatch):
    """Review finding 3: SET LOCAL is ignored on an autocommit connection (the pool's 5 s limit stayed). The league read runs a
    session SET first - the pool resets it when the connection is handed back - and a failure of that SET is not swallowed."""
    import hltv
    seen = []

    class Cur:
        def __init__(self, fail):
            self.fail = fail

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, q, vars=None):
            seen.append(q.strip().split("\n")[0])
            if self.fail and q.lower().startswith("set"):
                raise RuntimeError("SET refused")

        def fetchall(self):
            return []

    class Con:
        def __init__(self, fail=False):
            self.fail = fail

        def cursor(self):
            return Cur(self.fail)

        def rollback(self):
            pass

        def close(self):
            pass
    monkeypatch.setattr(hltv, "_connect", lambda: Con())
    assert R._load_league("2026-07-01", "2025-11-05") == ([], [], [])
    assert seen[0] == "SET statement_timeout = 60000" and len(seen) == 4
    monkeypatch.setattr(hltv, "_connect", lambda: Con(fail=True))
    with pytest.raises(RuntimeError):
        R._load_league("2026-07-01", "2025-11-05")
