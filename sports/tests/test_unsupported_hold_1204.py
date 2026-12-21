"""ue-1204 unsupported-estimate hold + cw-1204 chance-withholding mark (pre-registered 2026-12-04,
C:/Users/tikic/cs2_scout_ops/logs/nfl_contain_1204/PREREG.md sha256 d53d9ec2...). Live cases: the backup QBs of the
2026-12-03T23:38:39Z NFL board (sports/tests/fixtures/ue1204_nfl_rows.json), whose pass_yds Unders printed 86-93% with
projections at 52-57% of the line (rg-1203's 0.5 bound misses them) and sm-1's own outside_validated_population tag."""
import json
from pathlib import Path

import pytest

from sports import board_view as bv
from sports import config
from sports.tests import cf1_golden_pipeline as pipe
from sports.tests import ue1204_replay

FIX = json.loads((Path(__file__).resolve().parent / "fixtures" / "ue1204_nfl_rows.json").read_text(encoding="utf-8"))
OVP = ["statistical_only", "deterministic_quadrature", "outside_validated_population", "gp:unvalidated", "gp_band:A"]
IN = ["statistical_only", "deterministic_quadrature", "gp:unvalidated", "gp_band:A"]
NOW = "2026-12-03T23:38:39Z"
FLAGS = ("SPORTS_UNSUPPORTED_HOLD", "SPORTS_CHANCE_WITHHOLD", "SPORTS_ROLE_GUARD")


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)
    # this file pins cw-1204's ROUND-1 scope: cw-1204b (every held NFL / NBA quote, SPORTS_CW_ALL_HELD, Amendment 2) is OFF
    # here, so its goldens replay unchanged; sports/tests/test_cw_all_held_1204b.py pins cw-1204b's diff against them
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")
    monkeypatch.setenv("SPORTS_NFL_PA1", "0")           # pa-1b (2026-12-16) came after this saved board: test_nflpa_1216.py
    # bd-1204 (books-disagree hold, later the same day) is OFF here too: its own diff against these goldens is pinned in
    # sports/tests/test_books_hold_1204.py
    monkeypatch.setenv("SPORTS_BOOKS_HOLD", "0")
    monkeypatch.delenv("SPORTS_CONTAIN_NFL", raising=False)


def _qx(po, pu, mu, line, lg="nfl", model="sm-1", codes=OVP, platform="prizepicks", books=None, **kw):
    return bv.quote_x(lg, "pass_yds", po, pu, mu, line, None, platform=platform, model=model, reason_codes=codes,
                      books=books, **kw)


# ------------------------------------------------------------------------------------------------ the rule itself
def test_live_backup_qb_rows_are_held_unsupported(monkeypatch):
    pipe.production_containment(monkeypatch)              # the shipped containment: NFL pass_yds is not gated
    for name, po, mu, line in (("Shedeur Sanders PP", 0.139206, 115.88414, 202.5),
                               ("Tommy DeVito FanDuel", 0.145, 94.9, 164.5),
                               ("Spencer Rattler PP", 0.12, 111.0, 199.5)):
        assert bv.role_check(mu, line, (po, 1 - po)) is None, name              # rg-1203 misses them (ratio 0.52-0.57)
        x, code = _qx(po, 1 - po, mu, line)
        assert x.get("b") != "gate", name
        assert code == "unsupported" and x["b"] == "unsupported" and x["v"] == "ue-1204", name
        assert x["t"] == bv.UE_TEXT and x["wh"] == "cw-1204", name
        assert "ln" not in x and "gr" not in x and "e" not in x, name             # no side, letter, edge, stake or leg


def test_fires_only_on_the_tag_at_or_above_role_p():
    assert bv.unsupported_check("nfl", "sm-1", OVP, (0.15, 0.85)) == "unsupported"     # exactly ROLE_P
    assert bv.unsupported_check("nfl", "sm-1", OVP, (0.1501, 0.8499)) is None
    assert bv.unsupported_check("nfl", "sm-1", OVP, (0.86, 0.14)) == "unsupported"     # an Over too
    assert bv.unsupported_check("nfl", "sm-1", OVP, (0.2, 0.8), ) is None
    assert bv.unsupported_check("nfl", "sm-1", OVP, (0.2, 0.8, 0.1, 0.9)) == "unsupported"   # the raw chance counts
    assert bv.unsupported_check("nfl", "sm-1", IN, (0.05, 0.95)) is None                # inside the validated population
    assert bv.unsupported_check("nfl", "sm-1", None, (0.05, 0.95)) is None
    assert bv.unsupported_check("nfl", None, OVP, (0.05, 0.95)) is None


