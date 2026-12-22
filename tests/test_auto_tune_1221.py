"""auto-tune-1221 on the web service: the CS2 board / card / record hook, the soccer / tennis member hook, the new-sports gate,
the daily CS2 runner and the server switch. Off (AUTO_TUNE unset / 0 / AUTO_TUNE_<SPORT>=0) = byte-identical to before."""
import json
import random
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for k in ("AUTO_TUNE", "AUTO_TUNE_CS2", "AUTO_TUNE_TENNIS", "AUTO_TUNE_NHL", "SCOUT_CAL_CHANCE", "CAL_TIER_1220",
              "CAL_TIER_1220_OWNER_ON"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path / "auto"))
    at.reset_cache()
    yield
    at.reset_cache()


def _rows(keys, n=3000, seed=3, under_slope=0.2, over_slope=0.6):
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        p = rnd.uniform(0.5, 0.85)
        side = rnd.choice(("over", "under"))
        true = 0.5 + (p - 0.5) * (under_slope if side == "under" else over_slope)
        out.append({"key": rnd.choice(keys), "side": side, "p": p, "y": int(rnd.random() < true),
                    "t": (NOW - timedelta(days=rnd.uniform(0, 50))).isoformat(), "ev": f"m{i // 4}"})
    return out


def _fit(sport, keys):
    return at.daily(sport, _rows(keys), d=at.default_dir(), now=NOW)


def _on(monkeypatch):
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()


# ------------------------------------------------------------------------------------------------------------ CS2
def _row(p=0.66, prop="hs", grade="B+", units=1.0, side="Less", scope="12"):
    return {"side": side, "p": p, "grade": grade, "units": units, "prop": prop, "scope": scope, "model_grade": grade,
            "reason": f"Model {p:.1%} on Under", "confidence": "medium"}


def test_cs2_rows_off_are_the_same_object_and_on_never_raise_a_stake(monkeypatch):
    import esports_cal
    import grader
    _fit("cs2", ("hs|12", "kills|12"))
    rows = [_row(), _row(0.72, "kills", "A-", 1.5, "More"), _row(0.56, "hs", "B-", 0.5), _row(0.8, "kills", "A+", 2.0, "Less")]
    keep = json.dumps(rows, sort_keys=True)
    assert esports_cal.cs2_rows(rows) is rows                          # AUTO_TUNE unset
    _on(monkeypatch)
    out = esports_cal.cs2_rows(rows)
    assert out is not rows and json.dumps(rows, sort_keys=True) == keep
    for raw, x in zip(rows, out):
        assert x["cal_v"].startswith("auto-cs2-2026-12-21:") and x["p_raw"] == raw["p"] and x["side"] == raw["side"]
        assert x["p"] >= 0.5 and abs(x["p"] - raw["p"]) <= 0.02 + 0.001   # first day: at most one step from the raw chance
        assert x["units"] <= raw["units"]
        assert x["grade"] in (grader.grade_from_p(x["p"]), "LEAN")
    monkeypatch.setenv("AUTO_TUNE_CS2", "0")
    assert esports_cal.cs2_rows(rows) is rows
    monkeypatch.setenv("AUTO_TUNE_CS2", "1")
    monkeypatch.setenv("AUTO_TUNE", "0")
    assert esports_cal.cs2_rows(rows) is rows


