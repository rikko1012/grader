"""Single-source alternate prices must preserve the order of a survival curve."""
import math

import pytest

import grade_every as g


def moved(read, at, p, target):
    value, source = read._moved({at:g._logit(p)}, target)
    assert source == at
    return g._sig(value)


def test_assists_price_keeps_the_count_tail(monkeypatch):
    r = g.Read("nba","assists","Assists")
    r.books = {2.5:(g._logit(.5241), 3, None)}
    def values():
        return [g._sig(r.price(n)[0]) for n in (2.5,5.5,6.5,7,7.5,8.5)]
    monkeypatch.setenv("SCOUT_CURVE_ORDER","0")
    old = values()
    assert old[4] > old[1] > old[2]
    monkeypatch.setenv("SCOUT_CURVE_ORDER","1")
    new = values()
    assert new == sorted(new,reverse=True)
    assert new[:3] == old[:3] and new[0] == pytest.approx(.5241)
    k = 1 / g._extra("nba","assists")
    mean = g._centre(.5241,2.5,"nba","assists","Assists")
    q = k/(k+mean)
    mass = [math.exp(math.lgamma(i+k)-math.lgamma(k)-math.lgamma(i+1)
                     + k*math.log(q)+i*math.log1p(-q)) for i in range(8)]
    assert new[4] == pytest.approx(1-sum(mass))
    assert new[3] == pytest.approx(new[4]/(1-mass[7]))
    assert moved(r,2.5,.5241,10**9) == pytest.approx(.005)


@pytest.mark.parametrize("sport,stat", [
    ("nba","rebounds"), ("nfl","pass_cmp"), ("nfl","rec"), ("nfl","rush_yds"),
    ("nfl","longest_reception"), ("cfb","rush_att"), ("soccer","passes"),
    ("nhl","plus_minus"), ("cs2","kills"), ("tennis","aces"), ("cbb","pa"),
    ("dota","assists"), ("lol","kills"), ("valorant","kills"), ("cod","kills"),
    ("wnba","assists"), ("mlb","pitcher_strikeouts"),
])
def test_one_anchor_nonincreasing_over_and_exact_source(sport, stat):
    r = g.Read(sport, stat)
    grid = (.5,1.5,2.5,3.5,5.5,6.,6.5,7.,7.5,8.,8.5,9.,9.5,10.,10.5,11.,12.5,19.5,26.5,42.5)
    for at in (.5,2.5,6.5,7.,7.5,9.5,11.,14.5,26.5):
        for p in (.005,.01,.035,.12,.24,.42,.49,.51,.60,.82,.98,.995):
            anchor = g._centre(p,at,sport,stat,"")
            got = [g._sig(g._logit(g._over_at(anchor, at, target, sport, stat, ""))) for target in grid]
            assert all(lower + 1e-9 >= upper for lower,upper in zip(got,got[1:])), (sport,stat,at,p,got)
            # The exact quoted probability never goes through an approximate inversion.
            r.own = {at:[(g._logit(p),1.)]}
            assert g._sig(r.price(at)[0]) == pytest.approx(p)


@pytest.mark.parametrize("at,target,p,sport,stat", [
    (6.5,7.5,.51,"nba","rebounds"), (8.5,6.5,.55,"nba","assists"),
    (2.5,4.5,.55,"nba","steals"), (5.5,8.5,.64,"nfl","rec"),
    (5.5,8.5,.51,"nfl","pass_yds"), (4.5,7.5,.57,"nfl","longest_reception"),
    (35.5,36.5,.54,"nba","pr"), (22.5,29.5,.58,"soccer","passes"),
    (2.5,3.5,.52,"nfl","q1_reception"), (-.5,.5,.48,"nhl","plus_minus")])
def test_coherent_transfers_keep_registered_probability(monkeypatch,at,target,p,sport,stat):
    r = g.Read(sport,stat)
    monkeypatch.setenv("SCOUT_CURVE_ORDER","0")
    old = moved(r,at,p,target)
    monkeypatch.setenv("SCOUT_CURVE_ORDER","1")
    assert moved(r,at,p,target) == old


def test_same_rule_for_native_model_transfer():
    r = g.Read("nba","assists")
    r.model = {2.5:(g._logit(.5241),True)}
    got = [r.model_at(t) for t in (6.5,7.5)]
    assert got[0][0] > got[1][0]
    assert all(m[1:] == (True,2.5) for m in got)
    assert r.model_at(2.5)[:2] == r.model[2.5]