def test_scope_is_nfl_sm1_only():
    assert bv.unsupported_check("nba", "sm-1", OVP, (0.05, 0.95)) is None
    assert bv.unsupported_check("nfl", "mi-1", OVP, (0.05, 0.95)) is None
    assert bv.unsupported_check("nfl", "nba8-1", OVP, (0.05, 0.95)) is None
    x, code = bv.quote_x("nba", "points", 0.1, 0.9, 15.0, 25.5, None, platform="prizepicks", model="sm-1",
                         reason_codes=OVP)
    assert code is None and x.get("b") != "unsupported" and "wh" not in x


def test_no_lean_needed(monkeypatch):
    pipe.production_containment(monkeypatch)
    """A leanless row (the mean on the other side of the line) prints both chances: it is held as well."""
    x, code = _qx(0.1, 0.9, 210.0, 202.5)                      # Under 90% but the mean is above the line: no lean
    assert x.get("b") != "gate"
    assert code == "unsupported" and x["b"] == "unsupported"


def test_rollback_is_byte_identical_to_the_base(monkeypatch):
    monkeypatch.setenv("SPORTS_UNSUPPORTED_HOLD", "0")
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")
    grid = [(0.139206, 0.860794, 115.88, 202.5, "prizepicks"), (0.145, 0.855, 94.9, 164.5, "fanduel"),
            (0.05, 0.95, 60.0, 164.5, "prizepicks"), (0.004, 0.996, 0.67, 2.5, "underdog"),
            (0.3, 0.7, 150.0, 170.5, "betrivers"), (0.12, 0.88, 111.0, 199.5, "polymarket")]
    for po, pu, mu, line, p in grid:
        a = bv.quote_x("nfl", "pass_yds", po, pu, mu, line, None, platform=p, model="sm-1", reason_codes=OVP)
        b = bv.quote_x_base("nfl", "pass_yds", po, pu, mu, line, None, platform=p)
        assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True), (po, mu, line, p)


def test_no_inputs_means_the_base_result():
    """Callers that pass no model / reason codes (picks, pool, gradecheck re-checks) get quote_x_base exactly - apart
    from cw-1204's mark on a quote the base already holds for the role condition."""
    a = bv.quote_x("nfl", "pass_yds", 0.139, 0.861, 115.9, 202.5, None, platform="prizepicks")
    assert a == bv.quote_x_base("nfl", "pass_yds", 0.139, 0.861, 115.9, 202.5, None, platform="prizepicks")


def test_older_codes_keep_their_code(monkeypatch):
    pipe.production_containment(monkeypatch)
    x, code = _qx(0.01, 0.99, 60.6, 164.5)                     # rg-1203 role_low wins
    assert x.get("b") != "gate"
    assert code == "role_low" and x["b"] == "role_low" and x["v"] == "rg-1203" and x["wh"] == "cw-1204"
    x, code = _qx(0.0005, 0.9995, 120.0, 202.5)                # sg-2 certain wins
    assert code == "certain" and x["b"] == "certain" and x["wh"] == "cw-1204"
    x, code = _qx(0.13, 0.87, 115.9, 202.5, platform="betrivers")      # cap-3: a book line with no own price, no market
    assert code is None and x["b"] == "cap" and x["wh"] == "cw-1204"   # cap keeps its code; the chance is withheld
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")
    x, _ = _qx(0.13, 0.87, 115.9, 202.5, platform="betrivers")
    assert x == {"b": "cap", "t": bv.CAP_TEXT, "v": bv.CAP_VERSION}


def test_member_text_states_numbers_and_never_a_role(monkeypatch):
    pipe.production_containment(monkeypatch)
    for t in (bv.UE_TEXT, bv.unsupported_text({"p_over": 0.48, "p_under": 0.52}, "under")):
        assert t.startswith("Held: ") and not any(w in t.lower() for w in ("role", "starter", "backup", "changed",
                                                                          "unsure", "maybe", "might", "probably"))
    assert bv.unsupported_text({"p_over": 0.4762, "p_under": 0.5238}, "under") == "Held: books price Under near 52%"
    assert bv.unsupported_text({"excl": "stale"}, "under") == bv.UE_TEXT
    assert bv.SANITY_TEXT["unsupported"] == bv.UE_TEXT               # pool / picks read held codes through SANITY_TEXT
    x, _ = _qx(0.139, 0.861, 115.9, 202.5, books={"n": 2, "p_over": 0.4762, "p_under": 0.5238})
    assert x.get("b") != "gate"
    assert x["t"] == "Held: books price Under near 52%"


