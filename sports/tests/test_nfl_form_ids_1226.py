"""Only current verified native special-teams identities can bridge a missing regular single."""
from collections import Counter
from copy import deepcopy
import json

import pytest

from history_point import ladders, paired, paired_games as games
from sports import listed, listed_research as research
from sports.model import pair_forms as forms

NOW = 1_798_272_919
TIP = NOW + 3600


def inputs(side=False):
    raw = "Punts (Combo)"
    a = ["10", TIP, "101", "23", "First Punter", "NYJ", "NE", "P", "punts", "Punts", "full_game",
         3.5, True, True, 0]
    b = ["11", TIP, "101", "24", "Second Punter", "NE", "NYJ", "P", "punts", "Punts", "full_game",
         5, True, None, 0]
    r = ["12", TIP, "101", "300", "First Punter + Second Punter", "NYJ/NE", "NE @ NYJ", "P",
         listed.stat_key("nfl", raw, raw, True, True), raw, "full_game", 7.5, True, True, 1]
    doc = dict(book="prizepicks", v=1, league="nfl", at=NOW - 4, rows=[a, r])
    sample = [["2026-12-13", "NYJ", 4]]
    table = {research.binding("nfl", a): ["81", sample, None]}
    if side:
        doc["ladders"] = ladders.pack([("demon", b)], doc["rows"])
        table[research.binding("nfl", b)] = ["82", sample, None]
    else:
        doc["nfl_punters"] = [b[1:7]]
    key = games.key(r, "nfl")
    people = [["23", "81"], ["24", "82"]]
    plays = [[["601", NOW - 20000, NOW - 10000, "NYJ", "MIA", 5]],
             [["602", NOW - 18000, NOW - 8000, "NE", "NYJ", 4]]]
    payload = games.pack(key, NOW - 3, people, plays) + [people]
    proof = dict(v=1, league="nfl", at=NOW - 3, series=table, pair_games={key: payload})
    return doc, proof


def collect(path, doc, proof, at=NOW):
    listed.write(path, "nfl", "prizepicks", doc)
    (path / "listed-nfl-stats.json").write_text(json.dumps(proof), encoding="utf8")
    return forms.collect(path, "nfl", at, Counter())


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("SPORTS_PAIRED_FORMS", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")


@pytest.mark.parametrize("side", [True, False])
def test_only_the_pair_fields_are_used(tmp_path, side):
    doc, proof = inputs(side)
    prior = deepcopy((doc, proof))
    q, = collect(tmp_path, doc, proof)
    assert (doc, proof) == prior
    assert q["offer_id"] == "12" and q["line"] == 7.5 and q["offered"] == ["over", "under"]
    assert q["signature"] == paired.signature("nfl", doc["rows"][1])
    assert [p["app_id"] for p in q["players"]] == ["23", "24"]
    assert [p["pid"] for p in q["players"]] == ["81", "82"]
    members = {"nfl:player:espn:81": "NYJ", "nfl:player:espn:82": "NE"}
    hits = {(TIP, frozenset(("NYJ", "NE"))): {"nfl:espn:91"}}
    assert not forms.eligible(q, {}, hits)
    assert not forms.eligible(q, members, {})
    ok = forms.eligible(q, members, hits)
    assert ok and not forms.predict(ok, [[], []], NOW)
    doc["rows"][1][11] = 8.5
    moved, = collect(tmp_path, doc, proof)
    assert moved["signature"] != q["signature"] and moved["line"] == 8.5
    assert not collect(tmp_path, doc, proof, NOW + paired.TTL)


@pytest.mark.parametrize("bad", ["prior", "duplicate_ref", "player", "opponent", "event", "team", "same_id",
                                  "market", "one_side", "lock", "role", "seal", "duplicate_single", "stale"])
def test_no_match_when_identity_or_market_uncertain(tmp_path, bad):
    doc, proof = inputs()
    first, pair = doc["rows"]
    ref, = doc["nfl_punters"]
    if bad == "prior":
        proof["series"][research.binding("nfl", first)][2] = dict(previous_clubs_only=True)
    elif bad == "duplicate_ref":
        doc["nfl_punters"].append([TIP, "101", "502", *ref[3:]])
    elif bad in ("player", "opponent", "event", "team", "same_id"):
        i, v = {"player": (3, "Other Name"), "opponent": (5, "CLE"), "event": (1, "999"),
                "team": (4, "WAS"), "same_id": (2, "23")}[bad]
        ref[i] = v
    elif bad == "seal":
        next(iter(proof["pair_games"].values()))[2][1][1] = "93"
    elif bad == "duplicate_single":
        doc["rows"].append(["45", TIP, "101", "214", *first[4:]])
    elif bad == "stale":
        proof["at"] -= 2500
    else:
        i, v = {"market": (9, "Punt Touchbacks (Combo)"), "one_side": (13, None),
                "lock": (1, TIP + 600), "role": (7, "K")}[bad]
        pair[i] = v
    assert not collect(tmp_path, doc, proof)
