"""DOTA-CAL-1: the legs export on rows built from a real worker journal pass (forecasts.db + lines.db), the same path the
server-side export runs."""
from datetime import timedelta

import dota_capture as cap
import dota_cal_export
import dota_forecast_worker as w
import dota_release_export as X
from tests.test_dota_forecast_worker import START, capture, journal, run, state  # noqa: F401
from tests.test_dota_release_export import export, games, players
from tests.test_dota_release_worker_rows import _series


def test_worker_journal_rows_become_one_settled_leg(tmp_path, journal):  # noqa: F811
    capture([state()])
    assert run()['written'] == 1
    con = cap.lines_db()
    _, listed = cap.listed_now(con, 'underdog', 600)
    cap.record_read(con, 'underdog', (START - timedelta(minutes=20)).isoformat(), [{k: v for k, v in x.items()
                    if k not in ('state_id', 'first_seen_at', 'listed_at')} for x in listed], prev_digest=cap.last_digest(con, 'underdog'))
    con.close()
    src = export(tmp_path, {"series": [_series()], "games": games(), "game_players": players(kills=(3, 4), others=True)})
    rows, _ = X.build(None, src, journal)
    doc = dota_cal_export.export(rows)
    legs = doc["cohorts"][w.model_version()]["legs"]
    assert len(legs) == 1 and legs[0]["pooled"] is True
    x = legs[0]
    assert set(dota_cal_export.FIELDS) <= set(x)
    assert x["status"] == "win" and x["side"] == "over" and x["offered_sides"] == ["over"] and x["p_over_decided"] is not None
    assert x["c1_mean"] is not None and x["break_even"] and x["match_key"] == "900"
    assert doc["cohorts"][w.model_version()]["decided_pooled"] == 1