# ---------------------------------------------------------------------------- cw-1204 withholding mark
def test_withhold_mark_needs_a_hold_and_an_unsupported_estimate(monkeypatch):
    held = lambda: {"b": "cap", "t": "t", "v": "cap-3"}
    assert bv.withhold_mark("nfl", held(), "sm-1", OVP, (0.1, 0.9), 150.0, 202.5)["wh"] == "cw-1204"     # OVP at >= 0.85
    assert bv.withhold_mark("nfl", held(), "sm-1", IN, (0.1, 0.9), 90.0, 202.5)["wh"] == "cw-1204"      # role condition
    assert "wh" not in bv.withhold_mark("nfl", held(), "sm-1", IN, (0.1, 0.9), 150.0, 202.5)          # neither
    assert "wh" not in bv.withhold_mark("nfl", held(), "sm-1", OVP, (0.2, 0.8), 150.0, 202.5)         # under 0.85
    assert "wh" not in bv.withhold_mark("nfl", {"v": "cf-2", "ln": "under"}, "sm-1", OVP, (0.1, 0.9), 90, 202.5)
    assert "wh" not in bv.withhold_mark("nba", held(), "sm-1", OVP, (0.1, 0.9), 90.0, 202.5)          # NFL only
    monkeypatch.setenv("SPORTS_ROLE_GUARD", "0")                                                      # its own condition
    assert bv.withhold_mark("nfl", held(), "sm-1", IN, (0.1, 0.9), 90.0, 202.5)["wh"] == "cw-1204"
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")
    assert "wh" not in bv.withhold_mark("nfl", held(), "sm-1", OVP, (0.1, 0.9), 90.0, 202.5)


# ------------------------------------------------------------------------------ exact-line book prices (basis a)
def _bq(p, line, po=1.9, pu=1.9, seen="2026-12-03T23:35:00Z", over=True, under=True, variant="main", rid=None):
    return {"platform": p, "record_id": rid or f"r-{p}-{line}", "line": line, "variant": variant, "availability": "open",
            "last_seen_at": seen, "sides": [{"side": "over", "offered": over, "price_format": "decimal", "price": po},
                                            {"side": "under", "offered": under, "price_format": "decimal", "price": pu}]}


def test_exact_line_books_rules():
    t = {"platform": "prizepicks", "record_id": "pp", "line": 202.5}
    eb = lambda qs, tg=t: bv.exact_line_books(tg, qs, NOW, "nfl")
    assert eb([]) == {"excl": "no_exact_line_price"}                                            # missing is not 0
    assert eb([_bq("fanduel", 201.5)]) == {"excl": "no_exact_line_price"}                       # another line
    assert eb([_bq("fanduel", 202.5, under=False)]) == {"excl": "one_sided"}
    assert eb([_bq("fanduel", 202.5, seen="2026-12-03T23:20:00Z")]) == {"excl": "stale"}
    ok = eb([_bq("fanduel", 202.5, seen="2026-12-03T23:40:00Z")])                               # 300 s clamp: fresh
    assert ok["n"] == 1 and ok["p_over"] == 0.5
    # review 2026-12-04: a time beyond the clamp in the future is unreadable (never fresh)
    assert eb([_bq("fanduel", 202.5, seen="2026-12-03T23:50:00Z")]) == {"excl": "stale"}
    pm = {"platform": "polymarket", "record_id": "pm", "line": 202.5, "variant": "ladder_rung", "availability": "open",
          "last_seen_at": NOW, "sides": [{"side": "over", "offered": True, "price_format": "exchange_yes_no",
                                          "bid": 0.5, "ask": 0.52}, {"side": "under", "offered": False}]}
    assert eb([pm]) == {"excl": "no_exact_line_price"}                  # a ladder rung is not the standard line
    pm["variant"] = "main"
    assert eb([pm]) == {"excl": "exchange_only"}                        # not a paired price
    ud = {"platform": "underdog", "record_id": "ud", "line": 202.5, "variant": "standard", "availability": "open",
          "last_seen_at": NOW, "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": True}]}
    assert eb([ud]) == {"excl": "exchange_only"}                                               # a pick'em board
    k = eb([_bq("betrivers", 202.5, 2.0, 1.8), _bq("unibet_au", 202.5, 2.0, 1.8)])
    assert k["n"] == 1 and list(k["families"]) == ["kambi"]                                     # one Kambi feed, once
    own = {"platform": "betrivers", "record_id": "br", "line": 202.5}
    assert eb([_bq("unibet_au", 202.5)], own) == {"excl": "own_family_only"}                   # no self-confirm
    two = eb([_bq("fanduel", 202.5, 1.8, 2.0), _bq("bovada", 202.5, 2.0, 1.8)])
    assert two["n"] == 2 and abs(two["p_over"] - 0.5) < 1e-9
    # review 2026-12-04 (standard line, push / settlement basis; AMENDMENT.md)
    assert eb([_bq("bovada", 202.5, variant="ladder_rung")]) == {"excl": "no_exact_line_price"}   # Bovada alternate
    assert eb([_bq("fanduel", 202.5, variant="alternate")]) == {"excl": "no_exact_line_price"}
    assert eb([_bq("draftkings", 202.5)]) == {"excl": "settlement_unconfirmed"}               # rule not read
    assert bv.exact_line_books(t, [_bq("bovada", 202.5)], NOW, "nba") == {"excl": "settlement_unconfirmed"}
    assert bv.exact_line_books(t, [_bq("fanduel", 202.5)], NOW) == {"excl": "settlement_unconfirmed"}   # no league
    whole = {"platform": "prizepicks", "record_id": "pp", "line": 202.0}
    assert eb([_bq("fanduel", 202.0)], whole) == {"excl": "whole_line"}                        # push basis differs
    relay = {"platform": "oddsapi:fanduel", "record_id": "rl", "line": 202.5}
    assert eb([_bq("fanduel", 202.5)], relay) == {"excl": "own_family_only"}                   # a relay is its book


