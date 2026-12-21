"""auto-tune-1221 review 3 (adversarial pass on review 2, each reproduced first): the new-sports gate showed a raised letter
beside the raw chosen chance (A- at 60%, 0.5U); a single-side offer took the LOWERED favoured side's complement as a HIGHER
chosen chance; a lowered chance could take a row from under the 95% POTD / slip guard; one model version's results tuned
another version; and a result stored late with a known-at before the judge's cursor (or a reader with no settlement time,
CS2 / LoL) was never judged. Pure gradecore (no sport imports)."""
import random
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at
from gradecore import new_sports_policy as nsp
from gradecore import policy

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)
KEY = at.ns_key("points", "full_game", "m", "art")


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for k in ("AUTO_TUNE", "AUTO_TUNE_CBB", "AUTO_TUNE_MAX_STEP", nsp.ARTIFACT_ENV, "SPORTS_NHL_GRADES"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path))
    monkeypatch.setattr(nsp, "status", lambda *a, **k: {"policy": nsp.POLICY, "letters": True, "reasons": []})
    at.reset_cache()
    yield
    at.reset_cache()


def _row(key, side, p, y, t, ev, **kw):
    return dict({"key": key, "side": side, "p": p, "y": y, "t": t.isoformat(), "ev": ev}, **kw)


def _version(tmp_path, monkeypatch, overs_win, key=KEY, ps=(0.53, 0.55, 0.60, 0.96, 0.97)):
    rows = [_row(key, "over", ps[i % len(ps)], int(overs_win), NOW - timedelta(hours=1 + i), f"g{i}") for i in range(900)]
    rows += [_row(key, "under", 0.60, i % 2, NOW - timedelta(hours=1 + i), f"u{i}") for i in range(400)]
    at.daily("cbb", rows, d=tmp_path, now=NOW, force=True)
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()


def _g(po, sides=("over", "under"), version="m", art="art"):
    return nsp.grade("cbb", po, 1 - po, 0.0, sides, "underdog", version, stat="points", scope="full_game",
                     model_artifact_sha256=art)


def _strip(g):
    return {k: v for k, v in g.items() if k != "auto_tune"}


def test_raised_letter_is_never_shown_beside_the_raw_chosen_chance(monkeypatch, tmp_path):
    raw = _g(0.60)
    _version(tmp_path, monkeypatch, overs_win=True)
    g = _g(0.60)
    assert g["auto_tune"]["chances"]["over"] > 0.60
    assert _strip(g) == raw                                                  # was: A- shown at chosen_p 0.60, 0.5U
    assert g["letter"] == policy.grade_offer(g["chosen_p"], 1 - g["chosen_p"], ("over", "under"), "underdog")["grade"].letter


def test_single_side_offer_never_gets_a_higher_chosen_chance(monkeypatch, tmp_path):
    # the model favours Over (.60) but only the Under is offered; the map LOWERS the Over (Overs lost), so the tuned Under
    # (.4 -> higher) must never become the chosen chance
    raw, raw_both = _g(0.60, sides=("under",)), _g(0.60)
    _version(tmp_path, monkeypatch, overs_win=False)
    g = _g(0.60, sides=("under",))
    assert g["auto_tune"]["chances"]["under"] > 0.40                         # the complement went up ...
    assert _strip(g) == raw                                                  # ... and nothing a slip reads moved
    lowered = _g(0.60)                                                       # both sides offered: the Over is lowered
    assert lowered["chosen_side"] == "over" and lowered["chosen_p"] < 0.60
    assert lowered["stake_units"] <= raw_both["stake_units"] and lowered["chances"] == raw_both["chances"]


