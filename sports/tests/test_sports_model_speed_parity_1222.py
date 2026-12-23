import numpy as np
import pytest
from sports.model import forward, study


def test_pmf_from_row_fitted_is_bit_identical():
    import json
    from pathlib import Path

    art = forward.load_artifact("nfl")
    if art is None:
        pytest.skip("nfl artifact not present")
    fixture = Path(__file__).resolve().parent / "fixtures" / "nfl_fb_row_juszczyk.json"
    row = dict(json.loads(fixture.read_text(encoding="utf-8")), position="RB")
    mk = "rec_yds"
    am = art["markets"][mk]
    p_cold, mu_cold = forward.pmf_from_row(am, row, mk, "nfl")
    f = study.from_config(am)
    p_warm, mu_warm = forward.pmf_from_row(am, row, mk, "nfl", fitted=f)
    assert mu_cold == mu_warm
    assert np.array_equal(p_cold, p_warm)
