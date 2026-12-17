"""bm-1 (slip_modes.py): the pair table, pair matching, each build mode, and random pools where no slip may break a rule. Pure: no server,
no network. The table here is the made-up one of tests/slip_modes_fixture.py."""
import itertools
import json
import random
import re

import pytest

import slip_modes as sm
import slip_quality as sq
import workspace_rules as rules
from tests.slip_modes_fixture import NOW, leg, opts, pair, ranked, table_doc

T = sm.Table(table_doc())
BANNED = re.compile(r"hit rate|validated|unconfirmed|provisional|guarantee|\bwin\b|\bhis\b|\bher\b|\bhe\b|\bshe\b|better odds|profit|roi\b|lock of", re.I)


def build(legs, mode, table=T, anchor=None, **kw):
    return sm.build(ranked(legs), opts(mode, **kw), table, anchor)


def nfl(event="e1", a="AAA", b="BBB", side="over", p=0.6, **kw):
    """QB, WR, TE of one team and the other team's QB."""
    return [leg(f"{event}{a}qb", event=event, team=a, side=side, p=p, **kw),
            leg(f"{event}{a}wr", event=event, team=a, stat="rec_yds", role="WR", side=side, p=p - 0.01, **kw),
            leg(f"{event}{a}te", event=event, team=a, stat="rec_yds", role="TE", side=side, p=p - 0.02, **kw),
            leg(f"{event}{b}qb", event=event, team=b, side=side, p=p - 0.03, **kw)]


# ---- the table --------------------------------------------------------------------------------------------------------------------

def test_the_fixture_table_follows_the_contract():
    assert sm.check_table(table_doc()) is None


@pytest.mark.parametrize("bad", [
    None, [], {}, {"version": "corr-1"}, {"version": "x", "pairs": []}, {"version": "corr-1", "pairs": {}},
    {"version": "corr-1", "pairs": ["x"]},
    *[{"version": "corr-1", "pairs": [dict(pair("nfl", "team", "pass_yds", "rec_yds"), **d)]} for d in (
        {"rel": "same"}, {"sides": "both"}, {"period": ""}, {"a": {"stat": ""}}, {"b": None}, {"a": {"stat": "x", "role": 3}}, {"rho": 2}, {"rho": "0.3"},
        {"rho": float("nan")}, {"lift": None}, {"lift": float("inf")}, {"lift": True}, {"holdout_lift": None}, {"holdout_ci": [1]}, {"holdout_ci": [0.2, 0.1]},
        {"n_games": 0}, {"sport": None})]])
def test_a_table_outside_the_contract_is_refused(bad, tmp_path):
    assert sm.check_table(bad)
    f = tmp_path / "t.json"
    f.write_text(json.dumps(bad))
    assert sm.load_table(f) is None


def test_load_missing_broken_then_fixed_file(tmp_path):
    f = tmp_path / "t.json"
    assert sm.load_table(f) is None
    f.write_text("{not json")
    assert sm.load_table(f) is None
    f.write_text(json.dumps(table_doc()))
    t = sm.load_table(f)
    assert t.sports() == ("cs2", "nba", "nfl") and sm.load_table(f) is t
    f.unlink()
    assert sm.load_table(f) is None


def test_an_empty_or_negative_only_table_offers_no_pair_mode():
    for rows in ([], [pair("nfl", "team", "pass_yds", "rec_yds", lift=-0.1)], [pair("nfl", "team", "pass_yds", "rec_yds", sides="opposite")],
                 [pair("nfl", "team", "pass_yds", "rec_yds", holdout_ci=[-0.02, 0.1])]):
        assert sm.pair_sports(sm.Table({"version": "corr-1", "pairs": rows}), "underdog") == ()
    assert sm.pair_sports(None, "underdog") == ()


# ---- pair matching ----------------------------------------------------------------------------------------------------------------

def rel(a, b, t=T):
    return t.relation(a, b)[0]


def test_pair_matching():
    qb, wr, te, oqb = nfl()
    assert rel(qb, wr) == rel(wr, qb) == "for" and rel(qb, te) == "for" and rel(qb, oqb) == "for"
    assert rel(wr, te) is None                                                      # no row lists two catchers
    assert rel(qb, dict(wr, team="BBB")) is None                                    # team row, opponents
    assert rel(qb, dict(wr, role="RB")) is None                                     # the row names the role
    assert rel(qb, dict(wr, period="1h")) is None
    assert rel(dict(qb, sport="nba"), dict(wr, sport="nba")) is None
    assert rel(qb, dict(wr, side="under")) == "against"                             # listed for the same side only
    assert rel(dict(qb, side="under"), dict(wr, side="under")) == "for"
    cmp_, rec = leg("q", stat="pass_cmp"), leg("w", stat="rec", role="WR")
    assert rel(cmp_, rec) == rel(cmp_, dict(rec, role="TE")) == "for"               # role null: any role
    att, rush = leg("q", stat="pass_att"), leg("r", stat="rush_att", role="RB")
    assert rel(att, rush) == "against" and rel(att, dict(rush, side="under")) == "for"   # listed for opposite sides


