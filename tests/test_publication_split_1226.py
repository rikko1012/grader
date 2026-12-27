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
        assert ("History only 1" in note) == bool(h)
        assert ("Forecast only 1" in note) == bool(f)
        assert ("History and forecast 1" in note) == bool(b)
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
    note = pw.judge("nba", {"publication":report}, {}, T+11, "good", "", False, 540)[1]
    assert "History only 1" in note and "Forecast only 1" in note and "private" not in note
    blank = cycle(after, T+80, sample(0), sample(offer="third-private"))
    report = pw.summary(blank)
    assert report["retired"] == 1 and report["active"] == 1
    assert report["losses"] == dict(history_only=1, dated_forecast_only=0, both=0, retained_player_sample=0)
    failed = pw.summary(cycle(blank, T+120, {"rec":None}))
    assert failed["unread"] and "losses" not in failed and failed["active"] == 1
    assert pw.judge("nhl", {"publication":failed}, {}, T+120, "good", "", False, 540)[0] == "wrong"


def test_inconsistent_loss_counts_never_change_the_warning_or_disclose_values():
    doc = {"active":1, "since":T, "revised_at_loss":1}
    correct = dict(history_only=0, dated_forecast_only=1, both=0)
    def result(details):
        return pw.judge("nba", {"publication":dict(doc, losses=details)}, {}, T+90, "good", "", False, 540)
    level, note, pending = result(None)
    assert level == "wrong" and pending and "same line" in note
    for bad in [[], "private", {}, dict(correct, history_only=1), dict(correct, both=True),
                dict(correct, history_only=-1, both=1), dict(correct, dated_forecast_only="private")]:
        assert result(bad) == (level, note, pending)
    assert result(correct) == (level, note + ". Forecast only 1", pending)