def test_cs2_card_and_record_use_the_live_daily_version(monkeypatch, tmp_path):
    import esports_cal
    _fit("cs2", ("hs|12", "kills|12"))
    _on(monkeypatch)
    res = {"grade": {"prop": "hs", "p_more": 0.3, "p_less": 0.7, "grade": "C", "grade_less": "B+", "units": 0.0,
                     "units_less": 1.0}, "verdict": _row(0.7), "scope": "12"}
    out = esports_cal.cs2_card(res)
    assert out["grade"]["p_less"] >= 0.5 and out["grade"]["p_more"] + out["grade"]["p_less"] == pytest.approx(1, abs=2e-3)
    assert out["grade"]["units_less"] <= 1.0 and out["cal_v"].startswith("auto-cs2-")
    doc = esports_cal.mark_live(tmp_path, now=NOW)
    assert doc["tags"][-1]["kind"] == "auto"
    assert esports_cal.mark_live(tmp_path, now=NOW + timedelta(hours=1)) is not None
    assert len(esports_cal.live_doc()["tags"]) == 1                    # the same version is entered once
    ex = {"rows": [{"p": 0.7, "prop": "hs", "scope": "12", "logged": "2026-12-20T10:00:00+00:00"},
                   {"p": 0.7, "prop": "hs", "scope": "12", "logged": "2026-12-22T10:00:00+00:00"}], "pushes": []}
    fx = esports_cal.forward_export(ex)
    assert fx["rows"][0] == ex["rows"][0] and fx["rows"][1]["cal_v"].startswith("auto-cs2-") and fx["rows"][1]["p_raw"] == 0.7


def test_cs2_record_prints_daily_rows_as_logged_after_auto_tune_is_switched_off(monkeypatch, tmp_path):
    # review 2026-12-21: AUTO_TUNE=0 is exact - rows logged under a daily version print as logged, with or without cal-tier
    import esports_cal
    ex = {"rows": [{"p": 0.7, "prop": "hs", "scope": "12", "logged": "2026-12-22T10:00:00+00:00"},
                   {"p": 0.7, "prop": "hs", "scope": "12", "logged": "2026-12-24T10:00:00+00:00"}], "pushes": []}
    esports_cal.configure(tmp_path)
    assert esports_cal.forward_export(ex) is ex                         # never on: unchanged
    _fit("cs2", ("hs|12", "kills|12"))
    _on(monkeypatch)
    esports_cal.mark_live(tmp_path, now=NOW)
    on = esports_cal.forward_export(ex)
    monkeypatch.setenv("AUTO_TUNE", "0")
    at.reset_cache()
    assert esports_cal._obj() is None and esports_cal.cs2_rows([_row()])[0] == _row()   # live chances: as before
    esports_cal.mark_live(tmp_path, now=NOW + timedelta(days=2))        # the switch-off is entered ("none")
    assert esports_cal.live_doc()["tags"][-1]["kind"] == "none"
    assert on["rows"][0]["cal_v"].startswith("auto-cs2-")
    assert esports_cal.forward_export(ex) is ex                         # off, no other layer: as logged
    off = esports_cal.forward_export(ex, doc=esports_cal.live_doc())    # off, another layer on (doc read): still as logged
    assert off["rows"] == ex["rows"]


# ------------------------------------------------------------------------------------------------------------ soccer / tennis
def _f(p=0.72, stat="games_won", scope="set1", sport="tennis", side="under", grade="A", **k):
    from offer_contracts import expansion_reliability as rel
    po = p if side == "over" else 1 - p
    return {"id": "x", "sport": sport, "stat": stat, "scope": scope, "line": 4.5, "side": side, "platform": "prizepicks",
            "p_over": po, "p_under": 1 - po, "p_push": 0.0, "p_side": p, "projection": 3.5, "range80": [3, 7], "sample": 9,
            "grade": grade, "units": 0.0, "model_version": rel.COUNT, **k}


def test_expansion_hook_off_is_byte_identical_and_on_never_raises_a_letter(monkeypatch):
    from offer_contracts import expansion_cal_tier as ect, expansion_px as px
    _fit("tennis", ("games_won|set1", "aces|full_game"))
    cases = [_f(p, st, sc, side=s) for p in (0.55, 0.62, 0.7, 0.85) for st, sc in (("games_won", "set1"), ("aces", "full_game"))
             for s in ("over", "under")]
    unset = [json.dumps(ect.correct(px.correct(c, lambda p: "B"), lambda p: "B", "standard"), sort_keys=True) for c in cases]
    _on(monkeypatch)
    base = [px.correct(c, lambda p: "B") for c in cases]
    on = [ect.correct(b, lambda p: "A+", "standard") for b in base]
    assert sum(1 for o in on if o.get("ct")) >= 8
    for b, o in zip(base, on):
        if o.get("ct"):
            assert o["ct"].startswith("auto-tennis-") and o["side"] == b["side"] and o["p_side"] >= 0.5 - 1e-9
            assert o["grade"] == b["grade"]                            # the rule says A+, the stored letter caps it
    g = _f()
    assert ect.correct(g, lambda p: "B", "goblin") is g                # still standard lines only
    monkeypatch.setenv("AUTO_TUNE_TENNIS", "0")
    assert [json.dumps(ect.correct(px.correct(c, lambda p: "B"), lambda p: "B", "standard"), sort_keys=True)
            for c in cases] == unset