def test_negative_rows_and_any_against_row_win():
    t = sm.Table(table_doc([pair("nfl", "team", "pass_yds", "rec_yds", lift=-0.05)]))
    qb, wr = nfl()[:2]
    assert rel(qb, wr, t) == "against"


def test_two_part_role_matches_either_part():
    t = sm.Table({"version": "corr-1", "pairs": [pair("cs2", "team", ("kills", "AWPer"), "kills", period="maps12")]})
    a = leg("a", "cs2", stat="kills", period="maps12", role="IGL · AWPer")
    assert rel(a, leg("b", "cs2", stat="kills", period="maps12", role="Rifler"), t) == "for"


# ---- correlated and one game ------------------------------------------------------------------------------------------------------

def check(b, o, t=T):
    cap = sq.max_goblins(o["lines"])
    sigs = set()
    for s in b["slips"]:
        assert not sm.slip_problems(s["legs"], t, o["mode"], o["platform"], o["entry_type"], o.get("game"))
        assert len(s["legs"]) == o["size"] and s["all_hit"] is None and s["payout"] is None
        assert cap is None or sum(l["line_type"] == "goblin" for l in s["legs"]) <= cap
        assert s["pairs"] and s["mode"] == o["mode"] and s["payout_note"] == sm.PAYOUT_NOTE
        for p in s["pairs"]:
            assert t.relation(s["legs"][p["a"]], s["legs"][p["b"]])[0] == "for"
        sigs.add(frozenset(l["key"] for l in s["legs"]))
    assert len(sigs) == len(b["slips"]) <= o["count"]
    assert (b["shortage"] is None) == (len(b["slips"]) == o["count"])


def test_more_listed_pairs_come_first_then_the_usual_order():
    legs = nfl(p=0.56) + nfl("e2", "CCC", "DDD", p=0.7)
    b = build(legs, "corr", count=2, size=3)
    check(b, opts("corr", count=2, size=3))
    first = b["slips"][0]
    assert len(first["pairs"]) == 2 and {l["event"] for l in first["legs"]} == {"e2"}     # QB-WR and QB-QB (a third pick of one team is no entry)
    assert [l["p"] for l in first["legs"]] == pytest.approx([0.7, 0.69, 0.67])


def test_a_pair_on_one_team_is_completed_from_another_game():
    qb, wr, _te, _o = nfl()
    other = [leg("x", event="e2", team="CCC", stat="rush_yds", role="RB", p=0.6), leg("y", event="e3", team="DDD", stat="rush_yds", role="RB", p=0.57)]
    b = build([qb, wr] + other, "corr", count=2, size=3)
    check(b, opts("corr", count=2, size=3))
    assert {l["pkey"] for l in b["slips"][0]["legs"]} == {qb["pkey"], wr["pkey"], "x"}
    assert build([qb, wr], "corr", size=2)["slips"] == []                                  # one team only: no app takes it


def test_never_a_pair_listed_against_itself_or_an_unconnected_same_game_leg():
    qb, wr, te, oqb = nfl()
    stray = leg("rb", team="BBB", stat="rush_yds", role="RB", p=0.9)                        # best leg of all, same game, no listed pair
    b = build([qb, wr, te, oqb, stray], "corr", size=4, count=12)
    check(b, opts("corr", size=4, count=12))
    assert b["slips"] and all("rb" not in {l["pkey"] for l in s["legs"]} for s in b["slips"])
    t = sm.Table(table_doc([pair("nfl", "team", ("rec_yds", "WR"), ("rec_yds", "TE"), lift=-0.1)]))
    b = build([qb, wr, te, oqb], "corr", table=t, size=3, count=12)
    check(b, opts("corr", size=3, count=12), t)
    assert all(not {wr["pkey"], te["pkey"]} <= {l["pkey"] for l in s["legs"]} for s in b["slips"])


