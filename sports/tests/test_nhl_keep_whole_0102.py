"""A hockey pass which ran out of time does not replace a whole file which still holds."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from sports.new_sports import member, nhl_member_status

NOW = datetime(2027, 1, 2, 0, 34, 22, tzinfo=timezone.utc)


def doc(at, logs, short=None, *, state="ok", sport="nhl"):
    counts = {"rows": 0, "nhl_pp_logs": logs}
    if short is not None:
        counts["nhl_pp_time_deferred"] = short
    return {"schema": member.SCHEMA, "sport": sport, "rows": [], "counts": counts, "built_at": at.isoformat(),
            "feeds": {"prizepicks": {"state": state}}}


def go(root, monkeypatch, new, last, *, switch="1", sport="nhl"):
    (root / sport).mkdir()
    path = root / sport / member.SNAPSHOT_NAME
    if last is not None:
        member.write(path, last)
    monkeypatch.setattr(member, "build", lambda *a, **k: json.loads(json.dumps(new)))
    env = {member.SNAPSHOT_ENV: "1", member.RUSHED_SWITCH: switch, "SCOUT_QUOTE_HISTORY": "0", "SPORTS_CBB_GAME_LOGS_1228": "0"}
    got = member.run(root, now=NOW, sports=[sport], env=env)
    assert got["status"] == "ok", got
    return got, json.loads(path.read_text(encoding="utf-8"))["built_at"]


OLD = NOW - timedelta(seconds=68)


def test_the_whole_file_stays_and_the_report_says_so(tmp_path, monkeypatch):
    got, kept = go(tmp_path, monkeypatch, doc(NOW, 412, 950), doc(OLD, 1299, 60))
    assert kept == OLD.isoformat()
    assert got["sports"]["nhl"]["counts"]["nhl_kept_last"] == 1
    row, = nhl_member_status.recent(tmp_path)
    assert row["counts"]["nhl_kept_last"] == 1 and row["counts"]["nhl_pp_time_deferred"] == 950


@pytest.mark.parametrize("new, last, switch", [
    (doc(NOW, 412, 950), doc(OLD, 1299, 60), "0"),
    (doc(NOW, 1290, 70), doc(OLD, 1338), "1"),                                     # a few missing: written
    (doc(NOW, 1338), doc(OLD, 1299, 60), "1"),
    (doc(NOW, 412, 950), doc(NOW - timedelta(seconds=91), 1299, 60), "1"),         # never two in a row
    (doc(NOW, 412, 950), doc(OLD, 400, 900), "1"),                                 # the last one was no better
    (doc(NOW, 412, 950), doc(OLD, 300), "1"),
    (doc(NOW, 412, 950), doc(OLD, 1299, 60, state="stale"), "1"),                  # an app came back or went away
    (doc(NOW, 412, 950), None, "1"),
    (doc(NOW, 412, 950), {"schema": "other"}, "1"),
])
def test_everything_else_is_written_as_before(tmp_path, monkeypatch, new, last, switch):
    got, kept = go(tmp_path, monkeypatch, new, last, switch=switch)
    assert kept == NOW.isoformat() and "nhl_kept_last" not in got["sports"]["nhl"]["counts"]


def test_another_sport_is_never_kept(tmp_path, monkeypatch):
    _, kept = go(tmp_path, monkeypatch, doc(NOW, 412, 950, sport="wnba"), doc(OLD, 1299, 60, sport="wnba"), sport="wnba")
    assert kept == NOW.isoformat()