# ------------------------------------------------------------------------------------------------------------ new sports
def test_new_sports_gate_reads_the_daily_map_only_when_on(monkeypatch):
    from gradecore import new_sports_policy as nsp
    _fit("nhl", (at.ns_key("points", "full_game", "nhl-mv", "x"),))   # review 3: keyed by model version + artifact
    args = ("nhl", 0.62, 0.33, 0.05, ("over", "under"), "prizepicks", "nhl-mv")
    kw = dict(env={"SCOUT_NEWSPORTS_OPEN": "0"}, stat="points", scope="full_game", model_artifact_sha256="x")
    off = json.dumps(nsp.grade(*args, **kw), sort_keys=True)
    _on(monkeypatch)
    on = nsp.grade(*args, **kw)
    # review 2 (G): a withheld row keeps its raw checked chances; the tuned ones and the version ride beside them
    assert json.dumps(on, sort_keys=True) != off and not on["letters"] and on["chances"] == json.loads(off)["chances"]
    tuned = on["auto_tune"]["chances"]
    assert tuned["over"] >= 0.5 and tuned["over"] + tuned["under"] == pytest.approx(1)
    assert on["auto_tune"]["raw_chances"] == on["chances"] and on["auto_tune"]["v"].startswith("auto-nhl-")
    monkeypatch.setenv("AUTO_TUNE_NHL", "0")
    assert json.dumps(nsp.grade(*args, **kw), sort_keys=True) == off


# ------------------------------------------------------------------------------------------------------------ the runner
def _learning_db(path, n=800):
    rnd = random.Random(5)
    rows = []
    for i in range(n):
        p = rnd.uniform(0.15, 0.85)
        rows.append({"p": p, "over": int(rnd.random() < 0.5 + (p - 0.5) * 0.5), "prop": rnd.choice(("kills", "hs")),
                     "start": (NOW - timedelta(days=rnd.uniform(1, 40))).isoformat(), "scope": "12", "match": f"m{i % 90}"})
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")
    con.execute("INSERT INTO meta VALUES ('p1_units', ?)", (json.dumps({"rows": rows}),))
    con.commit()
    con.close()


def test_web_runner_fits_cs2_once_a_day_and_records_the_go_live(monkeypatch, tmp_path):
    import auto_tune_web
    import esports_cal
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LOL_CENTER_DB", str(tmp_path / "none.db"))
    _learning_db(tmp_path / "data" / ".cache" / "learning.db")
    assert auto_tune_web.run(now=NOW)["ran"] is False                  # AUTO_TUNE off: nothing
    _on(monkeypatch)
    assert auto_tune_web.run(now=NOW.replace(hour=5))["ran"] is False  # before the hour
    out = auto_tune_web.run(now=NOW)
    assert out["sports"]["cs2"]["event"] == "fit" and out["sports"]["lol"]["event"] == "skip"
    assert auto_tune_web.run(now=NOW)["sports"] == {"cs2": {"skip": "done today"}, "lol": {"skip": "done today"}}
    assert at.live("cs2")["name"] == "auto-cs2-2026-12-21"
    esports_cal.configure(tmp_path / "data")
    assert esports_cal.live_doc()["tags"][-1]["tag"] == at.tag(at.live("cs2"))