def test_one_game_uses_only_that_game_with_both_teams():
    legs = nfl() + nfl("e2", "CCC", "DDD", p=0.7)
    o = opts("game", size=3, count=8, game=("nfl", "e1"))
    b = build(legs, "game", size=3, count=8, game=("nfl", "e1"))
    check(b, o)
    assert b["slips"] and all({l["event"] for l in s["legs"]} == {"e1"} and len({l["team"] for l in s["legs"]}) == 2 for s in b["slips"])
    assert b["shortage"] and "this game" in b["shortage"] and "another game" in b["shortage"]


def test_games_list_says_the_most_picks_a_slip_can_hold():
    one_team = [l for l in nfl("e3", "EEE", "FFF") if l["team"] == "EEE"]
    got = sm.games(ranked(nfl() + [dict(x, start="2026-12-17T20:00:00+00:00") for x in nfl("e2", "CCC", "DDD")] + one_team), opts("game"), T)
    assert [(g["id"], g["max"]) for g in got] == [("nfl|e2", 4), ("nfl|e1", 4)]             # e3 has one team only
    for g in got:
        assert build(nfl() + nfl("e2", "CCC", "DDD"), "game", size=g["max"], count=1, game=tuple(g["id"].split("|")))["slips"]


def test_sports_without_rows_say_so():
    legs = [leg(f"{e}{i}", "lol", event=e, team=f"T{i}", stat="kills", period="maps12") for e in "ab" for i in range(4)]
    b = build(legs, "corr", sports=("lol",))
    assert not b["slips"] and b["shortage"].startswith("Grader lists no picks that move together for LoL on Underdog.") and "Tick" in b["shortage"]


def test_reuse_and_goblin_rules_hold_in_pair_modes():
    legs = [l for i in range(6) for l in nfl(f"e{i}", f"A{i}", f"B{i}", p=0.6 + i / 100)]
    b = build(legs, "corr", size=2, count=12, no_repeat=True, no_repeat_players=True)
    players = [l["pkey"] for s in b["slips"] for l in s["legs"]]
    assert len(players) == len(set(players)) and "without repeating a player" in b["shortage"]
    gob = [dict(l, line_type="goblin") for l in legs]
    assert not build(gob, "corr")["slips"]
    check(build(gob[:4] + legs[4:], "corr", lines="one_goblin", count=12), opts("corr", lines="one_goblin", count=12))


# ---- PrizePicks same-game constants -----------------------------------------------------------------------------------------------

def test_prizepicks_same_game_is_closed_and_one_constant_opens_a_sport(monkeypatch):
    assert rules.PP_SAME_GAME_NFL is False and rules.PP_SAME_GAME_NBA is False
    legs = [dict(l, book="prizepicks", key=l["key"].replace("underdog", "prizepicks")) for l in nfl()]
    two = [legs[0], legs[3]]
    status = lambda ls: rules.entry_status("prizepicks", [sq._rule_leg(l) for l in ls], "power")      # noqa: E731
    assert sm.pair_sports(T, "prizepicks") == () and not build(legs, "corr", platform="prizepicks", entry_type="power")["slips"]
    assert sq.problems(two, "prizepicks", "power", True) and not status(two)["ok"]
    monkeypatch.setattr(rules, "PP_SAME_GAME_NFL", True)
    assert sm.pair_sports(T, "prizepicks") == ("nfl",)                                      # NBA, CS2 stay closed
    b = build(legs, "corr", platform="prizepicks", entry_type="power", count=3)
    check(b, opts("corr", platform="prizepicks", entry_type="power", count=3))
    assert b["slips"] and not sq.problems(two, "prizepicks", "power", True) and status(two)["ok"]
    for s in ("cs2", "lol", "dota", "nba"):
        es = [dict(l, sport=s) for l in two]
        assert sq.problems(es, "prizepicks", "power", True) and not status(es)["ok"]
    monkeypatch.setattr(rules, "PP_SAME_GAME_NBA", True)
    assert all(not rules.pp_same_game(s) for s in ("cs2", "lol", "dota", "soccer", "tennis"))


# ---- around, soon, watch, mixed ---------------------------------------------------------------------------------------------------

def spread(n=8, **kw):
    return [leg(f"{kw.get('sport', 'nfl')}{i}", event=f"{kw.get('sport', 'nfl')}ev{i}", team=f"{kw.get('sport', 'nfl')}T{i}", p=0.7 - i / 100, **kw) for i in range(n)]


