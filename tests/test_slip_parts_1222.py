"""SLIP_QUALITY_V2 as four parts (2026-12-22): each has its own off switch, the page is told the rules in force, and a build is never empty
while an NBA / NFL C letter, or a side the books put just under the NBA PrizePicks floor, could fill it (the batch then says so and its stage counts still add up)."""
import json
from datetime import datetime, timezone

import pytest

import slip_quality as sq
import workspace_api
from tests.test_audit1128_autobuild import _nba_snap, rec
from tests.test_autobuild_stages import _gen, _opts
from tests.test_slip_quality_v2_1222 import _rec


@pytest.fixture(autouse=True)
def v2(monkeypatch):
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    for name in sq.V2_PARTS.values():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(workspace_api, "_slip_table", lambda srv: None)
    workspace_api._SLIP_POOL.clear()
    workspace_api._SLIP_RESERVE.clear()
    yield
    workspace_api._SLIP_POOL.clear()
    workspace_api._SLIP_RESERVE.clear()


CASES = {"SLIP_DROP_C": (_rec(grade="C", p=0.54), "grade"), "SLIP_SKIP_MARKETS": (_rec(sport="nfl", stat="pass_yds", grade="A"), "zero_signal"),
         "SLIP_BOOK_CHECK": (_rec(stat="threes", books=0.40), "sharp_disagree")}


@pytest.mark.parametrize("switch", CASES)
def test_each_part_turns_off_alone(monkeypatch, switch):
    now = datetime.now(timezone.utc)
    monkeypatch.setenv(switch, "0")
    for name, (r, code) in CASES.items():
        assert sq.exclusion(r, now, research_ok=True) == (None if name == switch else code), name


def test_ranking_turns_off_alone(monkeypatch):
    table = {"k": 150, "sport_bands": {"nba": [{"lo": 0.6, "hi": 0.65, "name": "a", "n": 4000, "observed": 0.62, "printed": 0.625},
                                               {"lo": 0.65, "hi": 1.0001, "name": "b", "n": 4000, "observed": 0.55, "printed": 0.70}]}}
    q = lambda p: sq.make_leg(_rec(p=p), table)["rank_p"]                                       # noqa: E731
    assert q(0.66) >= q(0.64)
    monkeypatch.setenv("SLIP_RANK_C1", "0")
    assert q(0.66) < q(0.64)
    assert sq.exclusion(CASES["SLIP_DROP_C"][0], datetime.now(timezone.utc), research_ok=True) == "grade"


def test_the_page_is_told_only_the_rules_in_force(monkeypatch):
    for name in ("SLIP_DROP_C", "SLIP_SKIP_MARKETS", "SLIP_BOOK_CHECK"):
        monkeypatch.setenv(name, "0")
    assert sq.page_rules() == {"research_grades": ["A", "B", "C"], "skip": [], "book_floor": 0, "book_floors": {}}


def _board(monkeypatch, letters, age=0, **scout):
    now = datetime.now(timezone.utc)
    rows = []
    for i, g in enumerate(letters):
        r = rec("nba", rid=f"r{i}", event=f"g{i}", player=f"p{i}", team=f"T{i}", stat="threes", p=0.62 if g != "C" else 0.54, grade=g, now=now)
        if g == "C":
            r["scout"].update(scout)
        rows.append((r, "f", True))
    snap = _nba_snap(rows, age=age)
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, sport: snap if sport == "nba" else None)
    return snap


def _letters(doc):
    return [l["row_id"] for s in doc["slips"] for l in s["legs"]]


def test_a_build_with_enough_a_and_b_letters_never_uses_a_c(monkeypatch):
    _board(monkeypatch, "ABBCCC")
    doc = _gen(_opts(size=3, count=4))
    assert len(doc["slips"]) == 1 and set(_letters(doc)) == {"r0", "r1", "r2"}                 # short, not topped up with weaker legs
    assert workspace_api.RESERVE_NOTE not in json.dumps(doc)


@pytest.mark.parametrize("mode", [None, "soon"])
def test_an_empty_build_is_filled_with_c_letters_and_says_so(monkeypatch, mode):
    _board(monkeypatch, "ABCC")
    o, m = _opts(size=4, count=2), {"mode": "soon", "window": 6} if mode else None
    doc = json.loads(workspace_api._generate(None, o, log=False, mode=m)[1])
    assert len(doc["slips"]) == 1 and set(_letters(doc)) == {"r0", "r1", "r2", "r3"}
    assert doc["slips"][0]["why"].endswith(workspace_api.RESERVE_NOTE)
    st = {s["key"]: s for s in doc["pool"]["stages"]}
    assert st["eligible"]["dropped"] == {} and st["line_rule"]["kept"] == doc["pool"]["eligible"]["legs"] == doc["pool"]["legs"] == 4
    again = json.loads(workspace_api._generate(None, _opts(size=2, count=1), log=False)[1])     # the shared pool and its counts are untouched
    assert set(_letters(again)) == {"r0", "r1"} and {s["key"]: s for s in again["pool"]["stages"]}["eligible"]["dropped"] == {"grade": 2}