# ------------------------------------------------------------------------- the served path on the live rows (golden)
def _replay(monkeypatch, tmp_path, ue, cw):
    pipe.production_containment(monkeypatch)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "nfl")
    monkeypatch.setenv("SPORTS_UNSUPPORTED_HOLD", ue)
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", cw)
    return json.loads(json.dumps(ue1204_replay.run(FIX), sort_keys=True, default=str))


def test_flags_off_replays_main_byte_identically(monkeypatch, tmp_path):
    out = _replay(monkeypatch, tmp_path, "0", "0")
    assert out == FIX["golden_a3c58daf"]


def test_flags_on_changes_exactly_the_pinned_quotes(monkeypatch, tmp_path):
    out, gold = _replay(monkeypatch, tmp_path, "1", "1"), FIX["golden_a3c58daf"]
    fcs = FIX["forecasts"]
    ue, wh_only, same = [], [], 0
    for qo_row, qg_row in zip(out["quotes"], gold["quotes"]):
        for qo, qg in zip(qo_row, qg_row):
            if qo == qg:
                same += 1
                f = fcs.get(qo.get("f") or "")
                if f and (qo.get("x") or {}).get("ln"):        # a side main showed that stays: under ROLE_P
                    assert max(f["p_over"], f["p_under"]) < bv.ROLE_P
                continue
            assert {k: v for k, v in qo.items() if k != "x"} == {k: v for k, v in qg.items() if k != "x"}
            xo, xg = qo["x"], qg["x"]
            f = fcs[qo["f"]]
            top = max(f["p_over"], f["p_under"])
            if xg.get("b"):                                    # already held (rg-1203 role_low): only the mark is added
                assert xo == dict(xg, wh="cw-1204")
                wh_only.append((qo["p"], qo["l"]))
            else:                                              # a cf-2 side / letter -> the ue-1204 hold
                assert xg.get("ln") and top >= bv.ROLE_P
                assert set(xo) == {"b", "t", "v", "wh"} and xo["b"] == "unsupported" and xo["v"] == "ue-1204"
                assert xo["t"] == bv.UE_TEXT or xo["t"].startswith(("Held: books price Over near ", "Held: books price Under near "))
                ue.append((qo["p"], qo["l"], xg["gr"], xo["t"]))
    # every quote at >= 0.85 that main showed with a side is now held; nothing below it moved
    # (reviewed list: C:/Users/tikic/cs2_scout_ops/logs/nfl_contain_1204/fixture_diff.txt)
    assert len(ue) == 22 and len(wh_only) == 10 and same == 44 - 32
    assert sorted((p, l) for p, l, *_ in ue if p == "polymarket") == [("polymarket", 174.5), ("polymarket", 199.5),
                                                                     ("polymarket", 199.5), ("polymarket", 224.5)]
    assert sorted({p for p, *_ in ue}) == ["betrivers", "bovada", "fanduel", "polymarket", "prizepicks", "underdog",
                                         "unibet_au"]
    assert {g for *_, g, _ in ue} == {"A"}     # without cf-1's identity-fallback weights main letters every one of them A
    nums = sorted(t for *_, t in ue if t != bv.UE_TEXT)
    assert nums and all(t.startswith(("Held: books price Over near ", "Held: books price Under near ")) for t in nums)
    # logs: main's role entries unchanged, one ue-1204 entry per new hold with its exact-line book summary
    role = [l for l in out["logs"] if l["reason"] != "unsupported"]
    assert role == gold["logs"]
    new = [l for l in out["logs"] if l["reason"] == "unsupported"]
    assert len(new) == 22 and {l["rule"] for l in new} == {"ue-1204"}
    assert sum(1 for l in new if "n" in l["books"]) == len(nums)            # the numeric text <=> a qualifying price
    assert {l["books"].get("excl") for l in new if "excl" in l["books"]} <= {"no_exact_line_price", "own_family_only",
                                                                           "stale", "one_sided", "exchange_only",
                                                                           "settlement_unconfirmed", "whole_line"}
    assert all(("n" in l["books"]) or ("excl" in l["books"]) for l in new)


