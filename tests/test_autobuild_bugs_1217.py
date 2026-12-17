"""Auto-build bug hunt 2026-12-17 (owner: "Fix all auto-build bugs"): one test per server bug found. Synthetic pools; no network."""
import random
from datetime import datetime, timezone
from pathlib import Path

import pytest

import slip_modes as sm
import slip_quality as sq
import workspace_api as wa
from tests.slip_modes_fixture import leg, opts, ranked
from tests.test_slip_modes import build


def top(legs, **kw):
    o = dict(platform="underdog", entry_type="standard", count=8, size=5, mix="any", same_match=False, no_repeat=False, lines="all", side="any",
             sports=("nba", "nfl"))
    o.update(kw)
    return sq.build(ranked(legs), o)


def test_same_match_six_pick_slips_are_found_when_sides_are_mixed():
    for seed in range(8):
        r = random.Random(seed)
        legs = [leg(f"a{i}", event=f"e{i % 6}", team=f"T{i % 12}", side=r.choice(("over", "under")), p=.55 + r.random() / 5) for i in range(60)]
        b = top(legs, size=6, same_match=True, sports=("nfl",))
        assert len(b["slips"]) == 8, (seed, b["shortage"])
        for s in b["slips"]:
            assert not sq.problems(s["legs"], "underdog", "standard", True)


@pytest.mark.parametrize("platform,et,mix", [("underdog", "standard", "any"), ("prizepicks", "power", "single")])
def test_a_sport_that_cannot_fill_a_slip_does_not_block_the_others(platform, et, mix):
    nba = [leg(f"b{i}", sport="nba", event=f"b{i % 4}", team=f"B{i}", p=.75 - i / 1000, book=platform) for i in range(60)]
    nfl = [leg(f"f{i}", event=f"f{i}", team=f"F{i}", p=.6 - i / 1000, book=platform) for i in range(16)]
    b = top(nba + nfl, platform=platform, entry_type=et, mix=mix)
    assert len(b["slips"]) == 8 and all(l["sport"] == "nfl" for s in b["slips"] for l in s["legs"])


def test_the_market_filter_holds_every_market_the_boards_list():
    stats = ",".join(f"nfl:stat{i}" for i in range(120))
    o, why = wa._gen_opts({"sports": "nfl", "stats": stats}, {"nfl": True})
    assert why is None and len(o["stats"]) == 120
    page = (Path(wa.__file__).resolve().parent / "web" / "upgrade.js").read_text(encoding="utf-8")
    assert f"opts.stats.slice(0, {wa.STATS_MAX})" in page


def test_a_malformed_row_is_counted_not_raised(monkeypatch):
    monkeypatch.setattr(sq, "exclusion", lambda *a, **k: None)
    legs, why = sq.pool([{"sport": "nfl", "offer": {"platform": "underdog"}}], datetime.now(timezone.utc))
    assert legs == [] and why == {"invalid": 1}


def test_the_search_rule_matches_the_hard_rule():
    a, b, c = leg("a", event="e", side="over"), leg("b", event="e", side="under"), leg("c", event="f", side="under")
    assert sq._against(b, [a]) and not sq._against(c, [a]) and not sq._against(b, [c])


# ---- Correlated / One game ---------------------------------------------------------------------------------------------------------

def _pair():
    return [leg("qb", event="n0", team="KC", p=.56), leg("wr", event="n0", team="KC", stat="rec_yds", role="WR", p=.56)]


def test_another_ticked_sport_never_takes_the_places_of_the_completing_legs():
    rest = [leg(f"p{i}", event=f"n{i + 1}", team=f"T{i}", stat="rush_yds", role="RB", p=.55) for i in range(8)]
    other = [leg(f"s{i}", sport="soccer", event=f"s{i // 3}", team=f"S{i // 3}", stat="passes", role="F", p=.7) for i in range(90)]
    assert len(build(_pair() + rest + other, "corr", size=3, count=4, sports=("nfl", "soccer"))["slips"]) == 4


def test_many_lines_on_a_few_players_do_not_hide_the_other_team():
    cs = dict(sport="cs2", event="g", stat="kills", role="", period="maps12")
    legs = [leg(f"a{i % 5}", team="A", line=10.5 + i, p=.75 - i / 1000, **cs) for i in range(60)] + [leg(f"b{i}", team="B", p=.56, **cs) for i in range(5)]
    b = build(legs, "game", size=2, count=4, sports=("cs2",), game=("cs2", "g"))
    assert len(b["slips"]) == 4 and all({l["team"] for l in s["legs"]} == {"A", "B"} for s in b["slips"])
    import tests.test_slip_modes as t
    assert [g["id"] for g in sm.games(ranked(legs), opts("corr", sports=("cs2",)), t.T)] == ["cs2|g"]


def test_two_picks_with_only_teammates_linked_says_three():
    s = build(_pair(), "corr", size=2, count=4, sports=("nfl",))["shortage"]
    assert "choose 3 or more picks per slip" in s


@pytest.mark.parametrize("first", ["pp", "ud"])
def test_a_match_under_two_ids_joins_whichever_app_is_read_first(monkeypatch, first):
    import matchid
    monkeypatch.setattr(matchid, "ready", lambda: True)
    monkeypatch.setattr(matchid, "same_team", lambda a, b: (a or "").lower() == (b or "").lower())

    def row(start, a, b, mid=None):
        return {"matchup": f"{a} vs {b}", "start": f"2026-12-17T{start}:00Z", "team_name": a, "opp_name": b, "team": a, "opponent": b, **({"match_id": mid} if mid else {})}
    rows = {"pp": row("19:45", "Famalicao", "ABT", "hltv:2401226"), "ud": row("19:50", "Famalicao", "ABT", "hltv:2401226")}
    order = [rows[first], rows["ud" if first == "pp" else "pp"], row("19:50", "ABT", "FC Famalicao Esports")]
    assert list(wa._slugless_canon(dict(enumerate(order)), {}).values()) == ["hltv:2401226"]
