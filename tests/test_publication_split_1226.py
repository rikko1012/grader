"""Only counters leave the same-publication loss watch."""
import json

import publication_watch as pw
from tests.test_publication_watch_1226 import T, cycle, lost, sample


def test_only_missing_components_and_original_alarm_on_partial_recovery():
    snap = lost()
    for dt, reading, h, f, b in [(5, sample(0, project=False), 0, 0, 1),
                                  (61, sample(project=False), 0, 1, 0),
                                  (90, sample(0), 1, 0, 0)]:
        snap = cycle(snap, T+dt, reading)
        review = pw.summary(snap)
        assert review["active"] == 1 and review["since"] == T
        assert review["losses"] == dict(history_only=h, dated_forecast_only=f, both=b, retained_player_sample=0)
        level, note, pending = pw.judge("nba", {"publication":review}, {}, T+dt, "good", "", False, 540)
        assert level == ("wrong" if dt >= 60 else "look")
        assert pending and "1 unchanged offers" in note
    done = pw.summary(cycle(snap,T+120,sample()))
    assert "losses" not in done and done["closed"] == [(T,T+120,1,0)]


def test_player_only_downgrade_is_a_subset_not_double_counted_or_disclosed():
    start = cycle(None, T, sample(), sample(offer="second-private"))
    log = sample(0)
    log["rec"]["research_sample"] = {"l10":{"n":6}}
    after = cycle(start, T+10, log, sample(offer="second-private", project=False))
    report = pw.summary(after)
    assert report["active"] == 2
    assert report["losses"] == dict(history_only=1, dated_forecast_only=1, both=0, retained_player_sample=1)
    assert "private" not in json.dumps(report)
    blank = cycle(after, T+80, sample(0), sample(offer="third-private"))
    report = pw.summary(blank)
    assert report["retired"] == 1 and report["active"] == 1
    assert report["losses"] == dict(history_only=1, dated_forecast_only=0, both=0, retained_player_sample=0)
    failed = pw.summary(cycle(blank, T+120, {"rec":None}))
    assert failed["unread"] and "losses" not in failed and failed["active"] == 1
    assert pw.judge("nhl", {"publication":failed}, {}, T+120, "good", "", False, 540)[0] == "wrong"
