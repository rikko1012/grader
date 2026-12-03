"""pb-1 limit (main-session decision 2026-12-03 under Codex A: "Restored rows may stay Lean/0U; the display change does not
authorize stakes"). The pb-1 0U rule (x["pb"]: no stake, PB_STAKE_TEXT, never a leg) applies ONLY to a quote whose stake
depends on the no-push basis - main's rule on the raw unconditional chances gives it no side, the other side, a hold, or
an A-C letter. A whole-line quote that is a Lean on the same side on both bases is still shown as Lean (gr0 / mw keep the
band only the no-push basis reaches) but keeps exactly main's stake and stake text. No quote gains a stake over main.

main's rule is rebuilt as the preview does (repairs_1203b/n4push/preview.py "main_rc"): the branch's quote_x with
PUSH_COND_LEAGUES = N4_SPLIT_LEAGUES = {} (no push conditioning, main's N4)."""
import itertools

from sports import board_view
from sports.slips import pool

L10 = [5, 5, 0, 10]


def _main(_mp, *a, **k):
    """main's quote_x for the same quote (no push conditioning, main's N4); the module constants are restored after."""
    keep = board_view.PUSH_COND_LEAGUES, board_view.N4_SPLIT_LEAGUES
    board_view.PUSH_COND_LEAGUES = board_view.N4_SPLIT_LEAGUES = frozenset()
    try:
        return board_view.quote_x(*a, **k)[0]
    finally:
        board_view.PUSH_COND_LEAGUES, board_view.N4_SPLIT_LEAGUES = keep


def _staked(x):
    """A side main / the branch stakes on the board: a lean, not held, not n4s-1 (pe False), not pb-1, not cf-1."""
    return bool(x.get("ln")) and not x.get("b") and x.get("pe") is not False and not x.get("pb") and not x.get("cr")


def test_lean_on_both_bases_keeps_mains_stake(monkeypatch):
    """0.52 / 0.43 / 0.05: 0.52 raw = Lean, 0.547 excluding pushes = C shown as Lean -> no pb marker (main's stake)."""
    x, _ = board_view.quote_x("nba", "points", 0.52, 0.43, 20.4, 20.0, None, L10, platform="prizepicks", model_pp=0.05)
    assert x["ln"] == "over" and x["gr"] == "Lean" and x["gr0"] == "C" and x["mw"] == board_view.PB_WHY
    assert "pb" not in x and _staked(x)
    m = _main(monkeypatch, "nba", "points", 0.52, 0.43, 20.4, 20.0, None, L10, platform="prizepicks")
    assert m["ln"] == "over" and m["gr"] == "Lean" and _staked(m)
    # with a market the model beats on both bases (raw 0.52 vs 0.45; 0.547 vs 0.50): still main's stake
    mk = {"po": 0.45, "pu": 0.45, "pp": 0.10, "n": 3}
    x2, _ = board_view.quote_x("nba", "points", 0.52, 0.43, 20.4, 20.0, mk, L10, platform="prizepicks", model_pp=0.05)
    assert x2["pe"] is True and x2["gr"] == "Lean" and "pb" not in x2


def test_letter_only_on_the_no_push_basis_stays_pb1_0u(monkeypatch):
    # no side on the raw basis (0.50 is not above 50%), C excluding pushes
    a, _ = board_view.quote_x("nba", "points", 0.50, 0.42, 20.4, 20.0, None, L10, model_pp=0.08)
    assert a["gr"] == "Lean" and a["gr0"] == "C" and a["pb"] is True
    assert _main(monkeypatch, "nba", "points", 0.50, 0.42, 20.4, 20.0, None, L10)["ln"] is None
    # raw C, A excluding pushes: the raw basis gives a LOWER band than the one shown before pb-1 -> pb-1 0U
    b, _ = board_view.quote_x("nba", "points", 0.54, 0.36, 21.0, 20.0, None, L10, model_pp=0.10)
    assert b["gr"] == "Lean" and b["gr0"] == "A" and b["pb"] is True
    assert _main(monkeypatch, "nba", "points", 0.54, 0.36, 21.0, 20.0, None, L10)["gr"] == "C"
    # the side only on the no-push basis (Under 0.49 raw)
    c, _ = board_view.quote_x("nba", "points", 0.46, 0.49, 19.6, 20.0, None, L10, model_pp=0.05)
    assert c["ln"] == "under" and c["gr"] == "Lean" and c["pb"] is True


