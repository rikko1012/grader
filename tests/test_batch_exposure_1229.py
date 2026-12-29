"""Repeat team exposure across slips. These are synthetic offers with no results."""

from copy import deepcopy

import pytest

import slip_quality as sq


def _pool():
    # Three different players on one team and the same market.
    # The other five players each have an unrelated event.
    legs = []
    for i, p in enumerate((.804, .799, .792, .792, .792, .771, .771, .771)):
        game = 0 if i in (0, 2, 5) else i
        key = f"p{i}"
        legs.append({"key": key, "book": "prizepicks", "event": f"game-{game}", "pkey": key,
                     "row_id": f"r{i}", "rank": i + 1, "p": p, "rank_p": p, "p_push": 0.,
                     "player": key, "sport": "dota", "prop": key, "team": f"team-{game}",
                     "stat": "kills", "period": "maps13", "side": "under", "line": 28.5,
                     "grade": "A+", "model_staked": True, "research": False, "line_type": "standard"})
    return legs


def _build(legs, **opts):
    return sq.build(legs, dict({"platform": "prizepicks", "entry_type": "power",
                                "count": 3, "size": 2, "mix": "any", "same_match": False,
                                "no_repeat": True, "lines": "standard"}, **opts))


def _keys(batch):
    return [[l["key"] for l in s["legs"]] for s in batch["slips"]]


@pytest.mark.parametrize("pricing", ["0", "1"])
@pytest.mark.parametrize("players", [False, True])
def test_equivalent_unused_games_win_without_altering_first_slip(monkeypatch, pricing, players):
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", pricing)
    monkeypatch.setenv("SCOUT_BATCH_EXPOSURE", "0")
    pool = _pool()
    # Equal-strength replacements for both repeats must be genuinely free.
    for leg in pool[5:]:
        leg.update(p=.792, rank_p=.792)
    original = deepcopy(pool)
    legacy = _build(pool, no_repeat_players=players)
    assert _keys(legacy) == [["p0", "p1"], ["p2", "p3"], ["p4", "p5"]]
    monkeypatch.delenv("SCOUT_BATCH_EXPOSURE")
    spread = _build(pool, no_repeat_players=players)
    assert _keys(spread) == [["p0", "p1"], ["p3", "p6"], ["p4", "p7"]]
    assert pool == original
    assert spread["slips"][0] == legacy["slips"][0]
    assert all(s["all_hit"] == t["all_hit"] for s,t in zip(spread["slips"],legacy["slips"]))
    assert all(s["payout"] == t["payout"] for s,t in zip(spread["slips"],legacy["slips"]))
    assert spread["shortage"] == legacy["shortage"]
    assert "team" in spread["slips"][1]["why"].lower()


def test_without_an_alternative_keep_the_best_valid_batch_and_all_numbers(monkeypatch):
    pool = _pool()[:6]
    monkeypatch.setenv("SCOUT_BATCH_EXPOSURE", "0")
    legacy = _build(pool)
    monkeypatch.setenv("SCOUT_BATCH_EXPOSURE", "1")
    assert _build(pool) == legacy
    assert _build(pool, count=1)["slips"] == legacy["slips"][:1]


@pytest.mark.parametrize("field,different", [
    ("sport", "nba"), ("team", "visitors"), ("team", ""), ("stat", "assists"),
    ("period", "map1"), ("side", "over"), ("event", "different-game"),
])
def test_only_a_confirmed_identical_team_exposure_counts(field, different):
    pool = _pool()[:5]
    pool[2][field] = different
    if field == "sport":
        pool[2]["team"] = "team-0"
    assert _keys(_build(pool, count=2)) == [["p0", "p1"], ["p2", "p3"]]


@pytest.mark.parametrize("changes", [
    {"p": .76}, {"rank_p": .78}, {"p_push": .01}, {"grade": "B"}, {"research": True},
    {"model_staked": False}, {"last": .1}, {"fill": "near"}, {"book": "underdog"},
    {"pkey": "p1"}, {"prop": "p1"}, {"team": ""}, {"event": "game-1"},
    {"line_type": "goblin"}, {"multiplier": .9}, {"market_decided": True},
    {"selection_score": .78}, {"side": "over", "event": "game-3"},
])
def test_unsafe_or_weaker_alternative_is_not_introduced(changes):
    pool = _pool()[:5]
    pool[4].update(changes)
    assert _keys(_build(pool, count=2)) == [["p0", "p1"], ["p2", "p3"]]


def test_equally_ranked_candidates_still_need_the_whole_slip_price(monkeypatch):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE","1")
    import autobuild_entry
    orig = autobuild_entry.Screen.accepts
    def deny(self, chosen):
        return orig(self, chosen) and all(l["key"] != "p4" for l in chosen)
    monkeypatch.setattr(autobuild_entry.Screen, "accepts", deny)
    assert _keys(_build(_pool()[:5], count=2)) == [["p0", "p1"], ["p2", "p3"]]

def test_never_spend_another_slips_peer_to_force_a_full_spread():
    pool = _pool()
    spread = _build(pool)
    assert _keys(spread) == [["p0", "p1"], ["p2", "p3"], ["p4", "p6"]]
    assert len({l["key"] for slip in spread["slips"] for l in slip["legs"]}) == 6


@pytest.mark.parametrize("delta,swap", [(0., True), (.004, True), (.006, False)])
def test_keep_confidence_close_and_describe_the_tradeoff(delta, swap):
    pool = _pool()[:5]
    pool[4].update(p=.792-delta,rank_p=.792-delta)
    batch = _build(pool,count=2)
    assert ("p4" in _keys(batch)[1]) is swap
    assert ("another game" in batch["slips"][1]["why"]) is swap
    assert "Best all-hit" not in batch["slips"][1]["why"] or not swap


def test_price_and_evidence_contracts_survive_a_tie(monkeypatch):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    pool = _pool()[:5]
    pool[2].update(selection_score=.792,selection_evidence={"matches": 120})
    assert _keys(_build(pool, count=2))[1] == ["p2", "p3"]


def test_manual_stack_preference_and_fallback_unchanged():
    pool = _pool()[:5]
    assert _keys(_build(pool,count=2,same_match=True))[1] == ["p2","p3"]
    pool[2]["fill"] = "near"
    pool[4]["fill"] = "near"
    assert _keys(_build(pool,count=2))[1] == ["p2","p3"]
