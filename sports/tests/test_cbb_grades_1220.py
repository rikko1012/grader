"""grades-cbb-1220: cbb-1 projection + chances (library only, not served: REPORT.md 2026-12-20 held it on Over/Under balance)."""
import math
from datetime import datetime, timedelta, timezone

from sports.new_sports import cbb_grades as G

T0 = datetime(2026, 12, 1, 1, tzinfo=timezone.utc)


def box(player, i, start, *, pts=12, reb=5, ast=3, mins=30, opp="OPP", opp_id="77", starter=True, pos="G", **over):
    s = {"min": float(mins), "pts": float(pts), "reb": float(reb), "ast": float(ast), "fg3m": 2.0, "stl": 1.0, "blk": 0.0,
         "tov": 2.0, "fga": 10.0, "fta": 3.0, "fg3a": 5.0, "fouls": 2.0}
    s.update(over)
    seen = (start + timedelta(hours=3)).isoformat()
    return {"sport": "cbb", "source": "espn", "event_id": f"cbb:espn:{player}-{i}", "player_id": f"cbb:espn:{player}",
            "team": "AAA", "opponent": opp, "start": start.isoformat(), "observed_at": seen, "known_at": seen,
            "scope": "full_game", "stats": s,
            "context": {"completed": True, "position": pos, "starter": starter, "ejected": False, "opponent_id": opp_id}}


def population(n_players=12, games=8, end=T0):
    rows = []
    for p in range(n_players):
        for g in range(games):
            rows.append(box(f"pop{p}", g, end - timedelta(days=2 * (games - g)), pts=8 + (p + g) % 9, reb=3 + g % 4,
                            opp="TUF" if g % 2 else "SFT", opp_id="1" if g % 2 else "2"))
    return rows


def test_chances_sum_to_one_and_push_only_on_whole_lines():
    for mean, d, line in ((14.2, 2.1, 14.5), (14.2, 2.1, 14.0), (0.8, 1.0, 0.5), (3.3, 1.2, 3.0)):
        po, pu, pp = G.chances(mean, d, line)
        assert math.isclose(po + pu + pp, 1.0, abs_tol=1e-9)
        assert (pp > 0) == (line == int(line))
    # a larger mean never lowers the Over chance; wider dispersion pulls a far line toward 50%
    assert G.chances(16, 2, 14.5)[0] > G.chances(12, 2, 14.5)[0]
    assert G.chances(20, 3, 14.5)[0] < G.chances(20, 1.0001, 14.5)[0]
    assert G.chances(0, 2, 14.5) is None and G.chances(10, 2, None) is None


def test_projection_needs_five_complete_games_and_missing_is_never_zero():
    pri = G.fit_priors(population(), T0.isoformat())
    hist = [box("x", i, T0 - timedelta(days=i + 1)) for i in range(4)]
    assert G.project(hist, "points", pri, as_of=T0.isoformat())["skip"] == "insufficient_history"
    # a game missing a component is skipped, not read as 0
    broken = box("x", 9, T0 - timedelta(days=9))
    del broken["stats"]["ast"]
    assert G.project(hist + [broken], "points", pri, as_of=T0.isoformat())["skip"] == "insufficient_history"
    full = hist + [box("x", 5, T0 - timedelta(days=6)), box("x", 6, T0 - timedelta(days=7))]
    out = G.project(sorted(full, key=lambda r: r["start"], reverse=True), "pra", pri, as_of=T0.isoformat())
    assert out["games"] == 6 and 15 < out["mean"] < 25 and set(out["components"]) == {"pts", "reb", "ast"}


def test_games_inside_twelve_hours_of_the_forecast_are_not_inputs():
    pri = G.fit_priors(population(), T0.isoformat())
    hist = [box("y", i, T0 - timedelta(days=i + 1)) for i in range(5)]
    late = box("y", 99, T0 - timedelta(hours=6), pts=60)
    a = G.project(hist, "points", pri, as_of=T0.isoformat())
    b = G.project([late] + hist, "points", pri, as_of=T0.isoformat())
    assert a["mean"] == b["mean"]


def test_opponent_factor_raises_the_soft_defense_and_maps_espn_ids():
    rows = population()
    pri = G.fit_priors(rows, (T0 + timedelta(days=1)).isoformat())
    assert pri["ids"] == {"1": "TUF", "2": "SFT"}
    hist = sorted([box("z", i, T0 - timedelta(days=i + 1)) for i in range(8)], key=lambda r: r["start"], reverse=True)
    # make SFT a soft defense: everybody scores more against it
    soft = [dict(r, stats=dict(r["stats"], pts=r["stats"]["pts"] + 6)) if r["opponent"] == "SFT" else r for r in rows]
    pri = G.fit_priors(soft, (T0 + timedelta(days=1)).isoformat())
    hi = G.project(hist, "points", pri, opponent="SFT", as_of=T0.isoformat())
    lo = G.project(hist, "points", pri, opponent="TUF", as_of=T0.isoformat())
    none = G.project(hist, "points", pri, opponent=None, as_of=T0.isoformat())
    assert hi["mean"] > none["mean"] > lo["mean"] and hi["opponent_used"] and not none["opponent_used"]


def test_side_of_and_the_module_is_not_wired_into_members():
    assert G.side_of(.6, .4) == "over" and G.side_of(.4, .6) == "under" and G.side_of(.5, .5) is None
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    for f in ("sports/new_sports/member.py", "workspace_newsports.py"):
        assert "cbb_grades" not in (root / f).read_text(encoding="utf-8"), f
