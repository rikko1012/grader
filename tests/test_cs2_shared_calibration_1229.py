"""A shared CS2 chance and its pre-calibration evidence must travel together."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

import grade_every as ge
import offer_sizing
import potd
import slip_quality as sq
from tests.test_potd import rec


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(ge, "_OUT", {})
    for flag in ("GRADE_EVERY", "ONE_CHANCE", "STD_LINE", "GRADE_VALUE", "SELECTION_PRICE",
                 "CS2_DECIDED_RANK", "PRICE_GUARD"):
        monkeypatch.setenv("SCOUT_" + flag, "1")


def pair(side="over"):
    rows = []
    for app, printed, raw in (("prizepicks", .640, .660), ("underdog", .624, .610)):
        r = rec("cs2", book=app, side=side, p=printed, p_raw=raw, p_push=.05, projection=30., model_version="v")
        r["scout"]["p_under" if side == "over" else "p_over"] = None
        r["market"].update(stat="kills", period="maps12")
        r["offer"].update(line=28., offer_id=app, seen_at=datetime.now(timezone.utc).isoformat())
        for key in ("over", "under"):
            r["offer"][key]["payout"] = 1.
        rows.append(r)
    return rows


@pytest.mark.parametrize("side", ["over", "under"])
def test_both_apps_rank_on_the_published_sides_original_cell(side):
    source, other = pair(side)
    other["scout"]["p_push"] = .02
    rows = [other, source]
    saved = deepcopy(rows)
    table = sq.calibration_table(sq.units_from_p1({"rows": [
        dict(scope="12", prop="kills", p=p if side == "over" else 1-p,
             over=int((i < hits) == (side == "over")), match=str(i))
        for p, n, hits in ((.66, 100, 70), (.61, 120, 49)) for i in range(n)
    ]}))
    win, band = potd._rank_details(source, table)
    assert win == pytest.approx((150 * .64 + 70) / 250 * .95)
    assert band["n"] == 100 and band["side"] == side
    for x, raw in zip(ge.for_slips("cs2", rows), rows):
        selected = offer_sizing.for_selection(x, raw)
        assert sq.exclusion(selected, datetime.now(timezone.utc), None, True) is None
        leg = sq.make_leg(selected, table)
        assert leg["rank_p"] == pytest.approx(win) and leg["band"] == band
        assert potd._rank_details(selected, table) == (win, band)
        assert selected["scout"]["p_raw"] == .66
        assert selected["scout"]["p_push"] == .05
        assert selected["offer"] == raw["offer"]
    assert rows == saved


def test_shared_side_does_not_import_a_stake_on_a_reversal():
    source, other = pair("under")[0], pair("over")[1]
    row = ge.for_slips("cs2", [source, other])[1]
    selected = offer_sizing.for_selection(row, other)
    sc = selected["scout"]
    assert (sc["side"], sc["p_under"], sc["p_over"], sc["p_raw"]) == ("under", .64, None, .66)
    assert sc["units"] == 0
    assert sq.exclusion(selected, datetime.now(timezone.utc), None, True) == "no_stake"


@pytest.mark.parametrize("prior", [None, .66])
def test_equal_printed_chance_still_replaces_or_clears_old_raw(prior):
    source, other = pair()
    other["scout"] = dict(source["scout"], p_raw=.61)
    if prior is None:
        source["scout"].pop("p_raw")
    read = ge.Read("cs2", "kills")
    assert read.lead(source)
    for x in (ge.view(other, read), ge.for_slips("cs2", [source, other])[1]):
        assert x["scout"].get("p_raw") == prior
        assert ("p_raw" in x["scout"]) == (prior is not None)
    assert other["scout"]["p_raw"] == .61


@pytest.mark.parametrize("different", ["period", "stat", "line", "sport", "disabled"])
def test_unrelated_or_disabled_rows_keep_own_calibration(different, monkeypatch):
    source, other = pair()
    if different == "period":
        other["market"]["period"] = "map1"
    elif different == "stat":
        other["market"]["stat"] = "hs"
    elif different == "line":
        other["offer"]["line"] = 29.
    elif different == "sport":
        source["sport"] = other["sport"] = "lol"
    else:
        monkeypatch.setenv("SCOUT_ONE_CHANCE", "0")
    assert ge.for_slips(other["sport"], [source, other])[1]["scout"]["p_raw"] == .61
