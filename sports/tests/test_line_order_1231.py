"""SCOUT_LINE_ORDER_1231: an NFL line between two main lines keeps the order of the chances. Made-up numbers only."""
import itertools
import random

from sports.model import nflpa


def curve(rng, lines):
    z, out = rng.uniform(2, 5), {}
    for x in lines:
        z -= rng.choice((0, rng.uniform(0, .05), rng.uniform(0, 2.5)))
        p = 1 / (1 + 2.718281828 ** -z)
        out[x] = p
    return out


def test_chances_follow_the_raw_order_over_every_ladder(monkeypatch):
    rng, broken = random.Random(1231), 0
    for turn, stat in itertools.product(range(400), sorted(nflpa.W)):
        lines = [x + .5 for x in sorted(rng.sample(range(80), 9))]
        raw, mains = curve(rng, lines), sorted(rng.sample(lines, rng.choice((1, 2, 3))))
        ref = nflpa.refs(stat, [dict(platform="prizepicks", variant="standard", line=x) for x in mains],
                         lambda q: (raw[q["line"]], 1 - raw[q["line"]], 30., "sm-1"))
        got = {}
        for switch in ("0", "1"):
            monkeypatch.setenv("SCOUT_LINE_ORDER_1231", switch)
            got[switch] = [nflpa.adjust(stat, raw[x], 1 - raw[x], 0., 30., x, x in mains, ref) for x in lines]
        for x, a, b in zip(lines, got["0"], got["1"]):
            if x in mains or not mains[0] < x < mains[-1]:
                assert a == b                                                     # a main line, or outside them: the very same answer
            assert (a.get("calfb"), a["raw"]) == (b.get("calfb"), b["raw"])       # still no letter for a line that was not tested
        ps = [c["po"] for c in got["1"]]
        assert all(p >= q - 2e-6 for p, q in zip(ps, ps[1:])), (stat, lines, mains, ps)
        old = [c["po"] for c in got["0"]]
        broken += any(q > p + 5e-4 for p, q in zip(old, old[1:]))
    assert broken                                                                 # the fault is real without the switch


def test_the_projection_moves_with_its_own_line_and_never_against_the_side(monkeypatch):
    """Between two main lines the printed projection moves too: by (1 - W) x (line - nearest main line). Kept at the nearest main line's
    number it would stand on the other side of this line than the chance, and the row would lose its side (contradicts)."""
    ref, lost = [(47.5, .2), (50.5, -.15)], 0
    for stat, line, mu in itertools.product(sorted(nflpa.W), (48.5, 49.5), (44., 48., 49., 49.4, 53.)):
        po = 1 / (1 + 2.718281828 ** ((line - mu) / 8))
        monkeypatch.setenv("SCOUT_LINE_ORDER_1231", "0")
        off = nflpa.adjust(stat, po, 1 - po, 0., mu, line, False, ref)
        monkeypatch.setenv("SCOUT_LINE_ORDER_1231", "1")
        new = nflpa.adjust(stat, po, 1 - po, 0., mu, line, False, ref)
        near, side = min((47.5, 50.5), key=lambda x: abs(x - line)), "over" if new["po"] > new["pu"] else "under"
        assert abs(new["mu"] - off["mu"] - (1 - nflpa.W[stat]) * (line - near)) < 2e-4 and new["mu0"] == off["mu0"]
        assert not nflpa.contradicts(new, side, line)
        lost += nflpa.contradicts(dict(new, mu=off["mu"]), side, line)
    assert lost