def test_slip_pool_and_tracked_picks_read_the_logged_code(monkeypatch):
    """guard_row logs the hold to sanity.json; the pool / picks read it back by (record, forecast) - the code must map to
    its own text, never to the l10_contra fallback."""
    from types import SimpleNamespace
    from sports.slips import pool
    pipe.production_containment(monkeypatch)
    f = SimpleNamespace(forecast_id="fc-1", model_version="sm-1", stat="pass_yds", chosen_side="under",
                        projection_mean=115.9, line=202.5, p_over=0.3, p_under=0.7)
    why = pool.guard_reason(f, "nfl", rid="r-1", held={("r-1", "fc-1"): "unsupported"})
    assert why == "held by the sanity guard: " + bv.UE_TEXT[6:]


# ------------------------------------------------------------- review 2026-12-04: each switch alone, exact diffs vs main
def _diff(out, gold):
    ue, wh_only = [], []
    for qo_row, qg_row in zip(out["quotes"], gold["quotes"]):
        for qo, qg in zip(qo_row, qg_row):
            if qo != qg:
                assert {k: v for k, v in qo.items() if k != "x"} == {k: v for k, v in qg.items() if k != "x"}
                (ue if qo["x"].get("b") == "unsupported" and not qg["x"].get("b") else wh_only).append((qo, qg))
    return ue, wh_only


def test_hold_alone_holds_the_22_and_marks_nothing(monkeypatch, tmp_path):
    out, gold = _replay(monkeypatch, tmp_path, "1", "0"), FIX["golden_a3c58daf"]
    ue, other = _diff(out, gold)
    assert len(ue) == 22 and other == []
    assert all(set(qo["x"]) == {"b", "t", "v"} and qo["x"]["v"] == "ue-1204" for qo, _ in ue)   # no wh without cw
    assert [l for l in out["logs"] if l["reason"] != "unsupported"] == gold["logs"]
    assert sum(1 for l in out["logs"] if l["reason"] == "unsupported") == 22


def test_withholding_alone_marks_the_10_role_holds_and_holds_nothing(monkeypatch, tmp_path):
    out, gold = _replay(monkeypatch, tmp_path, "0", "1"), FIX["golden_a3c58daf"]
    ue, marked = _diff(out, gold)
    assert ue == [] and len(marked) == 10
    assert all(qo["x"] == dict(qg["x"], wh="cw-1204") and qg["x"]["b"] == "role_low" for qo, qg in marked)
    assert out["logs"] == gold["logs"]


# ------------------------------------------------------------------------- av-1 + an unsupported estimate
def test_av1_hold_also_carries_the_withholding_mark(monkeypatch, tmp_path):
    import copy
    from sports import snapshots
    pipe.production_containment(monkeypatch)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "nfl")
    row = copy.deepcopy(FIX["rows"][0])                                  # Shedeur Sanders pass_yds
    fcs = copy.deepcopy(FIX["forecasts"])
    log = snapshots.guard_row("nfl", row, fcs, None, FIX["now"], avail="av_out")
    marked = unmarked = 0
    for q in row["quotes"]:
        if "x" not in q:
            continue
        assert q["x"]["b"] == "av_out"
        f = fcs.get(q.get("forecast_id") or "")
        top = max(f["p_over"], f["p_under"]) if f else 0
        ovp = f and bv.OVP_CODE in (f.get("reason_codes") or ())
        if ovp and top >= bv.ROLE_P:
            assert q["x"]["wh"] == "cw-1204"
            marked += 1
        elif "wh" in q["x"]:
            assert bv._role_code(f["projection_mean"], q["line"], (f["p_over"], f["p_under"]))
        else:
            unmarked += 1
    assert marked >= 6 and unmarked >= 1 and all(l["reason"] == "av_out" for l in log)
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")
    row = copy.deepcopy(FIX["rows"][0])
    snapshots.guard_row("nfl", row, copy.deepcopy(FIX["forecasts"]), None, FIX["now"], avail="av_out")
    assert not any("wh" in (q.get("x") or {}) for q in row["quotes"])


