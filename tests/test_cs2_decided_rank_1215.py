"""The conditional probability on the actual CS2 board is not a raw win mass."""

import pytest

import slip_quality as sq
import workspace_api as api


def record(side="More", scope="1", value=0.547, push=0.066):
    return api.record_of(
        {
            "side": side,
            "p": value,
            "units": 0.5,
            "prop": "kills",
            "scope": scope,
            "model_outcomes": {"push": push},
            "line": 19,
            "player": "Sample",
            "team": "A",
            "opp_name": "B",
            "id": "trial",
            "grade": "B",
            "proj": 20,
        }
    )


@pytest.mark.parametrize("side", ["More", "Less"])
@pytest.mark.parametrize("scope", ["1", "12", "123"])
def test_decided_board_chance_loses_push_once_in_win_product(scope, side):
    r = record(side, scope)
    leg = sq.make_leg(r, None)
    assert leg["p"] == r["scout"]["p_side"] == 0.547
    assert leg["rank_p"] == pytest.approx(0.547 * 0.934)
    assert leg["price_basis"] == "cs2-decided-rank-1"


def export(scope, wins, n, p=0.547):
    return [
        {"scope": scope, "prop": "kills", "p": p, "over": int(i < wins), "match": str(i)} for i in range(n)
    ]


@pytest.mark.parametrize("scope,n,wins", [("1", 11, 5), ("12", 20, 13), ("123", 4, 3)])
def test_calibration_is_conditioned_once_and_never_borrows_another_period(scope, n, wins):
    all_rows = {
        "rows": export("1", 5, 11)
        + export("12", 13, 20)
        + export("123", 3, 4)
        + export("1", 0, 5, 0.584)
        + export("unknown", 12, 12)
    }
    table = sq.calibration_table(sq.units_from_p1(all_rows))
    leg = sq.make_leg(record(scope=scope), table)
    assert leg["band"]["n"] == n
    assert leg["band"]["observed"] == pytest.approx(round(wins / n, 4))
    same = {"rows": [r for r in all_rows["rows"] if r["scope"] == scope]}
    only = sq.make_leg(record(scope=scope), sq.calibration_table(sq.units_from_p1(same)))
    assert leg["rank_p"] == pytest.approx(only["rank_p"])
    # A 0.547 decided probability belongs to the same cell as the same
    # forecast at a half line. Only the absolute success mass differs.
    half = sq.make_leg(record(scope=scope, push=0), table)
    assert leg["rank_p"] == pytest.approx(half["rank_p"] * 0.934)


def test_raw_and_missing_scope_do_not_inherit_a_different_market():
    table = sq.calibration_table(sq.units_from_p1({"rows": export("12", 980, 1000)}))
    one = sq.make_leg(record(scope="1"), table)
    assert one["band"] is None and one["rank_p"] == pytest.approx(0.547 * 0.934)
    raw = record()
    raw["scout"].update(p_over=0.511, p_under=0.423, p_side=0.511, chance_basis="incl_push")
    assert sq.make_leg(raw, None)["rank_p"] == pytest.approx(0.511)


def test_calibrated_display_and_legacy_replay(monkeypatch):
    r = record()
    r["scout"].update(p_raw=0.54)
    table = sq.calibration_table(sq.units_from_p1({"rows": export("1", 5, 7)}))
    leg = sq.make_leg(r, table)
    assert leg["p"] == 0.547 and leg["band"]["n"] == 7
    monkeypatch.setenv("SCOUT_CS2_DECIDED_RANK", "0")
    old = sq.make_leg(r, None)
    assert "price_basis" not in old and old["rank_p"] == pytest.approx(0.54)
