"""A paired number stays optional across the inventory and player card boundary."""

import time
import json
import workspace_listings as wl
from history_point import paired


def source(now):
    r = [
        "18133744",
        int(now) + 3600,
        "204348",
        "373672",
        "Coby White + Scottie Barnes",
        "CHA/TOR",
        "TOR @ CHA",
        "G",
        "pp_combo_74de51130861cbed",
        "Points",
        "full_game",
        46.5,
        True,
        True,
        1,
    ]
    app = dict(book="prizepicks", league="nba", rows=[r], v=1, at=now - 3)
    parts = [
        dict(name="Coby White", team="CHA", n=19, mean=21.18, through="2026-01-04"),
        dict(name="Scottie Barnes", team="TOR", n=16, mean=24.57, through="2026-01-03"),
    ]
    item = dict(players=parts, stat="points", total=45.75, seen=now - 4)
    proof = dict(sport="nba", v=paired.VERSION, at=now - 1, pairs={paired.signature("nba", r): item})
    return dict(books=[app], pair_forms=proof)


def test_only_four_verified_fields_and_no_single_player_outcomes(monkeypatch):
    now = time.time()
    d = source(now)
    view = wl.build("nba", None, d, now)
    key = next(iter(view["cards"]))

    def read(v):
        code, body = wl.line(v, *key)
        assert code == 200
        return json.loads(body)

    doc = read(view)
    r = doc["record"]
    assert r["pair_form"]["projection"] == 45.75 and len(r["pair_form"]["components"]) == 2
    assert [p["n"] for p in r["pair_form"]["components"]] == [19, 16]
    assert r["view_only"] and r["inventory_only"] and not r["slip_ok"] and r["research_only"]
    assert all(r["scout"][k] is None for k in ("side", "projection", "p_side", "grade", "units"))
    assert not r.get("point_estimate") and not doc["history"]["series"] and not doc["history"]["tally"]
    assert len([r for r in doc["context"]["rows"] if r["group"] == "Form total"]) == 2
    for bad in (None, {}, [], {"at": now}, {"at": 0}):
        unpaired = wl.build("nba", None, dict(d, pair_forms=bad), now)
        assert unpaired and "pair_form" not in json.loads(unpaired["cards"][key][0])
    with monkeypatch.context() as budget:
        budget.setattr(wl, "MAX_BYTES", len(view["cards"][key][0]) - 1)
        kept = wl.build("nba", None, d, now)
        assert kept and "pair_form" not in read(kept)["record"]
    with monkeypatch.context() as expired:
        expired.setattr(wl.time, "time", lambda: now + 221.1)
        assert "pair_form" not in read(view)["record"]
    item = next(iter(d["pair_forms"]["pairs"].values()))
    item["players"][1]["mean"] = None
    assert "pair_form" not in read(wl.build("nba", None, d, now))["record"]
    monkeypatch.setenv("SPORTS_PAIRED_FORMS", "0")
    assert "pair_form" not in read(wl.build("nba", None, source(now), now))["record"]
