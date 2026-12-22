"""auto-tune-1221 review 2 (Codex findings, each reproduced on a synthetic fixture first): A the map changes only the SHOWN
chance / letter - stake, slip eligibility and holds read min(raw, tuned) and a market with no own rows never moves; B the prior is
the fixed baseline + a leave-market-out pool, never yesterday's fit (no drift on the 60-day schedule); D one event = one judge
cluster; E rows are selected and judged by when their result became known (late arrivals, corrections); F standard and special
lines never share a table; and AUTO_TUNE off is byte-identical at the new-sports gate. Pure gradecore (no sport imports)."""
import json
import random
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at
from gradecore import new_sports_policy as nsp
from gradecore import policy

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for k in ("AUTO_TUNE", "AUTO_TUNE_CBB", "AUTO_TUNE_MAX_STEP", nsp.ARTIFACT_ENV, "SPORTS_NHL_GRADES"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path))
    at.reset_cache()
    yield
    at.reset_cache()


def _row(key, side, p, y, t, ev, **kw):
    return dict({"key": key, "side": side, "p": p, "y": y, "t": t.isoformat(), "ev": ev}, **kw)


# ------------------------------------------------------------------------------------------------------------ B
def test_b_one_win_is_counted_once_no_drift_over_60_days(tmp_path):
    # Codex: one .60 Over won, then only different-market Unders were added daily; reusing yesterday's fit as the prior took
    # the same .60 Over to 62% (d1), 65.26% (d7), 69.64% (d30), 71.33% (d60). Fixed baseline + leave-market-out pool: never up.
    t0 = datetime(2026, 10, 1, 15, tzinfo=timezone.utc)
    rows = [_row("pts|full_game", "over", 0.60, 1, t0, "e0")]
    rnd = random.Random(1)
    shown = {}
    for day in range(61):
        now = t0 + timedelta(days=day, hours=1)
        if day:
            rows += [_row("reb|full_game", "under", rnd.uniform(0.5, 0.8), rnd.randint(0, 1), now - timedelta(hours=2),
                          f"d{day}-{i % 4}") for i in range(20)]
        r = at.daily("cbb", rows, d=tmp_path, now=now)
        assert r["event"] in ("fit", "skip", "revert")
        doc = at.read_version(tmp_path, at._pointer(tmp_path)["cbb"]) if at._pointer(tmp_path).get("cbb") else None
        c = at.side_chance(None, "pts|full_game", "over", 0.60, doc) if doc else None
        shown[day] = 0.60 if c is None else c                                # no own table: the base layer (raw here)
    assert shown[1] < 0.62                                                   # one win moves it less than a step
    for a, b in zip(range(1, 60), range(2, 61)):
        assert shown[b] <= shown[a] + 1e-9, (a, shown[a], shown[b])          # never compounds upward
    assert shown[60] <= shown[1] and shown[30] < 0.615 and shown[60] < 0.61
    assert shown[60] == 0.60                                                 # its row left the window: back to the base


# ------------------------------------------------------------------------------------------------------------ D
def test_d_five_timestamps_of_one_event_are_one_cluster(tmp_path):
    rows = [_row("pts|full_game", "over", rnd_p, 1, NOW - timedelta(days=1, hours=h), f"g{h}")
            for h, rnd_p in enumerate([0.6, 0.65, 0.7, 0.75, 0.8] * 40)]
    at.daily("nba", rows, d=tmp_path, now=NOW - timedelta(days=1))
    doc = at.read_version(tmp_path, at._pointer(tmp_path)["nba"])
    # the next day: ONE game, five props at five different times, every favoured side lost
    new = [_row("pts|full_game", "over", 0.8, 0, NOW - timedelta(hours=1 + i), "the-one-game") for i in range(5)]
    j = at.judge(at.clean_rows(rows + new), doc)
    assert j["n"] == 5 and j["clusters"] == 1 and j["verdict"] == "keep"     # one piece of evidence, below the minimum
    many = [_row("pts|full_game", "over", 0.8, 0, NOW - timedelta(hours=1), f"game{i}") for i in range(5)]
    assert at.judge(at.clean_rows(rows + many), doc)["clusters"] == 5
    counts = {}
    assert at.clean_rows([dict(new[0], ev=None)], counts) == [] and counts == {"no_event": 1}