def test_record_gets_an_entry_on_every_switch_of_the_live_layer(monkeypatch, tmp_path):
    import esports_cal
    d = at.default_dir()
    rows = _rows(("hs|12", "kills|12"))
    at.daily("cs2", rows, d=d, now=NOW)
    _on(monkeypatch)
    t1 = at.tag(at.live("cs2"))
    esports_cal.mark_live(tmp_path, now=NOW)
    bad = [{"key": "hs|12", "side": "under", "p": 0.8, "y": 1, "ev": f"bad{i}",       # 60 matches
            "t": (NOW + timedelta(days=1) - timedelta(minutes=i + 1)).isoformat()} for i in range(60)]
    assert at.daily("cs2", rows + bad, d=d, now=NOW + timedelta(days=1))["event"] == "revert"
    at.reset_cache()
    doc = esports_cal.mark_live(tmp_path, now=NOW + timedelta(days=1))
    assert [e["kind"] for e in doc["tags"]] == ["auto", "none"] and doc["tags"][0]["tag"] == t1
    ex = {"rows": [{"p": 0.7, "prop": "hs", "scope": "12", "logged": (NOW + timedelta(hours=2)).isoformat()},
                   {"p": 0.7, "prop": "hs", "scope": "12", "logged": (NOW + timedelta(days=1, hours=2)).isoformat()}],
          "pushes": []}
    fx = esports_cal.forward_export(ex)
    assert fx["rows"][0]["cal_v"] == t1 and fx["rows"][1] == ex["rows"][1]     # after the revert: as logged
    esports_cal.mark_live(tmp_path, now=NOW + timedelta(days=1, hours=3))   # a restart with nothing live adds nothing
    assert len(esports_cal.live_doc()["tags"]) == 2


def test_admin_page_renders(monkeypatch):
    import auto_tune_web
    _fit("cs2", ("hs|12",))
    doc = {"web": at.status(), "sports": {"error": "sports status unavailable"}}
    html = auto_tune_web.admin_html(doc)
    assert "auto-cs2-2026-12-21" in html and "sports status unavailable" in html and "<table>" in html


def test_server_leaves_auto_tune_off_by_default():
    # review 2: global default OFF - the owner sets AUTO_TUNE=1; nothing turns it on
    import server
    env = {}
    server.apply_default_flags(env)
    assert "AUTO_TUNE" not in env and "AUTO_TUNE" not in server.DEFAULT_ON and not at.enabled()
    env = {"AUTO_TUNE": "1"}
    server.apply_default_flags(env)
    assert env["AUTO_TUNE"] == "1"


def test_review2_unseen_markets_keep_the_layer_below_on_cs2_and_tennis(monkeypatch):
    # review 2 (A): a market with no own rows has no table: the hook falls through to the layer below (here: none = as logged)
    import esports_cal
    from offer_contracts import expansion_cal_tier as ect
    _fit("cs2", ("kills|12",))
    _fit("tennis", ("games_won|set1",))
    _on(monkeypatch)
    hs = _row(0.66, "hs")
    assert esports_cal.cs2_rows([hs])[0] == hs
    assert esports_cal._side_chance(esports_cal._obj(), "hs", "12", "under", 0.66) is None
    f = _f(0.7, "aces", "full_game")
    assert ect.correct(f, lambda p: "B", "standard") is f


def test_review2_cs2_never_raises_a_shown_chance_so_a_lean_stays_a_lean(monkeypatch):
    # review 2 (A): CS2 reads its letter from the shown chance; a raised map would turn a 0.5U Lean into a lettered pick
    import esports_cal
    rows = [{"key": "hs|12", "side": "under", "p": 0.56, "y": 1, "ev": f"m{i}", "t": (NOW - timedelta(hours=1 + i)).isoformat()}
            for i in range(400)]
    at.daily("cs2", rows, d=at.default_dir(), now=NOW)
    _on(monkeypatch)
    assert at.side_chance("cs2", "hs|12", "under", 0.56) > 0.56            # the map itself would raise it
    x = _row(0.56, "hs", "LEAN", 0.5)
    assert esports_cal.cs2_rows([x])[0] == x                               # never served higher: exactly as before
