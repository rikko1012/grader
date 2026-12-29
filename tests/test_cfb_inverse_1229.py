"""Anonymized two-app CFB read captured 2026-12-28 at 20:58:09 UTC."""
import json
from statistics import NormalDist

import pytest

import grade_every as g


def test_cfb_rush_attempts_keep_the_original_chance_when_moved(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    prob = 0.5195396868191579
    source = dict(side="over", p_side=prob, p_over=prob, p_under=1 - prob, p_push=0.,
                  grade="Lean", projection=14.9396, read_rev="native", model_version="ns-base-3",
                  ga="ga-1", units=0., units_model=0., no_stake="entry_price")

    def row(book, line, seen, scout):
        first = book == "prizepicks"
        key = "cfb:espn:1" if first else "cfb:underdog:2"
        return dict(sport="cfb", event=dict(id=key + "-game", start_utc="2026-12-31T20:45:00Z", status="scheduled"),
                    player=dict(id=key, name="Player A", team="ABC"), state=dict(kind="ok"),
                    market=dict(stat="rush_att", stat_label="Rush Attempts", period="full_game", line_type="standard"),
                    offer=dict(platform=book, offer_id=book, revision=book, seen_at=seen, line=line,
                               over=dict(offered=True, payout=None if first else .98),
                               under=dict(offered=first, payout=None)), scout=scout)

    native = row("prizepicks", 13.5, "2026-12-28T20:55:48.396558Z", source)
    other = row("underdog", 14.5, "2026-12-28T20:54:57.012699Z", dict(read_rev="no-forecast"))
    raw = json.dumps(dict(records=[native, other]), separators=(",", ":")).encode()
    body, reads, _ = g.build("cfb", raw, now=1798491489, drop=False)
    read = reads[g.prop_key(native)]
    assert reads[g.prop_key(other)] is read
    assert set(read.model) == {13.5}
    # The source and target lines lie in the 12..19.5 spread segment, 5.4..7.4.
    # Solve m - 13.5 = z * spread(m) independently of the grader.
    z = NormalDist().inv_cdf(prob)
    slope = (7.4 - 5.4) / (19.5 - 12)
    centre = 13.5 + z * (5.4 + 1.5 * slope) / (1 - z * slope)
    assert 13.5 < centre < 14.5
    expected = NormalDist().cdf((centre - 14.5) / (5.4 + 2.5 * slope))
    moved, _, origin = read.model_at(14.5)
    assert origin == 13.5 and g._sig(moved) == pytest.approx(expected, abs=1e-7)
    a, b = [r["scout"] for r in json.loads(body)["records"]]
    assert a["p_over"] == prob
    assert b["ap"] == "model" and b["p_over"] == round(expected, 6)
    assert b["projection"] == round(centre, 2)
    assert not b.get("units") and not b.get("grade")