# ------------------------------------------------- line reads and alternates (SYNTHETIC quotes on the live Sanders row)
def _synthetic_row(src_fid, lr_f):
    import copy
    row = copy.deepcopy(FIX["rows"][0])
    pp = next(q for q in row["quotes"] if q["platform"] == "prizepicks")
    f = FIX["forecasts"][src_fid]
    lr = {"platform": "polymarket", "record_id": "SYNTH-lr", "line": 197.5, "variant": "ladder_rung", "availability": "open",
          "last_seen_at": FIX["now"], "promotional": False, "gradable": True,
          # priced near even, as the live Polymarket rungs were (a long-odds price would be cap-3's hold first)
          "sides": [{"side": "over", "offered": True, "price_format": "exchange_yes_no", "bid": 0.47, "ask": 0.49},
                    {"side": "under", "offered": True, "price_format": "exchange_yes_no", "bid": 0.51, "ask": 0.53}],
          "line_read": {"f": lr_f, "po": 0.12, "pu": 0.88, "pp": 0.0, "ln": f["line"]}}
    alt = dict(copy.deepcopy(pp), record_id="SYNTH-alt", variant="alternate")
    row["quotes"].append(lr)
    row["alternates"] = [alt]
    return row


def test_line_read_and_alternate_quotes_are_held_and_marked(monkeypatch, tmp_path):
    from sports import snapshots
    pipe.production_containment(monkeypatch)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "nfl")
    pp = next(q for q in FIX["rows"][0]["quotes"] if q["platform"] == "prizepicks")
    src = pp["forecast_id"]
    assert bv.OVP_CODE in FIX["forecasts"][src]["reason_codes"]
    row, counts = _synthetic_row(src, src), {}
    log = snapshots.guard_row("nfl", row, FIX["forecasts"], None, FIX["now"], counts=counts)
    lr = next(q for q in row["quotes"] if q["record_id"] == "SYNTH-lr")
    alt = row["alternates"][0]
    for q in (lr, alt):
        assert q["x"]["b"] == "unsupported" and q["x"]["v"] == "ue-1204" and q["x"]["wh"] == "cw-1204", q["record_id"]
    assert {l["record_id"] for l in log if l["reason"] == "unsupported"} >= {"SYNTH-lr", "SYNTH-alt"}
    assert next(l for l in log if l["record_id"] == "SYNTH-lr")["via"] == "line_read"
    assert counts.get("view_forecast_missing", 0) == 0
    # the line read's source forecast is missing: no reason codes can be read -> no ue hold, and it is COUNTED (fail-open
    # reported in the manifest, never silent)
    row, counts = _synthetic_row(src, "fc-SYNTH-missing"), {}
    snapshots.guard_row("nfl", row, FIX["forecasts"], None, FIX["now"], counts=counts)
    lr = next(q for q in row["quotes"] if q["record_id"] == "SYNTH-lr")
    assert (lr.get("x") or {}).get("b") != "unsupported" and counts["view_forecast_missing"] == 1


# -------------------------------------------------- slip pool / tracked picks without a readable sanity.json
def _fc_obj(codes, pu=0.88):
    from types import SimpleNamespace
    return SimpleNamespace(forecast_id="fc-1", model_version="sm-1", stat="pass_yds", chosen_side="under",
                           projection_mean=115.9, line=202.5, p_over=round(1 - pu, 6), p_under=pu, p_push=0.0,
                           reason_codes=tuple(codes))


def test_slip_pool_refuses_the_leg_with_no_sanity_file(monkeypatch):
    from sports.slips import pool
    pipe.production_containment(monkeypatch)
    why = pool.guard_reason(_fc_obj(OVP), "nfl", rid="r-1", held={}, chances=(0.12, 0.88))
    assert why == "held by the sanity guard: " + bv.UE_TEXT[6:]
    assert pool.guard_reason(_fc_obj(IN), "nfl", rid="r-1", held={}, chances=(0.12, 0.88)) is None   # in population
    assert pool.guard_reason(_fc_obj(OVP, 0.8), "nfl", rid="r-1", held={}, chances=(0.2, 0.8)) is None   # under 0.85
    monkeypatch.setenv("SPORTS_UNSUPPORTED_HOLD", "0")
    assert pool.guard_reason(_fc_obj(OVP), "nfl", rid="r-1", held={}, chances=(0.12, 0.88)) is None   # rollback


def test_tracked_pick_gets_no_letter_with_no_sanity_file(monkeypatch):
    from sports import picks
    pipe.production_containment(monkeypatch)
    probs = {"p_over": 0.12, "p_under": 0.88, "p_push": 0.0}
    assert picks.research_grade(_fc_obj(OVP), "under", "nfl", probs, None) is None
    assert picks.research_grade(_fc_obj(IN), "under", "nfl", probs, None) is not None     # the control letters
    monkeypatch.setenv("SPORTS_UNSUPPORTED_HOLD", "0")
    assert picks.research_grade(_fc_obj(OVP), "under", "nfl", probs, None) is not None


