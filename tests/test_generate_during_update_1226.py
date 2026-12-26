"""A new grade or an empty replacement published while the solver is running."""
import pytest

import workspace_api as api
from tests.test_build_modes_api import fx, gen, watch  # noqa: F401
from tests.test_workspace_api import env  # noqa: F401


@pytest.mark.parametrize("update", ["grade", "board", "feed"])
def test_withdrawal_during_watch_search_cannot_appear_on_a_receipt(fx, monkeypatch, update):  # noqa: F811
    watch(fx, "u1", ["plr00x", "plr10x", "plr20x"])
    epochs, logged = [1], []
    monkeypatch.setattr(api, "_log_generated", lambda *a, **kw: logged.append(True))
    monkeypatch.setattr(api.gen_sports, "board_on", lambda: True)
    monkeypatch.setattr(api.gen_sports, "laid_over", lambda *a: None)
    monkeypatch.setattr(api.gen_sports, "with_board", lambda sport, recs, *a: recs)
    monkeypatch.setattr(api.grade_every, "mark", lambda sport: epochs[0] if sport == "cs2" else None)
    monkeypatch.setattr(api, "_board_mark", lambda srv, sport, *a: api.grade_every.mark(sport))
    base = api.grade_every.for_slips

    def published(sport, rows):
        if sport == "cs2" and epochs[0] == 2:
            return [dict(r, scout=dict(r["scout"], letter_held=True)) for r in rows]
        return base(sport, rows)

    monkeypatch.setattr(api.grade_every, "for_slips", published)
    original = api.build_modes.build

    def withdraw(*args, **kwargs):
        result = original(*args, **kwargs)
        assert result["slips"]
        if update == "grade":
            epochs[0] = 2
        elif update == "board":
            api._SNAP.update(index={}, body=b'{"records":[]}')
        else:
            api._SNAP["feeds"]["underdog"]["state"] = "stale"
        return result

    monkeypatch.setattr(api.build_modes, "build", withdraw)
    st, response = gen(fx, mode="watch", slips=1)
    assert st == 503 and not response.get("slips")
    if update != "board":
        assert not logged
    monkeypatch.setattr(api.build_modes, "build", original)
    again, next_doc = gen(fx, mode="watch", slips=1)
    assert again == 200 and not next_doc.get("slips")
