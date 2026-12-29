"""A waiting card must not re-grade an obsolete league publication."""
import json

import pytest

import grade_every as grades
import self_audit
import workspace_api as api
import workspace_listings as listings
import workspace_sports as ws
from tests.test_current_sports_card_1228 import publish


@pytest.fixture
def cold(monkeypatch):
    mark = grades.mark
    p = publish(monkeypatch, book="underdog")
    monkeypatch.setattr(grades, "mark", mark)
    monkeypatch.setattr(grades, "enabled", lambda: True)
    monkeypatch.setattr(grades.standard_line, "on", lambda: True)
    monkeypatch.setattr(grades, "_LOCKS", {})
    monkeypatch.setattr(grades, "_OUT", {})
    monkeypatch.setattr(self_audit, "board_body", lambda lg, body, snap: body)
    assert grades.mark(p.lg) is None
    return p


def test_pulled_during_player_read_does_not_grade_a_removed_offer(cold, monkeypatch):
    p = cold
    snapshots, built = [], []
    def pull(*args):
        ws._SNAP[p.lg] = dict(p.snap, gen=4, index={})
        return None, None
    monkeypatch.setattr(ws, "_player_files", pull)
    monkeypatch.setattr(ws, "snapshot", lambda *a: snapshots.append(1) or ws._SNAP[p.lg])
    monkeypatch.setattr(listings, "view", lambda *a: None)
    monkeypatch.setattr(grades, "_make", lambda *args: built.append(1))
    assert api._line_answer(p.srv, p.lg, *p.key) is None
    assert not built and snapshots == [1] and p.lg not in api._STD_FAILED


@pytest.mark.parametrize("published", [True, False])
def test_move_during_grade_queue_rechecks_the_price_and_preserves_the_winner(cold, monkeypatch, published):
    p = cold
    original = grades._make
    made = []
    pays = 1.17, 1.02
    data = json.loads(p.view["body"])
    data["records"] = [listings._with_payout(r, pays) if r["offer"]["offer_id"] == p.key[1] else r
                       for r in data["records"]]
    updated = dict(p.view, body=listings._dump(data), payouts={p.key: pays})
    assert updated["body"] != p.view["body"]
    def make(key, body, *args):
        made.append(body)
        return original(key, body, *args)

    class GradeTurn:
        """Complete the overlapping refresh just before this reader gets the lock."""
        def __enter__(self):
            if listings.LIVE[p.lg] is p.view:
                listings.LIVE[p.lg] = updated
                if published:
                    make((p.lg, None), updated["body"])

        def __exit__(self, *args):
            pass

    monkeypatch.setitem(grades._LOCKS, (p.lg, None), GradeTurn())
    monkeypatch.setattr(grades, "_make", make)
    status, body = api._line_answer(p.srv, p.lg, *p.key)
    assert status == 200
    assert json.loads(body)["record"]["offer"]["over"]["payout"] == 1.17
    assert made == [updated["body"]]
    assert grades._OUT[p.lg, None]["src"] is updated["body"]
    assert p.lg not in api._STD_FAILED


def test_same_publication_expires_during_grade_wait_without_reusing_prices(cold, monkeypatch):
    p = cold
    class GradeTurn:
        def __enter__(self):
            p.view["stop"] = p.now

        def __exit__(self, *args):
            pass

    monkeypatch.setitem(grades._LOCKS, (p.lg, None), GradeTurn())
    monkeypatch.setattr(grades, "_make", lambda *a: pytest.fail("graded expired prices"))
    monkeypatch.setattr(ws, "snapshot", lambda *a: p.snap)
    monkeypatch.setattr(listings, "view", lambda *a: None)
    assert api._line_answer(p.srv, p.lg, *p.key) is None
    assert not grades._OUT and p.lg not in api._STD_FAILED