def test_lowering_never_moves_a_chance_from_under_the_95_percent_guard(monkeypatch, tmp_path):
    raw = _g(0.965)
    _version(tmp_path, monkeypatch, overs_win=False)
    g = _g(0.965)
    assert g["auto_tune"]["chances"]["over"] < 0.965 and _strip(g) == raw   # the chosen chance stays above the guard
    assert at.no_higher((0.94, 0.06, 0.0), (0.96, 0.04, 0.0)) is None
    assert at.no_higher((0.04, 0.96, 0.0), (0.03, 0.97, 0.0)) is None        # an Under at 97%: the same
    assert at.no_higher((0.90, 0.10, 0.0), (0.94, 0.06, 0.0)) == (0.90, 0.10, 0.0)


def test_one_model_version_never_tunes_another(monkeypatch, tmp_path):
    other = _g(0.60, version="m2")
    other_art = _g(0.60, art="art2")
    _version(tmp_path, monkeypatch, overs_win=False)
    assert _g(0.60)["chosen_p"] < 0.60                                       # its own version: lowered
    assert _g(0.60, version="m2") == other and _g(0.60, art="art2") == other_art   # another version / artifact: untouched
    assert at.ns_key("a|b", "c#d", "v@1", None) == "a|b|c#d@v_1~-"


def test_grade_off_and_on_never_raises_units_eligibility_or_letter(monkeypatch, tmp_path):
    # differential: every chance and side set, a raising map and a lowering map
    cases = [(po, sides) for po in [x / 200 for x in range(2, 199)] for sides in (("over",), ("under",), ("over", "under"))]
    off = {c: _g(*c) for c in cases}
    rank = {None: 0, policy.LEAN: 1}
    for overs_win in (True, False):
        _version(tmp_path / str(overs_win), monkeypatch, overs_win)
        monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path / str(overs_win)))
        at.reset_cache()
        for c in cases:
            a, b = off[c], _g(*c)
            assert b["stake_units"] <= a["stake_units"] and (b["slip_ok"] <= a["slip_ok"])
            assert b["chosen_side"] in (a["chosen_side"], None)
            assert b["chosen_p"] is None or (a["chosen_p"] is not None and b["chosen_p"] <= a["chosen_p"] + 1e-12)
            assert rank.get(b["letter"], 2) <= rank.get(a["letter"], 2)
            assert b["chances"] == a["chances"]


# ------------------------------------------------------------------------------------------------------------ E (ledger)
def test_a_late_result_with_an_old_known_at_is_still_judged(tmp_path):
    rows = [_row("pts|full_game", "over", 0.7, i % 2, NOW - timedelta(days=3, hours=i % 20), f"g{i}",
                 known=(NOW - timedelta(days=2)).isoformat()) for i in range(200)]
    at.daily("nba", rows, d=tmp_path, now=NOW - timedelta(days=1))
    doc = at.read_version(tmp_path, at._pointer(tmp_path)["nba"])
    # stored today, but its as-of settlement time is BEFORE the version's known-at cursor (a backfilled result), and a
    # CS2-style row with no settlement time at all (known = its match start, long before the cursor)
    late = _row("pts|full_game", "over", 0.7, 0, NOW - timedelta(days=4), "late", known=(NOW - timedelta(days=3)).isoformat())
    nokn = _row("pts|full_game", "over", 0.7, 0, NOW - timedelta(days=5), "no-known")
    cur = at.window(at.clean_rows(rows + [late, nokn]), at.game_day(NOW), now=NOW)
    at.mark_seen(tmp_path, "nba", cur, NOW)                                  # first seen now (the ledger exists)
    j = at.judge(cur, doc)
    assert j["n"] == 2 and j["clusters"] == 2                                # exactly the two new rows, never the fitted ones
    # a correction (same forecast, other outcome) is a new row too
    fixed = dict(at.clean_rows([rows[0]])[0], y=1 - rows[0]["y"])
    cur2 = at.window(at.clean_rows(rows[1:]) + [fixed], at.game_day(NOW), now=NOW)
    at.mark_seen(tmp_path, "nba", cur2, NOW)
    assert at.judge(cur2, doc)["n"] == 1


