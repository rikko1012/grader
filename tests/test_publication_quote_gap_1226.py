"""Quote changes can coincide with a hold. No evidence is restored by the monitor."""
import json

import publication_watch as pw
from tests.test_publication_watch_1226 import T, cycle, sample


def quoted(rev, **kwargs):
    row = sample(**kwargs)
    row["rec"]["offer"].update(revision_kind="exact", revision=rev)
    return row


def test_quote_change_still_alarms_and_retains_history_gap_after_forecast_returns():
    a = cycle(None, T, quoted("secret-old"), quoted("unchanged", offer="another"))
    b = cycle(a, T+1, quoted("secret-new", n=0, project=False), quoted("unchanged", offer="another", project=False))
    doc = pw.summary(b)
    assert doc["active"] == 2 and doc["revised_at_loss"] == 1
    assert doc["losses"]["both"] == 1 and doc["losses"]["dated_forecast_only"] == 1
    assert "secret-" not in json.dumps(b["publication_watch"]) and "private-id" not in json.dumps(doc)
    c = cycle(b, T+64, quoted("secret-new", n=0), quoted("another-revision", offer="another", project=False))
    doc = pw.summary(c)
    assert doc["active"] == 2 and doc["revised_at_loss"] == 1
    assert doc["since"] == T+1 and doc["losses"]["history_only"] == 1
    level, note, pending = pw.judge("nhl", {"publication":doc}, {}, T+65, "good", "", False, 540)
    assert level == "wrong" and pending and "same line" in note and "unchanged offers" not in note
    d = cycle(c, T+70, quoted("secret-new"), quoted("another-revision", offer="another", project=False))
    doc = pw.summary(d)
    assert doc["active"] == 1 and "revised_at_loss" not in doc
    e = cycle(d, T+90, quoted("secret-new"), quoted("another-revision", offer="another"))
    assert pw.summary(e)["closed"] == [(T+1,T+90,2,0)]


def test_revision_only_does_not_trigger_or_prolong_a_gap():
    a = cycle(None,T,quoted("aa"))
    b = cycle(a,T+1,quoted("bb"))
    assert pw.summary(b) == {}
    c = cycle(b,T+2,quoted("cc",project=False))
    assert pw.summary(c)["revised_at_loss"] == 1
    d = cycle(c,T+3,quoted("dd"))
    assert pw.summary(d)["closed"] == [(T+2,T+3,1,0)]
    assert "revised_at_loss" not in pw.summary(d)
    assert "revised" not in d["publication_watch"]


def test_unknown_revisions_and_pure_reprice_of_blank_row_do_not_invent_causes():
    for start, stop in ((sample(),quoted("next", project=False)),(quoted("old"),quoted(None,project=False)),
                        (quoted(["invalid"]),quoted("next",project=False))):
        d = pw.summary(cycle(cycle(None,T,start),T+1,stop))
        assert d["active"] == 1 and "revised_at_loss" not in d
    a = cycle(None,T,quoted("a", n=0,project=False))
    assert pw.summary(cycle(a,T+1,quoted("b",n=0,project=False))) == {}


def test_changed_evidence_recovers_before_independent_gap():
    a = cycle(None,T,quoted("one"))
    b = cycle(a,T+1,quoted("two",project=False))
    # An independent history loss appears before the forecast comes back.
    c = cycle(b,T+2,quoted("two",n=0,project=False))
    assert pw.summary(c)["revised_at_loss"] == 1
    d = pw.summary(cycle(c,T+3,quoted("two",n=0)))
    assert d["active"] == 1 and "revised_at_loss" not in d
