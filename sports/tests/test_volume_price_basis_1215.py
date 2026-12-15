"""Keep optional workload price comparisons on the observed source-selection basis."""

from copy import deepcopy

import pytest

from gradecore import market_rivals as mr
from gradecore import volume_prices as vp
from sports.tests import test_volume_prices_1214 as original

db = original.db


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_basis_is_signed_and_different_from_legacy_training(sport, db):
    target = original.offer(sport=sport)
    current = original.record(target)
    trial = original.bind(db, target)
    trial.attach(current, target, None)
    result = original.result(current)

    def outcome(row):
        return vp.previous(row, result, original.LATE, original.DAY)

    assert current["volume_prices"]["price_basis"] == mr.PRICE_BASIS
    direct = outcome(current)
    assert direct.offer.cohort in trial.fits

    legacy = deepcopy(current)
    data = legacy["volume_prices"]
    del data["price_basis"]
    assert outcome(legacy) is None
    del data["signature"]
    data["signature"] = mr._sha(data)
    old = outcome(legacy)
    assert old.offer.cohort.population == "first_regular"
    assert old.offer.cohort not in trial.fits
    assert old.offer.market_p == direct.offer.market_p

    data["price_basis"] = "unrecognized"
    del data["signature"]
    data["signature"] = mr._sha(data)
    assert outcome(legacy) is None