def test_seen_ledger_bootstraps_to_known_at_and_is_written_daily(tmp_path):
    rows = [_row("pts|full_game", "over", 0.7, i % 2, NOW - timedelta(days=3, hours=i), f"g{i}") for i in range(50)]
    at.daily("nba", rows, d=tmp_path, now=NOW - timedelta(days=1))
    led = at._read_json(at._seen_path(tmp_path, "nba"))["h"]
    assert len(led) == 50 and max(led.values()) <= at._iso(NOW - timedelta(days=1))   # bootstrap: each row's own time
    more = rows + [_row("pts|full_game", "over", 0.7, 0, NOW - timedelta(days=9), "old-match")]
    r = at.daily("nba", more, d=tmp_path, now=NOW)
    assert r["judge"]["n"] == 1                                              # the late CS2-style row is judged
    led2 = at._read_json(at._seen_path(tmp_path, "nba"))["h"]
    assert len(led2) == 51 and sorted(led2.values())[-1] == at._iso(NOW)


def _drift_schedule(tmp_path, y0):
    t0 = datetime(2026, 10, 1, 15, tzinfo=timezone.utc)
    rows = [_row("pts|full_game", "over", 0.60, y0, t0, "e0")]
    rnd = random.Random(7)

    def seed(key, side, q):
        return 0.5 + (q - 0.5) * 0.8                                     # the layer before auto-tune shrinks every chance

    shown = []
    for day in range(61):
        now = t0 + timedelta(days=day, hours=1)
        if day:                                                          # other markets' Overs AND Unders, every day
            rows += [_row("reb|full_game", rnd.choice(("over", "under")), rnd.uniform(0.5, 0.8), rnd.randint(0, 1),
                          now - timedelta(hours=2), f"d{day}-{i % 4}") for i in range(20)]
        at.daily("cbb", rows, d=tmp_path, now=now, seed=seed)
        name = at._pointer(tmp_path).get("cbb")
        doc = at.read_version(tmp_path, name) if name else None
        c = at.side_chance(None, "pts|full_game", "over", 0.60, doc) if doc else None
        shown.append(seed(None, "over", 0.60) if c is None else c)
    return shown


def test_drift_schedule_with_a_baseline_layer_never_compounds(tmp_path):
    # B again, with a non-identity baseline and other markets' rows of both sides: the effect of the ONE settled .60 Over
    # (won vs lost, everything else equal) is largest the day it arrives and never grows - it is counted once, never
    # re-entered as yesterday's fit - and is gone once the row leaves the window
    won, lost = _drift_schedule(tmp_path / "won", 1), _drift_schedule(tmp_path / "lost", 0)
    effect = [a - b for a, b in zip(won, lost)]
    assert effect[0] > 0.01 and all(e <= effect[0] + 1e-9 for e in effect), effect
    assert effect[-1] == pytest.approx(0.0, abs=1e-9) and max(won) < 0.60


def test_seen_ledger_keys_on_the_reader_id_so_a_remapped_chance_is_not_new(tmp_path):
    rows = [_row("pts|full_game", "over", 0.7, i % 2, NOW - timedelta(days=3, hours=i), f"g{i}", rid=f"f{i}") for i in range(40)]
    at.daily("soccer", rows, d=tmp_path, now=NOW - timedelta(days=1))
    remapped = [dict(r, p=0.69) for r in rows]                             # px-1 re-derived every chance: same forecasts
    r = at.daily("soccer", remapped, d=tmp_path, now=NOW)
    assert r["judge"]["verdict"] == "no_rows"                               # nothing new to judge (no leakage)
    flipped = [dict(remapped[0], y=1 - remapped[0]["y"])] + remapped[1:]     # a corrected outcome IS new
    r = at.daily("soccer", flipped, d=tmp_path, now=NOW + timedelta(days=1))
    assert r["judge"]["n"] == 1