@pytest.mark.parametrize("scout", [{"hold": {"label": "x"}}, {"no_stake": "no_edge"}, {"ga": "ga-1"}, {"letter_held": True}])
def test_a_held_or_0u_c_letter_never_fills_a_build(monkeypatch, scout):
    _board(monkeypatch, "ABCC", **scout)
    doc = _gen(_opts(size=4, count=2))
    assert not doc["slips"] and doc["shortage"]


def test_the_fill_has_its_own_off_switch(monkeypatch):
    monkeypatch.setenv("SLIP_FILL_EMPTY", "0")
    _board(monkeypatch, "ABCC")
    doc = _gen(_opts(size=4, count=2))
    assert not doc["slips"] and doc["shortage"]


def test_the_members_filters_and_the_age_rule_still_apply(monkeypatch):
    _board(monkeypatch, "ABCC")
    assert not _gen(_opts(size=4, stats=("nba:points",)))["slips"]
    assert not _gen(_opts(size=4, exclude=(sq.leg_key("prizepicks", "r3", "under"), sq.leg_key("prizepicks", "r3", "over"))))["slips"]
    workspace_api._SLIP_POOL.clear()
    _board(monkeypatch, "ABCC", age=600)
    assert not _gen(_opts(size=4))["slips"]


def test_sides_just_under_the_book_floor_fill_an_empty_build_but_47_is_firm(monkeypatch):
    """Saved board of Dec 23 01:35Z: the 54.7% floor alone took NBA PrizePicks 4-picks from 8 slips to none."""
    for books, want in ((0.50, 1), (0.46, 0)):
        snap = _board(monkeypatch, "ABBB")
        for (_b, rid), x in snap["index"].items():
            r = x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"])
            if rid in ("r2", "r3"):
                side, other = r["scout"]["side"], "under" if r["scout"]["side"] == "over" else "over"
                r["market_chance"] = {"p_" + side: books, "p_" + other: 1 - books, "sources": 2}
            x["rec"] = json.dumps(r)
        workspace_api._SLIP_POOL.clear()
        doc = _gen(_opts(size=4, count=2))
        assert len(doc["slips"]) == want
        st = {s["key"]: s for s in doc["pool"]["stages"]}
        assert st["eligible"]["dropped"] == ({} if want else {"sharp_disagree": 2}) and st["line_rule"]["kept"] == doc["pool"]["legs"]
        assert set(_letters(_gen(_opts(size=2, count=1)))) == {"r0", "r1"}


def test_off_switch_and_other_sports_keep_no_reserve(monkeypatch):
    monkeypatch.setenv("SLIP_DROP_C", "0")
    _board(monkeypatch, "ABCC")
    doc = _gen(_opts(size=4))
    assert doc["slips"] and workspace_api.RESERVE_NOTE not in json.dumps(doc)                  # C letters are ordinary legs again
    spare = []
    monkeypatch.delenv("SLIP_DROP_C")
    sq.pool([_rec(sport="soccer", stat="shots", grade="C")], research_ok=True, reserve=spare)
    assert spare == []


def test_a_build_filled_with_leans_says_leans(monkeypatch):
    """Dec 24, Underdog NBA live: six picks whose B had become a Lean because they pay 0.62x to 0.80x, under a note that spoke of C letters."""
    snap = _board(monkeypatch, "BBBB")
    for x in snap["index"].values():
        r = x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"])
        r["offer"][r["scout"]["side"]]["payout"] = 0.7
        r["scout"].update(grade="Lean", paid_from="B")
        x["rec"] = json.dumps(r)
    monkeypatch.setattr(workspace_api.grade_every, "for_slips", lambda sport, recs: recs)
    doc = _gen(_opts(size=2, count=1))
    assert len(doc["slips"]) == 1 and doc["slips"][0]["why"].endswith(workspace_api.LEAN_NOTE)
    assert doc["note"] == "Too few NBA picks have a B or better right now, so these slips also use Leans, some of them below break-even."