def test_main_n4_case_is_never_given_a_stake(monkeypatch):
    """Raw Lean / C excluding pushes, but main's N4 removed the side (raw 0.52 <= the two-way market's 0.525) while the
    no-push edge is positive (0.547 > 0.525): restoring main's stake would ADD a stake main never gave -> pb-1 0U."""
    mk = {"po": 0.525, "pu": 0.475, "n": 3}
    x, _ = board_view.quote_x("nba", "points", 0.52, 0.43, 20.4, 20.0, mk, L10, platform="prizepicks", model_pp=0.05)
    assert x["pe"] is True and x["gr"] == "Lean" and x["gr0"] == "C" and x["pb"] is True
    assert _main(monkeypatch, "nba", "points", 0.52, 0.43, 20.4, 20.0, mk, L10, platform="prizepicks")["ln"] is None
    assert board_view.push_basis_stake("nba", "points", 0.52, 0.43, 20.4, 20.0, 0.05, mk) is True
    assert board_view.push_basis_stake("nba", "points", 0.52, 0.43, 20.4, 20.0, 0.05, None) is False


def test_no_quote_gains_a_stake_over_main_and_restored_rows_are_mains_lean(monkeypatch):
    """A dense grid of NBA whole-line quotes: every quote the branch stakes is staked on the same side by main, and every
    push_basis quote the branch leaves staked (pb-1 limit) is main's Lean on that side."""
    probs = [0.40, 0.44, 0.46, 0.48, 0.49, 0.50, 0.51, 0.52, 0.53, 0.54, 0.56, 0.58, 0.60]
    pushes = [0.02, 0.05, 0.08, 0.10, 0.14]
    markets = [None, {"po": 0.45, "pu": 0.45, "pp": 0.10, "n": 3}, {"po": 0.525, "pu": 0.475, "n": 3},
               {"po": 0.50, "pu": 0.40, "pp": 0.10, "n": 1}, {"po": 0.40, "pu": 0.52, "pp": 0.08, "n": 3}]
    seen = {"restored": 0, "pb": 0}
    for po, pp, mk, plat, mu_d in itertools.product(probs, pushes, markets, ("prizepicks", "fanduel"), (0.6, -0.6)):
        pu = round(1.0 - po - pp, 4)
        if pu <= 0:
            continue
        mu = 20.0 + mu_d
        own = 0.5 if plat == "fanduel" else None
        b, _ = board_view.quote_x("nba", "points", po, pu, mu, 20.0, mk, L10, platform=plat, own_po=own, model_pp=pp)
        m = _main(monkeypatch, "nba", "points", po, pu, mu, 20.0, mk, L10, platform=plat, own_po=own)
        if _staked(b):
            assert _staked(m) and m["ln"] == b["ln"], (po, pp, mk, plat, mu, b, m)
        if b.get("gr0") and b.get("mw") == board_view.PB_WHY:              # a pb-1 demotion
            if b.get("pb"):
                seen["pb"] += 1
                assert not (_staked(m) and m["ln"] == b["ln"] and m["gr"] == "Lean"), (po, pp, mk, plat, mu, b, m)
            else:
                seen["restored"] += 1
                assert _staked(m) and m["ln"] == b["ln"] and m["gr"] == "Lean" == b["gr"], (po, pp, mk, plat, mu, b, m)
    assert seen["restored"] > 0 and seen["pb"] > 0, seen


def test_classic_slip_pool_keeps_a_restored_lean_as_a_lean_leg():
    """sports/slips/pool._evaluate: the Lean-on-both-bases forecast is a leg as on main, its research letter the board's
    Lean (never the C only the no-push basis reaches); the letter-only-excluding-pushes forecast is still no leg."""
    from sports import store
    from sports.tests import slip_world as w
    c = store.connect()
    try:
        got = w.world(c, [("pbl", "TOR", 1, "over", 0.52, {"line": 20.0, "_f": {"push": 0.05}}),
                          ("pb", "NYK", 3, "over", 0.50, {"line": 20.0, "_f": {"push": 0.08}}),
                          ("ok", "BOS", 2, "over", 0.66, {"line": 20.0, "_f": {"push": 0.04}})])
        p = pool.build(c, "nba", "underdog", now=w.NOW)
        legs = {leg["record_id"]: leg for leg in p["legs"]}
        assert got["pbl"][0] in legs and got["ok"][0] in legs and got["pb"][0] not in legs, p["excluded"]
        assert legs[got["pbl"][0]]["research_grade"] == "Lean"
        assert legs[got["ok"][0]]["research_grade"] == "A"
        assert p["excluded"]["grade holds only when pushes are excluded"] == 1
    finally:
        c.close()


def test_grid_fixture_rows_follow_the_limit():
    from sports.tests import pb2_grid
    xg = {c["name"]: c["x"] for c in pb2_grid.build()}
    for name in ("pb1_C", "pb1_C_mkeven"):                              # Lean on both bases: main's stake
        assert xg[name]["gr"] == "Lean" and xg[name]["gr0"] == "C" and "pb" not in xg[name], name
    for name in ("raw49_over", "raw48_over_pp10", "pb1_C_pp10", "raw49_under", "raw49_over_mkeven", "bones_assists"):
        assert xg[name]["pb"] is True, name                             # the side / letter needs the no-push basis
