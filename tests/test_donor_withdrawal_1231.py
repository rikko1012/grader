"""A standard grade with only a donor clock still depends on its exact listing publication."""
import json

import pytest

import grade_every as grades
import workspace_api as api
import workspace_listings as lists
import workspace_sports as sports
from tests.test_board_withdrawal_1229 import _case, _keys
from tests.test_current_sports_card_1228 import _Srv
from tests.test_early_supersede_1229 import _pull
from tests.test_primary_withdrawal_1229 import _merge


@pytest.fixture(params=["nba", "nfl"])
def published(monkeypatch, request):
    monkeypatch.setattr(grades, "_OUT", {})
    monkeypatch.setattr(api, "_STD_READY", {})
    monkeypatch.setattr(api, "_STD_FAILED", {})
    p = _case(monkeypatch, request.param)
    p.hit = grades._OUT[p.lg, None]
    p.kept = next(k for k in p.snap["index"] if k != p.key)
    assert p.hit["src"] is p.prev["body"] and p.key in _keys(p.hit)
    assert p.hit["funding"]["donor_until"] > p.now and "sport" not in p.hit["funding"]
    assert grades.mark(p.lg) == p.hit["id"]
    return p


@pytest.mark.parametrize("pinned", [False, True])
def test_confirmed_pull_stops_a_kept_standard_from_funding_a_surviving_card(published, pinned):
    p = published
    built = grades.STATS["built"]
    _pull(p)
    if not pinned:
        p.snap["at"] = p.now - sports.BOARD_TTL - 1
    assert not grades._proof_fresh(p.hit) and grades.mark(p.lg) is None
    assert grades.STATS["built"] == built
    pin = sports.current_line(p.lg, *p.kept)
    assert bool(pin) == pinned
    status, body = api._line_answer(_Srv(), p.lg, *p.kept, foreground=True)
    assert status == 200 and p.key[1] not in json.dumps(json.loads(body))
    assert not grades._proof_fresh(p.hit)
    # A pinned card can answer privately without causing a full grade.
    api.std_ready(_Srv(), p.lg, card=p.kept, published=pin)
    current = grades._OUT[p.lg, None]
    assert current["src"] is lists.LIVE[p.lg]["body"] and _keys(current) == _keys(p.hit) - {p.key}
    assert grades.mark(p.lg) == current["id"]
    assert grades.STATS["built"] == built + 1 and not api._STD_FAILED


@pytest.mark.parametrize("change", ["first_absence", "future", "older", "expired", "repriced", "unrelated"])
def test_ordinary_reads_and_unconfirmed_changes_keep_the_same_grade(published, change):
    p = published
    built = grades.STATS["built"]
    v = dict(p.prev, omit={p.key})
    if change == "first_absence":
        v = _merge(p, p.now - 101, p.rows)
        assert not v["omit"]
    elif change == "future":
        v["at"] += 1
    elif change == "older":
        v["at"] -= 1
    elif change == "expired":
        v["stop"] = p.now
    elif change == "repriced":
        v.update(omit=set(), payouts={p.key: (.95, 1.1)})
    else:
        v.update(gen=p.snap["gen"] + 1, omit={("underdog", "unrelated")})
    lists.LIVE[p.lg] = v
    assert grades.mark(p.lg) == p.hit["id"] and grades._proof_fresh(p.hit)
    assert grades.STATS["built"] == built and grades._OUT[p.lg, None] is p.hit


def test_same_pending_id_can_be_confirmed_by_the_next_published_generation(published):
    p = published
    p.snap = dict(p.snap, gen=p.snap["gen"] + 1)
    sports._SNAP[p.lg] = p.snap
    _pull(p)
    assert not grades._proof_fresh(p.hit) and grades.mark(p.lg) is None


def test_identical_copies_do_not_claim_a_publication_and_donor_expiry_is_exact(published, monkeypatch):
    p = published
    copy = memoryview(p.prev["body"]).tobytes()
    assert copy == p.prev["body"] and copy is not p.prev["body"]
    grades._make((p.lg, None), copy)
    unbound = grades._OUT[p.lg, None]
    assert unbound["src"] is copy and unbound.get("listing_basis") is None
    deadline = p.hit["funding"]["donor_until"]
    monkeypatch.setattr(grades.time, "time", lambda: deadline - .001)
    assert grades._proof_fresh(p.hit)
    monkeypatch.setattr(grades.time, "time", lambda: deadline)
    assert not grades._proof_fresh(p.hit)
