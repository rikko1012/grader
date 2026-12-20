"""grades-cbb-1220: cbb-1 projection, chances, the CBB grade gate (SPORTS_CBB_GRADES) and its member-snapshot wiring."""
import json
import math
from datetime import datetime, timedelta, timezone

import pytest

from sports.new_sports import cbb_grades as G, member, store
from sports.tests import test_new_sports_member_1211 as S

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


@pytest.fixture
def cbb_on(monkeypatch):
    monkeypatch.setenv(G.FLAG, "1")


def test_chances_sum_to_one_and_push_only_on_whole_lines():
    for mean, d, line in ((14.2, 2.1, 14.5), (14.2, 2.1, 14.0), (0.8, 1.0, 0.5), (3.3, 1.2, 3.0)):
        po, pu, pp = G.chances(mean, d, line)
        assert math.isclose(po + pu + pp, 1.0, abs_tol=1e-9)
        assert (pp > 0) == (line == int(line))
    # a larger mean never lowers the Over chance; wider dispersion pulls a far line toward 50%
    assert G.chances(16, 2, 14.5)[0] > G.chances(12, 2, 14.5)[0]
    assert G.chances(20, 3, 14.5)[0] < G.chances(20, 1.0001, 14.5)[0]
    assert G.chances(0, 2, 14.5) is None and G.chances(10, 2, None) is None


def test_shrink_keeps_the_side_and_moves_toward_half():
    po, pu, _ = G.chances(9.0, 2.16, 12.5)
    so, su, _ = G.shown("points", 9.0, 2.16, 12.5)
    assert (po > pu) == (so > su) and abs(su - .5) < abs(pu - .5)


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


def test_grade_row_lean_on_the_model_side_no_letter_switch_off(cbb_on, monkeypatch):
    assert G.LETTER_STATS == frozenset()          # the Dec 20 walk-forward passed no market
    pol = G.grade_row("points", .41, .59, 0.0, ("over", "under"), "prizepicks")
    assert pol["letter"] == "Lean" and pol["chosen_side"] == "under" and pol["stake_units"] == 0.0
    assert not pol["slip_ok"] and not pol["letters"] and pol["label"] == "Lean Under"
    # the model's side is not offered: no Lean, no side
    one = G.grade_row("points", .41, .59, 0.0, ("over",), "underdog")
    assert one["letter"] is None and one["chosen_side"] is None and one["label"] == "Model estimate"
    monkeypatch.setenv(G.FLAG, "0")
    assert G.grade_row("points", .41, .59, 0.0, ("over", "under"), "prizepicks") is None
    assert G.grade_row("points", .41, .59, 0.0, ("over", "under"), "prizepicks", env={G.FLAG: "1"}) is not None


def test_a_passing_market_takes_the_shared_policy_letter(cbb_on, monkeypatch):
    monkeypatch.setattr(G, "LETTER_STATS", frozenset({"points"}))
    pol = G.grade_row("points", .30, .70, 0.0, ("over", "under"), "prizepicks")
    assert pol["letters"] and pol["letter"] not in (None, "Lean") and pol["slip_ok"] and pol["chosen_side"] == "under"
    assert pol["stake_units"] > 0
    # sub-threshold on a passing market: still a Lean, 0U
    lean = G.grade_row("points", .49, .51, 0.0, ("over", "under"), "prizepicks")
    assert lean["letter"] == "Lean" and lean["stake_units"] == 0.0


def _publish(root, monkeypatch, offers, hist_rows, p_over=0.7):
    S.offers_file(root, "cbb", offers)
    for o in offers:
        S.put(root, S.receipt(o, p_over=p_over, ident=dict(S.proof(o), team_id="5", opponent_id="2")))
    if hist_rows:
        store.append(root / "cbb" / "history.db", hist_rows)
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    out = member.run(root, sports=["cbb"])
    assert out["sports"]["cbb"]["status"] == "ok", out
    return S.snap(root, "cbb")


def _history(o, now):
    pid = f"cbb:espn:P-{o['offer_id']}"
    own = [dict(box(f"P-{o['offer_id']}", i, now - timedelta(days=2 * i + 1), pts=20 + i % 3, opp="SFT", opp_id="2"),
                player_id=pid, event_id=f"cbb:espn:own-{i}") for i in range(8)]
    pop = population(end=now - timedelta(days=1))
    for r in pop:
        r["observed_at"] = r["known_at"] = (datetime.fromisoformat(r["start"]) + timedelta(hours=3)).isoformat()
    return own + pop