# --------------------------------------------------------------- card ladders on the Sports side (review 2026-12-04)
def test_withheld_rungs_are_dropped_from_every_ladder_of_the_row():
    row = {"quotes": [{"line": 202.5, "x": {"b": "unsupported", "wh": "cw-1204"}}, {"line": 174.5, "x": {"v": "cf-2"}},
                      {"line": 199.5, "x": {"b": "cap"}}],
           "kalshi": [{"line": 200.5, "x": {"b": "role_low", "wh": "cw-1204"}}],
           "alternates": [{"line": 207.5, "x": {"b": "unsupported", "wh": "cw-1204"}}]}
    wl = bv.withheld_lines(row)
    assert wl == {202.5, 200.5, 207.5}
    lad = [{"line": ln, "p_over": 0.1, "p_under": 0.9} for ln in (174.5, 199.5, 200.5, 202.5, 207.5)]
    kept, n = bv.drop_withheld_rungs(lad, wl)
    assert [r["line"] for r in kept] == [174.5, 199.5] and n == 3
    assert bv.drop_withheld_rungs(lad, set()) == (lad, 0) and bv.drop_withheld_rungs(None, wl) == (None, 0)


def test_build_drops_withheld_rungs_where_it_writes_the_ladder():
    """The snapshot build applies the drop where forecast_detail's ladder is written (source pin: the build's loop is not
    reachable without a full NFL world; the drop itself is tested above)."""
    import inspect
    from sports import snapshots
    src = inspect.getsource(snapshots.build)
    i = src.index("lad, why = ladder(fc, ladder_lines(")
    j = src.index('fdetail[fid] = {"ladder": lad')
    assert "board_view.drop_withheld_rungs(lad, wl, keep)" in src[i:j] and "wl = board_view.withheld_lines(r)" in src[:i]


# --------------------------------------------------------------------- as-shown records the mark (new entries only)
def test_as_shown_entry_records_the_withholding_mark():
    from sports import snapshots
    f = {"forecast_id": "f1", "p_over": 0.139, "p_under": 0.861, "p_push": 0.0}
    q = {"forecast_id": "f1", "record_id": "r1", "platform": "prizepicks", "line": 202.5,
         "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": True}],
         "x": {"b": "unsupported", "t": bv.UE_TEXT, "v": "ue-1204", "wh": "cw-1204"}}
    e = snapshots.as_shown_entries("nfl", [{"stat": "pass_yds", "quotes": [q]}], {"f1": f}, "T")[0]
    assert e["detail"]["wh"] == "cw-1204" and e["versions"]["cw"] == "cw-1204" and e["reason"] == "hold:unsupported"
    assert e["p_over"] == 0.139 and e["p_under"] == 0.861 and e["side"] is None and e["chance"] is None
    q2 = dict(q, x={"b": "cap", "t": "t", "v": "cap-3"})
    e2 = snapshots.as_shown_entries("nfl", [{"stat": "pass_yds", "quotes": [q2]}], {"f1": f}, "T")[0]
    assert "wh" not in (e2["detail"] or {}) and "cw" not in e2["versions"]


