"""Losing player links can change both internal IDs while the app's offer stays put."""
from copy import deepcopy
import json

import pytest

import member_coverage as audit
import site_watch
from tests.test_member_watch_1226 import NOW, sample, summary


def board(sport="soccer", n=20):
    return [sample(sport, rid=f"private-{idx}") for idx in range(n)]


def unlinked(row):
    row["player"]["id"] = "provider-player"
    row["event"]["id"] = "provider-event"
    row.update(view_only=True, history={}, scout={"units": 0}, slip_ok=False)


def observe(rows, mem, dt=0, **kw):
    sport = rows[0]["sport"]
    doc = summary(*rows, sport=sport, at=NOW+dt, **kw)
    return audit.assess(sport, doc, mem, NOW+dt, 3600)


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("count", [1, 5, 19, 20])
def test_partial_and_full_loss_of_linked_history_survives_a_restart(sport, count):
    rows, mem = board(sport), {}
    # A ladder retaining recent form must not conceal a total loss of regular offers.
    ladder = dict(sample(sport, rid="ladder"), view_only=True, price_ladder_only=True)
    observe(rows + [ladder], mem)
    for r in rows[:count]:
        unlinked(r)
    for dt in (60, 360):
        saved = json.dumps(mem)
        assert "private" not in saved and "provider-player" not in saved
        mem = json.loads(saved)
        level, text, _ = observe(list(reversed(rows)) + [ladder], mem, dt)
        assert level == ("wrong" if count >= 5 else "look")
        assert f"Unchanged app offers that lost history and became view-only {count}" in text
    assert observe(board(sport) + [ladder], mem, 660)[0] == "good"


def test_different_player_gaining_history_does_not_cancel_lost_history():
    old, new, mem = board(), board(), {}
    for row in old[:6] + new[-6:]:
        unlinked(row)
    observe(old, mem)
    level, text, _ = observe(new, mem, 60)
    assert level == "wrong" and "lost history and became view-only 6" in text


def test_one_rotating_offer_keeps_the_rest_in_review_without_paging():
    rows, mem = board(n=100), {}
    observe(rows, mem)
    for row in rows[:90]:
        unlinked(row)
    rows[-1]["offer"]["offer_id"] = "replacement"
    for dt in (60, 360):
        level, note, _ = observe(rows, mem, dt)
        assert level == "look" and "Check view-only history" in note
        assert "Unchanged app offers" not in note
        mem = json.loads(json.dumps(mem))


@pytest.mark.parametrize("kind", ["line", "kickoff", "identity", "ladder", "rookie", "reference", "existing"])
def test_no_new_identity_loss_for_noncomparable_or_already_missing_rows(kind):
    rows, old, mem = board(), board(), {}
    for a, b in zip(old[:10], rows[:10]):
        unlinked(b)
        if kind == "line":
            b["offer"]["line"] += 1
        if kind == "kickoff":
            b["event"]["start_utc"] += 30
        if kind == "identity":
            b["offer"]["offer_id"] += "-other"
        if kind == "ladder":
            for r in (a, b):
                r.update(view_only=True, price_ladder_only=True)
        if kind == "rookie":
            a["history"] = {"l10": {"n": 0}}
        if kind == "reference":
            for r in (a, b):
                r["extra"] = {"reference_only": True}
        if kind == "existing":
            unlinked(a)
    observe(old, mem)
    level, note, _ = observe(rows, mem, 60)
    assert level != "wrong" and "Unchanged app offers" not in note


def test_unknown_does_not_clear_old_sample_or_reset_the_existing_incident_timer():
    st, rows = site_watch.fresh_state(), board()
    def read(dt):
        doc = summary(*rows, at=NOW+dt, sport="soccer")
        seen = site_watch._coverage({"coverage": {"soccer": doc}}, st["mem"], 3600, NOW+dt)
        return site_watch.update(st, {"coverage_soccer": seen["coverage_soccer"]}, NOW+dt)
    assert not read(0)
    for row in rows[:8]:
        unlinked(row)
    assert not read(60)
    st = site_watch._loaded(json.loads(json.dumps(st)), NOW+90)
    mem = st["mem"]["member_boards"]["soccer"]
    assert audit.assess("soccer", {}, mem, NOW+120, 3600)[0] == "unknown"
    assert read(360) == [("wrong", "coverage_soccer")]
    assert not read(660)


def test_view_only_and_ladder_counts_do_not_claim_missing_histories():
    rows = board()
    for row in rows[:6]:
        unlinked(row)
    for r in rows[6:10]:
        r.update(view_only=True, price_ladder_only=True)
    coverage = {"current_offers": 20, "pending_history": 10, "view_only": 10, "ladder_only": 4}
    _, text, _ = observe(rows, {}, coverage=coverage)
    assert "10 view-only, including 4 ladder-only" in text
    assert "Awaiting history" not in text and "14 with history" in text
    # Do not claim that a line withheld before publication was visible.
    coverage.update(current_offers=23, pending_history=13)
    _, text, _ = observe(rows, {}, coverage=coverage)
    assert "10 view-only, including 4 ladder-only" in text and "3 pending off board" in text


def test_provider_checks_are_bounded_and_never_change_row_counts_or_eligibility():
    original = board(n=4096)
    rows = deepcopy(original)
    for row in rows[:20]:
        unlinked(row)
    doc = summary(*rows, sport="soccer", at=NOW)
    assert doc["counts"]["listed"] == 4096 and doc["counts"]["eligible"] == 4076
    mem = {}
    observe(original, mem)
    observe(rows, mem, 60)
    assert 4096 < len(json.dumps(mem["provider_forms"])) < 6000
    assert "private-" not in json.dumps(doc)


def test_price_refresh_is_not_a_change_in_the_athlete_and_a_renamed_line_is_not_a_match():
    rows, mem = board(), {}
    observe(rows, mem)
    for row in rows[:8]:
        row["offer"].update(revision=99, seen_at=NOW+40)
        unlinked(row)
    assert "lost history and became view-only 8" in observe(rows, mem, 60)[1]
    rows, mem = board(), {}
    observe(rows, mem)
    for row in rows[:8]:
        row["player"]["name"] = "Someone else"
        unlinked(row)
    assert "lost history and became view-only" not in observe(rows, mem, 60)[1]


def test_only_a_confirmed_empty_board_retires_the_proof():
    mem = {}
    observe(board(), mem)
    before = deepcopy(mem["provider_forms"])
    for dt, expected in [(60, "unknown"), (360, "off")]:
        data = summary(sport="soccer", at=NOW+dt)
        assert audit.assess("soccer", data, mem, NOW+dt, 3600)[0] == expected
        if expected == "unknown":
            assert mem["provider_forms"] == before
    assert "provider_forms" not in mem


def test_all_view_only_on_first_read_is_not_proof_of_a_loss():
    rows, mem = board(), {}
    for row in rows:
        unlinked(row)
    for dt in (0, 360):
        level, note, _ = observe(rows, mem, dt)
        assert level == "look" and "lost history and became view-only" not in note


def test_other_sports_do_not_write_extra_link_state():
    rows, mem = board("nba"), {}
    observe(rows, mem)
    assert "provider_forms" not in mem
    report = summary(*rows)
    assert all("provider_forms" not in market for market in report["markets"].values())