def test_member_snapshot_rows_get_cbb1_chance_and_lean(tmp_path, cbb_on, monkeypatch):
    S.clock()
    o = S.offer("cbb", "c1", line=29.5, stat="points")
    doc = _publish(tmp_path, monkeypatch, [o], _history(o, S.NOW))
    row = S.joined(doc)[0]
    assert row["identity"]["opponent_id"] == "2"
    c = row["cbb1"]
    assert c["model"] == "cbb-1" and c["games"] == 8 and c["opponent"] is True
    assert math.isclose(c["p_over"] + c["p_under"] + c["p_push"], 1.0, abs_tol=1e-9)
    pol = row["policy"]
    assert pol["policy"] == "cbb-1" and pol["letter"] == "Lean" and pol["chosen_side"] == "under"   # ~21 points vs 29.5
    assert pol["stake_units"] == 0.0 and not pol["slip_ok"]
    assert doc["counts"]["cbb1"] == 1 and doc["counts"]["cbb1_opponent"] == 1 and (tmp_path / "cbb" / G.PRIORS_FILE).is_file()
    # the read path keeps the Lean while on; =0 turns the stored rows back into ns-gp-1 "Model estimate" rows
    st, body = member.board(tmp_path, "cbb", env={member.switch_name("cbb"): "1", G.FLAG: "1"})
    assert st == 200 and json.loads(body)["rows"][0]["policy"]["letter"] == "Lean"
    member._BOARD.clear()
    st, body = member.board(tmp_path, "cbb", env={member.switch_name("cbb"): "1", G.FLAG: "0"})
    off = json.loads(body)["rows"][0]["policy"]
    assert off["policy"] == "ns-gp-1" and off["letter"] is None and off["label"] == "Model estimate"
    member._BOARD.clear()
    # a Lean is never a slip leg
    v = member.validate(tmp_path, "cbb", {"id": row["row_id"], "side": "under", "rev": row["offer"]["revision"],
                                          "line": str(row["offer"]["line"])}, env={member.switch_name("cbb"): "1"})
    assert v[1]["ok"] is False and "withheld" in v[1]["problems"]


def test_switch_off_or_no_history_leaves_the_snapshot_unchanged(tmp_path, monkeypatch):
    S.clock()
    o = S.offer("cbb", "c2", line=29.5, stat="points")
    monkeypatch.setenv(G.FLAG, "0")
    doc = _publish(tmp_path / "a", monkeypatch, [o], _history(o, S.NOW))
    row = S.joined(doc)[0]
    assert "cbb1" not in row and row["policy"]["policy"] == "ns-gp-1" and "cbb1" not in doc["counts"]
    monkeypatch.setenv(G.FLAG, "1")
    member._BOARD.clear()
    doc = _publish(tmp_path / "b", monkeypatch, [S.offer("cbb", "c3", line=29.5, stat="points")], [])
    row = S.joined(doc)[0]
    assert "cbb1" not in row and row["policy"]["policy"] == "ns-gp-1"
    assert doc["counts"]["cbb1_unavailable"] == "no_priors"


def test_time_budget_and_bytes_bound_the_work(monkeypatch, tmp_path):
    pri = G.fit_priors(population(), T0.isoformat())
    monkeypatch.setattr(G, "priors_cached", lambda *a, **k: pri)
    row = {"forecast": {"id": "f"}, "identity": {"player_id": "cbb:espn:none"},
           "offer": {"stat": "points", "scope": "full_game", "variant": "standard", "line": 10.5, "sides": {"over": {}, "under": {}}}}
    doc = {"sport": "cbb", "counts": {}, "rows": [dict(row), dict(row)]}
    ticks = iter([0.0, 100.0, 100.0, 100.0])
    assert G.attach(tmp_path, doc, T0, {G.FLAG: "1"}, clock=lambda: next(ticks)) == 0
    assert doc["counts"]["cbb1_limited"] == 1 and "cbb1" not in doc["rows"][0]
    doc = {"sport": "cbb", "counts": {}, "rows": [dict(row)]}
    assert G.attach(tmp_path, doc, T0, {G.FLAG: "1"}, room=100) == 0 and doc["counts"]["cbb1_limited"] == 1
    # a player with no history is skipped (keeps the ns-gp-1 policy), never given a chance
    doc = {"sport": "cbb", "counts": {}, "rows": [dict(row)]}
    assert G.attach(tmp_path, doc, T0, {G.FLAG: "1"}) == 0 and doc["counts"]["cbb1_skipped"] == 1


def test_roster_inferred_rows_keep_their_research_only_policy(monkeypatch, tmp_path):
    pri = G.fit_priors(population(), T0.isoformat())
    monkeypatch.setattr(G, "priors_cached", lambda *a, **k: pri)
    pol = {"policy": "ns-gp-1", "letter": None, "label": "Model estimate"}
    row = {"forecast": {"id": "f"}, "identity": {"player_id": "cbb:espn:x"}, "inferred_roster": True, "policy": pol,
           "offer": {"stat": "points", "scope": "full_game", "variant": "standard", "line": 10.5, "sides": {"over": {}, "under": {}}}}
    doc = {"sport": "cbb", "counts": {}, "rows": [row]}
    assert G.attach(tmp_path, doc, T0, {G.FLAG: "1"}) == 0
    assert row["policy"] is pol and "cbb1" not in row and doc["counts"]["cbb1_inferred_roster"] == 1


def test_priors_read_through_the_archive_view(tmp_path):
    """store_rows streams the latest correction per (event, player), live store read through source_archive.view."""
    rows = population(n_players=11, games=6)
    fix = dict(rows[0], stats=dict(rows[0]["stats"], pts=40.0))
    fix["observed_at"] = fix["known_at"] = (datetime.fromisoformat(rows[0]["observed_at"]) + timedelta(hours=1)).isoformat()
    store.append(tmp_path / "history.db", rows + [fix])
    got = list(G.store_rows(tmp_path / "history.db", (T0 - timedelta(days=60)).isoformat())())
    assert len(got) == len(rows)
    first = [r for r in got if r["player_id"] == rows[0]["player_id"] and r["start"] == rows[0]["start"]]
    assert len(first) == 1 and first[0]["stats"]["pts"] == 40.0 and first[0]["context"]["opponent_id"] in ("1", "2")
    a = G.fit_priors(G.store_rows(tmp_path / "history.db", (T0 - timedelta(days=60)).isoformat()), T0.isoformat())
    assert a["rows"] == len(rows) and a["ids"] == {"1": "TUF", "2": "SFT"}
