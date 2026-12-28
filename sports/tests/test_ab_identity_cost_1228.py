"""Exact immutable offer IDs and proof locality after representative selection."""

import re
from dataclasses import replace

import pytest

from sports import auto_build_results as ab
from sports import results_public as rp
from sports import store
from sports.model import shown
from sports.tests.test_auto_build_results_1215 import FINAL, FORECAST, NOW, _seed


def test_only_revision_is_variable_and_prefix_and_suffix_cannot_overlap(monkeypatch):
    with store.opened() as con:
        fc, offer, _, _ = _seed(con)
        (row,) = rp.rows_for(con, "nfl")
        display = shown.as_shown_many([fc.forecast_id])[fc.forecast_id]
    version = ab._models("nfl")[fc.stat]
    compiled = set()
    fullmatch = re.fullmatch

    def observe(pattern, value):
        compiled.add(pattern)
        return fullmatch(pattern, value)

    monkeypatch.setattr(ab.re, "fullmatch", observe)
    for offer_id in ("p", "literal.?:r9:[.*]+(x)$", "id:with:colon\nand-newline"):
        original = replace(offer, offer_id=offer_id)
        prefix = f"offer:{offer.platform}:{offer_id}:r"
        suffix = ":" + original.content_hash()[:10]
        old = re.escape(prefix) + r"[1-9]\d*" + suffix
        valid = prefix + "10" + suffix
        cases = [prefix + v + suffix for v in ("1", "10", "1٢", "01", "0", "-1", "1x", "", "+1", "1\n", "r1", "1:r1")]
        cases += [prefix[:-1] + suffix, prefix + suffix[1:], valid + "\n", valid + "x",
                  "x" + valid, valid.replace(offer_id, "other", 1), valid[:-1] + "X"]
        for rid in cases:
            linked = replace(fc, offer_snapshot_ids=(rid,), input_snapshot_ids=(rid,))
            linked = replace(linked, forecast_id="fc-" + linked.content_hash()[:24])
            args = (dict(row, forecast_id=linked.forecast_id),
                    dict(display, record_id=rid, forecast_id=linked.forecast_id), linked, original, version)
            if fullmatch(old, rid):
                assert ab._profile(*args)[0] == offer.platform
            else:
                with pytest.raises(ab._Unverified, match="^offer_hash$"):
                    ab._profile(*args)
    assert len(compiled) <= 1


def test_grouping_for_cache_reuse_cannot_rescue_a_later_offer(monkeypatch):
    # Forecast IDs are in stat-major order. Four 128-row reads used to revisit
    # every player, even with no intervening change of game or offer platform.
    sample = ab.Reliability("nba", NOW, rp.BANDS)
    players, windows = {}, []
    for i in range(513):
        player = i % 128 + 1
        fid = f"fc-{i:024x}"
        players[fid] = player
        sample.add(dict(event_id="nba:espn:1", player_id=f"nba:player:espn:{player}",
                        stat=("points", "threes", "rebounds", "assists")[i // 128 % 4],
                        model="sm-1", forecast_at=FORECAST if i < 512 else "2026-12-06T00:31:00Z",
                        forecast_id=fid, settled_at=FINAL, status="settled", lean="over",
                        as_shown={"side": "over", "platform": "prizepicks", "record_id": str(i)}))

    def observe(con, ids, kind, deadline, sample):
        if kind == "forecast":
            windows.append(tuple(ids))
        return ()

    monkeypatch.setattr(ab, "_records", observe)
    monkeypatch.setattr(shown, "as_shown_many", lambda fids: {})
    result = sample.result(None)["auto_build"]
    assert result["audit"]["rejected"] == {"duplicate_prop": 1, "missing_forecast": 512}
    assert len(windows) == 4 and all(len(part) == 128 for part in windows)
    assert {fid for part in windows for fid in part} == set(players) - {f"fc-{512:024x}"}
    assert sum(len({players[fid] for fid in part}) for part in windows) == 128