# ------------------------------------------------------------------ classic SPORTS_UI pages (node, review 2026-12-04)
def test_classic_pages_print_no_withheld_chance():
    import subprocess
    here = Path(__file__).resolve().parent
    web = here.parents[1] / "web" / "sports"
    r = subprocess.run(["node", str(here / "cw1204_classic_test.js"), str(web)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "ok cw1204 classic" in r.stdout, r.stdout + r.stderr
    app = (web / "app.js").read_text(encoding="utf-8")
    assert app.count("chanceWithheld(q) ? WITHHELD_HTML") == 3             # scout block (forecast + line read), line read
    assert "function chanceWithheld(q) { return window.SportsRows.chanceWithheld(q); }" in app   # the predicate tested above
    assert "wh = chanceWithheld(q);" in app
    pk = (web / "picks.js").read_text(encoding="utf-8")        # Track / slip actions (player card and board cards)
    assert ("if (root.SportsRows && root.SportsRows.chanceWithheld(q)) return actions({}, {over: WITHHELD_WHY, "
            "under: WITHHELD_WHY}, {compact: true});") in pk
    assert "h += wh ? WITHHELD_HTML" in app and 'var chart = wh ? ""' in app and "if (!wh && det && det.ladder" in app


# ------------------------------------------- tracking a withheld line (classic page Track / slip legs; = hub check_leg)
def test_withheld_at_track_mirrors_the_board_mark(monkeypatch):
    pipe.production_containment(monkeypatch)
    ch = (0.12, 0.88, 0.12, 0.88)
    assert bv.withheld_at_track("nfl", "sm-1", OVP, ch, 115.9, 202.5) is True           # ue-1204 holds it by itself
    assert bv.withheld_at_track("nfl", "sm-1", IN, (0.01, 0.99), 60.0, 164.5) is True   # rg-1203 role condition
    assert bv.withheld_at_track("nfl", "sm-1", IN, ch, 115.9, 202.5) is False           # supported estimate
    assert bv.withheld_at_track("nfl", "sm-1", OVP, (0.2, 0.8), 115.9, 202.5) is False  # under 0.85
    assert bv.withheld_at_track("nba", "sm-1", OVP, ch, 115.9, 202.5) is False          # NFL only
    monkeypatch.setenv("SPORTS_UNSUPPORTED_HOLD", "0")                                  # ue off: only a logged hold marks
    assert bv.withheld_at_track("nfl", "sm-1", OVP, ch, 115.9, 202.5) is False
    assert bv.withheld_at_track("nfl", "sm-1", OVP, ch, 115.9, 202.5, held_code="cap") is True
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")
    assert bv.withheld_at_track("nfl", "sm-1", OVP, ch, 115.9, 202.5, held_code="cap") is False


def test_track_refuses_a_withheld_line(monkeypatch):
    """sports/picks.track on a real store: an OVP forecast at 0.88 on an NFL-ruled line is refused with chance_withheld;
    the same line with an in-population forecast is recorded. (The fixture world is NBA-shaped; the NFL-only scope lists are
    pointed at its league for this test.)"""
    import json as _json
    from sports import store, web
    from sports.contracts.schema import Forecast
    from sports.tests import slip_world as w
    pipe.production_containment(monkeypatch)
    monkeypatch.setattr(bv, "UE_LEAGUES", ("nba",))
    monkeypatch.setattr(bv, "CW_LEAGUES", ("nba",))
    monkeypatch.setattr(web, "_CACHE", {})
    from sports import picks
    monkeypatch.setattr(picks, "clock", lambda: w.NOW)
    con = store.connect()
    try:
        store.put(con, w.ev(1))
        out = {}
        for pid, codes in (("ovp1", tuple(OVP)), ("in1", tuple(IN))):
            o = w.offer(pid, "T1", 1)
            rid = store.put(con, o)["record_id"]
            f0 = w.forecast(rid, o, side="under", p=0.88, model="sm-1")
            f = Forecast.build(**{k: v for k, v in f0.__dict__.items() if k != "forecast_id"} | {"reason_codes": codes,
                                                                                                  "projection_mean": 14.0})
            store.put(con, f)
            out[pid] = (rid, f)

        def track(pid):
            rid, f = out[pid]
            item = {"platform": "underdog", "record_id": rid, "side": "under", "forecast_id": f.forecast_id,
                    "shown": {"p_over": f.p_over, "p_under": f.p_under, "p_push": f.p_push}, "surface": "card"}
            code, body, _ = web.dispatch(web.Request(path="/api/sports/picks/track", method="POST", query={},
                                                     body=_json.dumps({"picks": [item]}).encode(), member="m1",
                                                     role="member"))
            assert code == 200
            return _json.loads(body)["results"][0]
        r = track("ovp1")
        assert r.get("code") == "chance_withheld" and not r.get("ok"), r
        assert track("in1").get("ok") is True
        monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")
        assert track("ovp1").get("ok") is True
    finally:
        picks.drain()
        con.close()


@pytest.mark.parametrize("seen,expected", [
    ("2026-12-04T11:45:00Z", 900.0), ("2026-12-04T11:44:59Z", 901.0), ("2026-12-04T12:00:00Z", 0.0),
    ("2026-12-04T12:05:00Z", 0.0), ("2026-12-04T12:05:01Z", None),         # 300 s clamp: up to 5 min ahead reads as 0
    ("2026-12-04T11:45:00", 900.0), ("2026-12-04T13:45:00+02:00", 900.0),   # naive = UTC; offsets honoured
    ("", None), (None, None), ("not a time", None), (0, None),
])
def test_one_price_age_parser_for_books_text_and_po_hold(seen, expected):
    """Collapse (1): ue-1204's books text read a private _age_s (CLAMP_S) and po-1204 reads price_age_s (PRICE_CLAMP_S) -
    same parsing, same 300 s clamp. One parser now; these are the old _age_s results, unchanged. FRESH_S (900, books
    text) and the po-1204 limit (30 min = EV_STALE_S) stay separate."""
    from sports import board_view as bv
    assert not hasattr(bv, "_age_s") and bv.PRICE_CLAMP_S == bv.CLAMP_S == 300
    assert bv.FRESH_S == 900 and bv.PRICE_MAX_AGE_S == 30 * 60
    assert bv.price_age_s(seen, "2026-12-04T12:00:00Z") == expected


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
