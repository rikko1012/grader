"""pmod-1: each board line's payout modifier and each side's own break-even (display only, flag SCOUT_PAYOUT_MODIFIERS)."""
import payout_modifiers as pm
from gradecore import payouts


def rec(platform, line_type="standard", over=None, under=None, side="over", p=0.6):
    return {"offer": {"platform": platform, "over": over or {"offered": True}, "under": under or {"offered": True}},
            "market": {"line_type": line_type}, "scout": {"side": side, "p_side": p}}


def test_prizepicks_standard_uses_the_published_power_table():
    b = pm.classify(rec("prizepicks"))
    assert b["modifier"] == "standard" and abs(b["break_even"]["over"] - 3 ** -0.5) < 1e-4
    assert b["break_even"]["under"] == b["break_even"]["over"] and not b["assumed"]


def test_goblin_and_demon_have_no_invented_break_even():
    for lt in ("goblin", "demon"):
        b = pm.classify(rec("prizepicks", lt))
        assert b["modifier"] == lt and b["label"] == lt.title()
        assert b["break_even"] == {"over": None, "under": None} and "does not publish" in b["reason"]
        assert pm.side_edge(rec("prizepicks", lt), b) is None


def test_underdog_multiplier_break_even_is_labelled_assumed():
    r = rec("underdog", over={"offered": True, "payout": 0.86}, under={"offered": True, "payout": 1.06})
    b = pm.classify(r)
    assert b["modifier"] == "multiplier" and b["assumed"] is True and "0.86x" in b["label"]
    assert abs(b["break_even"]["over"] - payouts.modifier_break_even(2, 0.86)) < 1e-4
    assert b["break_even"]["over"] > 3.5 ** -0.5 > b["break_even"]["under"]
    std = pm.classify(rec("underdog", over={"offered": True, "payout": 1.0}, under={"offered": True, "payout": 1.0}))
    assert std["modifier"] == "standard" and abs(std["break_even"]["over"] - 3.5 ** -0.5) < 1e-4 and not std["assumed"]


def test_a_side_not_offered_gets_no_break_even():
    b = pm.classify(rec("underdog", over={"offered": True, "payout": 1.0}, under={"offered": False}))
    assert b["break_even"]["under"] is None and b["break_even"]["over"] is not None


def test_fixed_payout_apps_and_books():
    s = pm.classify(rec("sleeper", over={"offered": True, "payout": 1.8}, under={"offered": True, "payout": 1.9}))
    assert s["modifier"] == "fixed" and abs(s["break_even"]["over"] - 1 / 1.8) < 1e-4
    d = pm.classify(rec("dabble", over={"offered": True, "price": 1.85}, under={"offered": True, "price": 1.95}))
    assert abs(d["break_even"]["under"] - 1 / 1.95) < 1e-4
    t = pm.classify(rec("thunderpick", over={"offered": True, "price": 1.85}, under={"offered": True, "price": 1.95}))
    assert t["modifier"] == "price" and abs(t["break_even"]["over"] - 1 / 1.85) < 1e-4


def test_attach_adds_edge_vs_own_break_even_and_flag_zero_removes_it(monkeypatch):
    r = pm.attach(rec("prizepicks", p=0.62))
    assert abs(r["payout"]["edge_vs_own_break_even"] - (0.62 - 3 ** -0.5)) < 1e-3
    monkeypatch.setenv("SCOUT_PAYOUT_MODIFIERS", "0")
    assert "payout" not in pm.attach(rec("prizepicks"))


def test_attach_never_changes_the_grade():
    r = rec("underdog", over={"offered": True, "payout": 0.8}, under={"offered": True, "payout": 1.1}, p=0.58)
    r["scout"].update(grade="B", units=1.0)
    before = dict(r["scout"])
    pm.attach(r)
    assert r["scout"] == before


def test_attached_block_is_compact():
    g = pm.attach(rec("prizepicks", "goblin"))["payout"]
    assert "break_even" not in g and "platform" not in g and g["reason"] and g["modifier"] == "goblin"
    s = pm.attach(rec("prizepicks"))["payout"]
    assert "multiplier" not in s and "assumed" not in s and set(s["break_even"]) == {"over", "under"}


def test_promo_gets_no_standard_break_even():
    b = pm.classify(rec("prizepicks", "promo"))
    assert b["modifier"] == "promo" and b["break_even"] == {"over": None, "under": None} and "promo" in b["reason"]


def test_withheld_chance_gets_no_edge():
    r = rec("prizepicks", p=None)
    r["scout"].update(side=None, chance_withheld=True)
    assert "edge_vs_own_break_even" not in pm.attach(r)["payout"]
    r = rec("prizepicks", p=0.62)
    r["scout"]["chance_withheld"] = True                    # a withheld line never prints an edge, even with p_side left behind
    assert "edge_vs_own_break_even" not in pm.attach(r)["payout"]


def test_attach_drops_a_copied_block_first(monkeypatch):
    r = rec("thunderpick", over={"offered": True, "price": 1.9}, under={"offered": True, "price": 1.9})
    r["payout"] = {"modifier": "goblin", "reason": "copied from the PrizePicks record"}
    monkeypatch.setattr(pm, "classify", lambda rec: (_ for _ in ()).throw(ValueError("unreadable")))
    assert "payout" not in pm.attach(r)
    monkeypatch.setenv("SCOUT_PAYOUT_MODIFIERS", "0")
    r["payout"] = {"modifier": "goblin"}
    assert "payout" not in pm.attach(r)