def test_every_slip_holds_the_chosen_pick():
    legs = ranked(spread())
    anchor = legs[-1]
    for kw in ({}, {"no_repeat": True}, {"no_repeat": True, "no_repeat_players": True}, {"platform": "prizepicks", "entry_type": "power"}):
        pool = legs if "platform" not in kw else ranked([dict(l, book="prizepicks") for l in legs])
        a = next(l for l in pool if l["pkey"] == anchor["pkey"])
        b = sm.build(pool, opts("around", size=3, count=3, **kw), None, a)
        assert len(b["slips"]) == 3 and b["shortage"] is None
        for s in b["slips"]:
            assert sum(l is a for l in s["legs"]) == 1 and not sq.problems(s["legs"], s["platform"], s["entry_type"])
            assert s["why"].startswith("Built around P nfl7 Over 50.5 pass yds.")
        if kw.get("no_repeat"):
            others = [l["pkey"] for s in b["slips"] for l in s["legs"] if l is not a]
            assert len(others) == len(set(others))


def test_around_is_not_crowded_out_by_other_sports_on_underdog():
    legs = ranked(spread(90, sport="nba") + [dict(l, p=0.51, rank_p=0.51) for l in spread(3)])
    b = sm.build(legs, opts("around", sports=("nfl", "nba"), size=3, count=1), None, next(l for l in legs if l["pkey"] == "nfl0"))
    assert len(b["slips"]) == 1 and {l["sport"] for l in b["slips"][0]["legs"]} == {"nfl"}


def test_around_shortage_says_what_is_missing():
    legs = ranked(spread(2))
    b = sm.build(legs, opts("around", size=4), None, legs[0])
    assert not b["slips"] and b["shortage"] == ("A 4-pick slip around P nfl0 needs legs from 3 other NFL games on Underdog; 1 has an eligible leg right now. "
                                                 "To get more, choose fewer picks per slip or widen your filters.")


def test_soon_and_watch_keep_only_their_legs():
    a, b, c = leg("a", start_h=0.5), leg("b", start_h=2.9), leg("c", start_h=3.1)
    assert [l["pkey"] for l in (a, b, c) if sm.keeps(l, {"mode": "soon", "window": 3}, NOW)] == ["a", "b"]
    assert [l["pkey"] for l in (a, b, c) if sm.keeps(l, {"mode": "watch", "watch": frozenset(["nfl|c", "nba|a"])}, NOW)] == ["c"]
    s = build([], "soon", window=1)["shortage"]
    assert s == "No eligible legs on Underdog start within 1 hour. To get more, choose 3 hours, choose fewer picks per slip or tick more sports."
    assert "star more players" in build([a], "watch", watch=frozenset(["nfl|a"]))["shortage"]


def test_mixed_slips_hold_two_sports():
    pp = [dict(l, book="prizepicks") for l in spread() + spread(sport="nba")]
    b = build(pp, "mixed", platform="prizepicks", entry_type="power", mix="mixed", sports=("nfl", "nba"), size=3)
    assert len(b["slips"]) == 4 and all(len({l["sport"] for l in s["legs"]}) == 2 and s["mode"] == "mixed" for s in b["slips"])


# ---- property: random pools ---------------------------------------------------------------------------------------------------------

STATS = {"nfl": [("pass_yds", "QB"), ("pass_cmp", "QB"), ("pass_att", "QB"), ("rec_yds", "WR"), ("rec_yds", "TE"), ("rec", "WR"), ("targets", "RB"), ("rush_att", "RB")],
         "nba": [("points", "PG"), ("assists", "PG"), ("threes", "SF")], "cs2": [("kills", "Rifler"), ("kills", "AWPer"), ("hs", "Rifler")]}


def random_pool(rng):
    legs = []
    for sport in rng.sample(list(STATS), rng.randint(1, 3)):
        for e in range(rng.randint(1, 4)):
            for i in range(rng.randint(2, 14)):
                stat, role = rng.choice(STATS[sport])
                pid = f"{sport}{e}{i % 9}"
                legs.append(leg(pid, sport, f"{sport}-e{e}", f"{sport}{e}{'AB'[(i % 9) % 2]}", stat, role, rng.choice(["over", "over", "under"]), round(rng.uniform(0.5, 0.8), 3),
                                rng.choice(["underdog", "underdog", "prizepicks"]), "maps12" if sport == "cs2" else "full_game", rng.choice([10.5, 20.5]),
                                rng.choice(["standard"] * 4 + ["goblin", "demon"]), rng.uniform(0.2, 9), rid=f"r{len(legs)}"))
    return ranked(legs)


