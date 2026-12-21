"""auto-tune-1221 review 3 on the sports service: the new-sports loader read sealed receipts only through a stand-in (now a REAL
ns-archive-1 rotation: the rows read before and after archiving are identical), its rows carry the model version and artifact
in the market key, and an NBA / NFL quote whose line class is unknown is never mapped."""
import json
from datetime import timedelta

import pytest

from gradecore import autotune as at


def test_new_sport_rows_are_identical_across_a_real_archive_rotation(tmp_path, monkeypatch):
    from sports import auto_tune_job as job
    from sports.tests import test_new_sports_receipt_archive_1211 as T
    root = tmp_path / "root"
    root.mkdir()
    # T.prepare passes --now, deliberately producing non-admissible rehearsal data. Keep its
    # exact schedule and full archive rotation, but use the prospective writer under a test clock.
    run = T.shadow.run

    def wall_run(root, *, now, **kw):
        class Clock(T.shadow.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromisoformat(now.replace("Z", "+00:00")).astimezone(tz)

        with monkeypatch.context() as clock:
            clock.setattr(T.shadow, "datetime", Clock)
            return run(root, **kw)

    monkeypatch.setattr(T.shadow, "run", wall_run)
    T.prepare(root)
    now = T.START + timedelta(days=4)
    before_counts, after_counts = {}, {}
    before = job.new_sport_rows(root, "wnba", now, before_counts)
    assert before and all("@" in r["key"] and "~" in r["key"] for r in before)    # version + artifact in the key
    assert all(r["known"] > r["t"] for r in before)
    T.drain(root)
    assert T.live_counts(root)[0] < 8                                            # forecasts really moved to sealed segments
    after = job.new_sport_rows(root, "wnba", now, after_counts)
    dump = lambda rs: sorted(json.dumps(r, sort_keys=True) for r in rs)         # noqa: E731
    assert dump(after) == dump(before) and after_counts == before_counts


def test_board_quote_with_no_line_class_is_never_mapped(monkeypatch):
    from sports import board_view
    calls = []
    monkeypatch.setattr(at, "live", lambda league: calls.append(league) or {"tables": {}})
    assert board_view.auto_tune_view("nba", "points", 0.6, 0.4, 0.0, "sm-1", None, None) is None
    assert calls == []                                                           # not even looked up