def test_pp_unknown_line_type_gets_no_standard_break_even():
    b = pm.classify(rec("prizepicks", "unknown"))
    assert b["break_even"] == {"over": None, "under": None} and b["reason"]


def test_basis_is_a_legend_code_and_block_is_small():
    import json
    s = pm.attach(rec("prizepicks"))["payout"]
    assert s["basis"] in pm.LEGEND and len(json.dumps(s, separators=(",", ":"))) < 125


# ---- review M1: a book-tab row's block is rebuilt after bt-1210 (own record) / po-1204 (price age) changed its read
import json as _json

import workspace_books as _wb

_NOW = 2_000_000_000.0


def _srec(platform, line, side="under", p=0.537, rid="r", seen=_NOW - 60, price=(1.82, 1.93)):
    lab = {"prizepicks": "PrizePicks", "fanduel": "FanDuel"}[platform]
    return {"sport": "nba", "key": f"nba.e1.embiid.points.full_game.{line}",
            "event": {"id": "e1", "label": "A at B", "teams": ["A", "B"], "start_utc": _wb._iso(_NOW + 100 * 3600),
                      "lock_utc": _wb._iso(_NOW + 100 * 3600), "status": "scheduled"},
            "player": {"id": "p1", "key": "embiid", "name": "Joel Embiid", "team": "PHI", "opponent": "BOS"},
            "market": {"stat": "points", "stat_label": "Points", "period": "full_game", "period_label": "Game", "line_type": "standard"},
            "offer": {"platform": platform, "platform_label": lab, "offer_id": rid, "line": line, "seen_at": _wb._iso(seen),
                      "over": {"offered": True, "price": price[0], "payout": price[0]},
                      "under": {"offered": True, "price": price[1], "payout": price[1]}},
            "scout": {"side": side, "p_side": p, "p_over": 1 - p if side == "under" else p, "p_under": p if side == "under" else 1 - p,
                      "p_push": 0.0, "projection": 22.1, "grade": "C", "units": 0.5, "stake_reason": None, "hold": None,
                      "model_version": "M", "read_rev": "rr-" + rid},
            "history": {"l10": {"over": 4, "under": 6, "n": 10}}, "market_chance": None, "state": {"kind": "ok", "reason": None}}


def _snap(pp, own=(), book_quotes=()):
    x0 = {"e": "e1", "pkey": "embiid", "st": "points", "scope": "full_game", "l": pp["offer"]["line"], "variant": None,
          "rec": _json.dumps(pp).encode(), "books": (list(book_quotes), [])}
    index, props = {("prizepicks", "pp1"): x0}, {("e1", "embiid", "points", "full_game"): [("prizepicks", "pp1")]}
    for i, r in enumerate(own):
        index[("fanduel", f"fd{i}")] = {"e": "e1", "pkey": "embiid", "st": "points", "scope": "full_game", "l": r["offer"]["line"],
                                        "variant": "main", "rec": _json.dumps(r).encode(), "books": ([], [])}
        props[("e1", "embiid", "points", "full_game")].append(("fanduel", f"fd{i}"))
    return {"index": index, "props": props, "body": b"{}"}


def _built(monkeypatch, recs, s):
    monkeypatch.setattr(_wb, "records", lambda srv, sport: (recs, s))
    monkeypatch.setattr(_wb, "reader", lambda srv, sport, s_: None)
    st, doc = _wb.build(object(), "nba", "fanduel", now=_NOW)
    assert st == 200
    return doc


def test_price_old_book_row_prints_no_edge(monkeypatch):
    monkeypatch.delenv("SCOUT_BOOK_TAB_OWN", raising=False)
    monkeypatch.delenv("SCOUT_PAYOUT_MODIFIERS", raising=False)
    pp = _srec("prizepicks", 23.5, side="over", p=0.612, rid="pp1")
    q = {"platform": "fanduel", "line": 23.5, "over": 1.9, "under": 1.9, "seen_at": _wb._iso(_NOW - 40 * 60), "variant": "main"}
    r = _built(monkeypatch, [pp], _snap(pp, book_quotes=[q]))["records"][0]
    assert r["scout"]["chance_withheld"] is True and r["scout"]["p_side"] is None
    assert r["payout"]["modifier"] == "price" and "edge_vs_own_break_even" not in r["payout"]


def test_own_record_book_row_edge_is_its_own_side_minus_break_even(monkeypatch):
    monkeypatch.delenv("SCOUT_BOOK_TAB_OWN", raising=False)
    monkeypatch.delenv("SCOUT_PAYOUT_MODIFIERS", raising=False)
    pp = _srec("prizepicks", 23.5, side="over", p=0.612, rid="pp1")
    fd = _srec("fanduel", 23.5, side="under", p=0.55, rid="fd-own", price=(1.9, 1.9))
    r = _built(monkeypatch, [pp, fd], _snap(pp, own=[fd]))["records"][0]
    assert r["extra"]["own_record"] is True and r["scout"]["side"] == "under"
    assert abs(r["payout"]["edge_vs_own_break_even"] - (0.55 - round(1 / 1.9, 4))) < 1e-4