# ------------------------------------------------------------------------------------------------------------ E
def test_e_late_arrivals_and_corrections_are_selected_and_judged_by_known_at(tmp_path):
    rows = [_row("pts|full_game", "over", 0.7, i % 2, NOW - timedelta(days=2, hours=i % 20), f"g{i}",
                 known=(NOW - timedelta(days=2) + timedelta(hours=1)).isoformat()) for i in range(200)]
    at.daily("nba", rows, d=tmp_path, now=NOW - timedelta(days=1))
    doc = at.read_version(tmp_path, at._pointer(tmp_path)["nba"])
    assert at._t(doc["known_to"]) == NOW - timedelta(days=2) + timedelta(hours=1)
    # a game played 70 days ago whose result arrived today: outside a forecast-time window, inside the known-at one
    late = _row("pts|full_game", "over", 0.7, 0, NOW - timedelta(days=70), "late-game", known=(NOW - timedelta(hours=2)).isoformat())
    # a correction: an already-fitted row whose result was re-settled today (a later receipt, same forecast)
    fixed = dict(rows[0], y=1 - rows[0]["y"], known=(NOW - timedelta(hours=1)).isoformat())
    cur = [r for r in rows if r is not rows[0]] + [fixed, late]
    w = at.window(at.clean_rows(cur), at.game_day(NOW), now=NOW)
    assert any(r["ev"] == "late-game" for r in w)
    j = at.judge(w, doc)
    assert j["n"] == 2 and j["clusters"] == 2                                # exactly the late arrival and the correction
    # a text max of settled_at would miss both: the known-at cursor is parsed, not a string
    assert at._cursor(doc) < at._t(late["known"])


# ------------------------------------------------------------------------------------------------------------ F
def test_f_special_lines_never_share_a_table_with_standard_lines():
    rnd = random.Random(4)
    std = [_row("pts|full_game", rnd.choice(("over", "under")), rnd.uniform(0.5, 0.8), rnd.randint(0, 1),
                NOW - timedelta(days=rnd.uniform(0, 30)), f"s{i}") for i in range(1500)]
    gob = [_row("pts|full_game", "over", 0.75, 0, NOW - timedelta(days=rnd.uniform(0, 30)), f"b{i}", cls="goblin")
           for i in range(1500)]                                             # goblins that all lose
    alone = at.fit_tables(at.clean_rows(std), "2026-12-21", {}, step=0.05)
    mixed = at.fit_tables(at.clean_rows(std + gob), "2026-12-21", {}, step=0.05)
    for g in ("*|over", "*|under", "pts|full_game|over", "pts|full_game|under"):
        assert mixed[g] == alone[g]                                          # not one goblin row in a standard table
    assert "pts|full_game#goblin|over" in mixed and "*#goblin|over" in mixed
    assert at.side_chance(None, "pts|full_game", "over", 0.75, {"tables": mixed}, cls="goblin") < 0.75 - 0.04
    assert at.side_chance(None, "pts|full_game", "over", 0.75, {"tables": mixed}, cls="demon") is None   # no demon rows
    assert at.line_class("Standard") == at.line_class(None) == at.line_class("balanced") == at.STD


# ------------------------------------------------------------------------------------------------------------ A
def _cbb_version(tmp_path, overs_win=True, key=at.ns_key("points", "full_game", "m", None)):
    # Overs at .60 that keep winning: the tuned map raises the shown .60 Over
    rows = [_row(key, "over", (0.53, 0.55, 0.60)[i % 3], int(overs_win or i % 3 == 0), NOW - timedelta(hours=1 + i), f"g{i}")
            for i in range(600)]
    rows += [_row(key, "under", 0.60, i % 2, NOW - timedelta(hours=1 + i), f"u{i}") for i in range(400)]
    at.daily("cbb", rows, d=tmp_path, now=NOW, force=True)


def _letters_on(monkeypatch):
    monkeypatch.setattr(nsp, "status", lambda *a, **k: {"policy": nsp.POLICY, "letters": True, "reasons": []})


def _grade(stat="points"):
    return nsp.grade("cbb", 0.60, 0.40, 0.0, ("over", "under"), "underdog", "m", stat=stat, scope="full_game")   # B+ 0.5U


def _lean():
    return nsp.grade("cbb", 0.545, 0.455, 0.0, ("over", "under"), "underdog", "m", stat="points", scope="full_game")