@pytest.mark.parametrize("seed", range(150))
def test_no_mode_ever_builds_a_slip_that_breaks_a_rule(seed):
    rng = random.Random(seed)
    legs = random_pool(rng)
    sports = tuple(sorted({l["sport"] for l in legs}))
    for mode in sm.MODES:
        pf = "prizepicks" if mode == "mixed" else "underdog" if mode in sm.PAIR_MODES else rng.choice(["underdog", "prizepicks"])
        size = rng.randint(2, 6)
        o = opts(mode, platform=pf, entry_type="power" if pf == "prizepicks" else "standard", sports=sports, size=size, count=rng.choice([1, 4, 12]),
                 lines=rng.choice(sq.LINE_RULES), no_repeat=rng.random() < .3, mix="mixed" if mode == "mixed" else "any")
        if rng.random() < .2:
            o.update(no_repeat=True, no_repeat_players=True)
        anchor, pool = None, legs
        if mode == "game":
            o["game"] = rng.choice(legs)["sport"], rng.choice(legs)["event"]
        if mode == "around":
            mine = [l for l in legs if l["book"] == pf and sq.line_ok(l, o["lines"])]
            if not mine:
                continue
            anchor = rng.choice(mine)
        if mode == "soon":
            o["window"] = rng.choice(sm.WINDOWS)
        if mode == "watch":
            o["watch"] = frozenset(f"{l['sport']}|{l['pkey']}" for l in rng.sample(legs, min(8, len(legs))))
        if mode in ("soon", "watch", "game"):
            pool = [l for l in legs if sm.keeps(l, o, NOW)]
        b = sm.build(pool, o, T, anchor)
        if mode in sm.PAIR_MODES:
            check(b, o)
        for s in b["slips"]:
            ls = s["legs"]
            assert not sq.problems(ls, pf, o["entry_type"], mode in sm.PAIR_MODES) and len(ls) == size and s["mode"] == mode
            assert all(sq.line_ok(l, o["lines"]) and sm.keeps(l, o, NOW) for l in ls)
            assert anchor is None or anchor in ls
            assert mode != "mixed" or len({l["sport"] for l in ls}) > 1
            assert not BANNED.search(s["why"]), s["why"]
            assert all(not BANNED.search(p["text"]) for p in s.get("pairs", ()))
        used = [l["prop"] for s in b["slips"] for l in s["legs"] if l is not anchor]
        assert not o["no_repeat"] or len(used) == len(set(used))
        assert len(b["slips"]) == o["count"] or b["shortage"]
        assert not BANNED.search(b["shortage"] or ""), b["shortage"]


@pytest.mark.parametrize("seed", range(40))
def test_corr_finds_a_slip_whenever_one_exists(seed):
    """Against a full enumeration on small pools: never "none" when a valid slip exists, and the first slip has the most listed pairs."""
    rng = random.Random(1000 + seed)
    legs = [l for l in random_pool(rng) if l["book"] == "underdog" and l["line_type"] != "goblin"][:16]
    o = opts("corr", sports=("cs2", "nba", "nfl"), size=3, count=1)
    best = 0
    for c in itertools.combinations(legs, 3):
        if not sm.slip_problems(c, T, "corr", "underdog", "standard"):
            best = max(best, sum(a["event"] == b["event"] and T.relation(a, b)[0] == "for" for a, b in itertools.combinations(c, 2)))
    b = sm.build(ranked(legs), o, T)
    assert (len(b["slips"][0]["pairs"]) if b["slips"] else 0) == best


# ---- words --------------------------------------------------------------------------------------------------------------------------

def test_pair_sentences():
    qb, wr, _te, oqb = nfl()
    assert sm.pair_text(wr, qb) == "P e1AAAqb's pass yds and their receiver P e1AAAwr's rec yds tend to rise together: every catch counts for both."
    assert "tend to fall together" in sm.pair_text(dict(qb, side="under"), dict(wr, side="under"))
    assert "share the pace" in sm.pair_text(qb, oqb)
    texts = [sm.pair_text(*(dict(x, side=side) for x in c)) for side in ("over", "under") for c in itertools.permutations(nfl(), 2)]
    texts += [sm.pair_text(leg("a", s, stat=a, side=side), leg("b", s, stat=b, team=t, side=side)) for s in sq.SPORTS for side in ("over", "under")
              for t in ("AAA", "BBB") for a, b in (("kills", "kills"), ("assists", "points"))]
    for t in texts + list(sm.AROUND_WHY.values()) + list(sm.AROUND_FILTER.values()) + [sm.PAYOUT_NOTE, sm.PP_CLOSED]:
        assert not BANNED.search(t) and t.endswith("."), t


def test_every_exclusion_code_has_its_own_words():
    import inspect
    codes = set(re.findall(r'return "([a-z_]+)"', inspect.getsource(sq.exclusion)))
    codes.discard("research")                            # the pool is always read with research_ok
    assert codes and codes <= set(sm.AROUND_WHY), codes - set(sm.AROUND_WHY)
