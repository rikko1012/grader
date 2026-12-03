"""pb-2 surface grid (review 2026-12-03, Codex decision A): NBA / NFL quotes - whole lines where the raw P(win) is under 50%
but the chance excluding pushes is not, pb-1 letters, letters on both bases, Unders, no-lean rows, market above and below
the model, half lines - and the x board_view.quote_x serves for each. sports/tests/test_as_shown_1203.py pins
sports/tests/fixtures/pb2_surface_grid.json to build() and scans the board JS with it; tests/test_pb2_surfaces_1203.py
(which may not import sports) reads the same JSON for the record / card / hub surfaces."""
L10 = [5, 5, 0, 10]
M_EVEN = {"po": 0.45, "pu": 0.45, "pp": 0.10, "n": 3}           # market 50 / 50 excluding pushes
M_OVER = {"po": 0.56, "pu": 0.36, "pp": 0.08, "n": 3}           # market prices Over higher than the model
M_UNDER = {"po": 0.36, "pu": 0.56, "pp": 0.08, "n": 3}
#        name                 league stat       po     pu     pp     mu    line  market    platform
GRID = [("raw49_over",         "nba", "points", 0.49, 0.46, 0.05, 20.4, 20.0, None, "underdog"),
        ("raw48_over_pp10",    "nba", "points", 0.48, 0.42, 0.10, 20.6, 20.0, None, "prizepicks"),
        ("pb1_C",              "nba", "points", 0.52, 0.43, 0.05, 20.4, 20.0, None, "underdog"),
        ("pb1_C_pp10",         "nba", "points", 0.50, 0.40, 0.10, 20.6, 20.0, None, "prizepicks"),
        ("A_both_bases",       "nba", "points", 0.66, 0.30, 0.04, 22.0, 20.0, None, "underdog"),
        ("no_lean_even",       "nba", "points", 0.47, 0.47, 0.06, 20.0, 20.0, None, "underdog"),
        ("raw49_under",        "nba", "points", 0.46, 0.49, 0.05, 19.6, 20.0, None, "underdog"),
        ("under_B",            "nba", "points", 0.30, 0.60, 0.10, 18.0, 20.0, None, "prizepicks"),
        ("raw49_over_mkeven",  "nba", "points", 0.49, 0.46, 0.05, 20.4, 20.0, M_EVEN, "underdog"),
        ("pb1_C_mkeven",       "nba", "points", 0.52, 0.43, 0.05, 20.4, 20.0, M_EVEN, "underdog"),
        ("A_mkover_n4",        "nba", "points", 0.55, 0.40, 0.05, 21.0, 20.0, M_OVER, "underdog"),
        ("raw49_under_mkunder", "nba", "points", 0.46, 0.49, 0.05, 19.6, 20.0, M_UNDER, "prizepicks"),
        ("bones_assists",      "nba", "assists", 0.3673, 0.463, 0.1698, 3.7, 4.0,
         {"po": 0.3725, "pu": 0.4492, "pp": 0.1783, "n": 4}, "prizepicks"),
        ("half_over",          "nba", "points", 0.56, 0.44, 0.0, 21.5, 20.5, None, "underdog"),
        ("half_under",         "nba", "points", 0.45, 0.55, 0.0, 19.5, 20.5, None, "underdog"),
        ("nfl_whole_over",     "nfl", "receptions", 0.49, 0.40, 0.11, 5.4, 5.0, None, "underdog"),
        ("nfl_half_over",      "nfl", "receptions", 0.58, 0.42, 0.0, 5.9, 5.5, None, "underdog")]


def build():
    from sports import board_view
    out = []
    for name, lg, st, po, pu, pp, mu, line, mk, plat in GRID:
        x, _ = board_view.quote_x(lg, st, po, pu, mu, line, mk, L10, platform=plat, model_pp=pp)
        out.append({"name": name, "league": lg, "stat": st, "po": po, "pu": pu, "pp": pp, "mu": mu, "line": line,
                    "mk": mk, "platform": plat, "x": x})
    return out