def test_a_a_raised_shown_chance_never_raises_the_stake_or_eligibility(monkeypatch, tmp_path):
    _letters_on(monkeypatch)
    raw, raw_reb, raw_lean = _grade(), _grade("rebounds"), _lean()
    assert raw["letter"] == "B+" and raw["stake_units"] > 0 and "auto_tune" not in raw
    assert raw_lean["letter"] == policy.LEAN and raw_lean["stake_units"] == 0.0
    _cbb_version(tmp_path)
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    g = _grade()
    assert g["auto_tune"]["chances"]["over"] > 0.60                         # the tuned chance rides along ...
    # ... and changes nothing a member sees or a slip reads (Codex: was A- 1U; review 3: the shown letter must match the
    # chosen chance members are shown, so no raised letter either)
    assert {k: v for k, v in g.items() if k != "auto_tune"} == raw
    assert g["auto_tune"]["raw_chances"]["over"] == pytest.approx(0.60) and g["auto_tune"]["v"].startswith("auto-cbb-")
    lean = _lean()                                                           # a Lean stays a Lean at 0U
    assert lean["auto_tune"]["chances"]["over"] > 0.545
    assert {k: v for k, v in lean.items() if k != "auto_tune"} == raw_lean
    # an unseen stat has no own table: byte-identical (Codex: it moved to .612497 through the pooled map)
    assert json.dumps(_grade("rebounds"), sort_keys=True) == json.dumps(raw_reb, sort_keys=True)


def test_a_a_lowered_chance_lowers_the_gate_chance_and_never_the_side(monkeypatch, tmp_path):
    _letters_on(monkeypatch)
    raw = _grade()
    _cbb_version(tmp_path, overs_win=False)
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    g = _grade()
    assert g["auto_tune"]["chances"]["over"] < 0.60 and g["chosen_side"] == "over"
    assert g["chosen_p"] == pytest.approx(g["auto_tune"]["chances"]["over"])  # the gate reads the lower chance
    assert g["stake_units"] <= raw["stake_units"]


def test_a_withheld_row_keeps_raw_checked_chances_beside_the_tuned_ones(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_NEWSPORTS_OPEN", "0")  # exercise the withheld cohort explicitly
    # no release artifact: withheld. "chances" stays the raw decided chance (what member._model_band compares with the
    # forecast), the tuned chance and version ride along - and nothing is ever a pick
    _cbb_version(tmp_path)
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    g = _grade()
    assert g["letters"] is False and g["letter"] is None and g["stake_units"] == 0.0 and g["slip_ok"] is False
    assert g["chances"]["over"] == pytest.approx(0.60)
    assert g["auto_tune"]["chances"]["over"] > 0.60 and g["auto_tune"]["raw_chances"] == g["chances"]


def test_a_no_higher_keeps_the_lower_favoured_chance():
    assert at.no_higher((0.55, 0.45, 0.0), (0.6, 0.4, 0.0)) == (0.55, 0.45, 0.0)
    assert at.no_higher((0.65, 0.35, 0.0), (0.6, 0.4, 0.0)) is None
    assert at.no_higher((0.35, 0.65, 0.0), (0.4, 0.6, 0.0)) is None          # an Under favoured higher: base
    assert at.no_higher((0.45, 0.55, 0.0), (0.4, 0.6, 0.0)) == (0.45, 0.55, 0.0)
    assert at.no_higher(None, (0.6, 0.4, 0.0)) is None


def test_off_is_byte_identical_at_the_new_sports_gate(monkeypatch, tmp_path):
    _letters_on(monkeypatch)
    before = [json.dumps(nsp.grade("cbb", po, 1 - po - pp, pp, sides, "prizepicks", "m", stat="points", scope="full_game"),
                         sort_keys=True, default=str)
              for po in (0.3, 0.5, 0.6, 0.7) for pp in (0.0, 0.05) for sides in (("over",), ("over", "under"))]
    _cbb_version(tmp_path)
    for env in ({}, {"AUTO_TUNE": "0"}, {"AUTO_TUNE": "1", "AUTO_TUNE_CBB": "0"}):
        for k in ("AUTO_TUNE", "AUTO_TUNE_CBB"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        at.reset_cache()
        after = [json.dumps(nsp.grade("cbb", po, 1 - po - pp, pp, sides, "prizepicks", "m", stat="points", scope="full_game"),
                            sort_keys=True, default=str)
                 for po in (0.3, 0.5, 0.6, 0.7) for pp in (0.0, 0.05) for sides in (("over",), ("over", "under"))]
        assert after == before, env
