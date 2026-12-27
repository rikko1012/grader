"""Only exact published coverage can clear an issue during a refresh."""
import sys
from types import SimpleNamespace

import pytest

import member_coverage as audit
from tests.test_member_watch_1226 import NOW, pack, sample


@pytest.fixture
def boards(monkeypatch):
    time = [NOW]
    grades, latest, ready = {}, {}, {}
    grader = SimpleNamespace(enabled=lambda: True, _OUT=grades, empty=lambda r: False)
    owner = SimpleNamespace(_READY=ready, _limits=lambda sport: (80, 15, 45), BOARD_S=110)
    for name, mod in (("grade_every", grader), ("self_audit", SimpleNamespace(_CACHE={})),
                      ("supplemental_quotes", SimpleNamespace(CACHE={})),
                      ("workspace_listings", SimpleNamespace(LIVE={})),
                      ("workspace_newsports", SimpleNamespace(SNAPSHOT_MAX_AGE_S=180)),
                      ("league_ready", owner), ("workspace_ready", owner)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setenv("SCOUT_MEMBER_COVERAGE", "1")
    monkeypatch.setattr(audit, "_CACHED", {})
    monkeypatch.setattr(audit, "_PREPARING", {})
    monkeypatch.setattr(audit, "_LAST", {})
    monkeypatch.setattr(audit, "_snap", lambda sport: latest[sport])
    monkeypatch.setattr(audit.time, "time", lambda: time[0])

    def publish(sport):
        raw = pack(sample(sport), sport=sport)
        snap = dict(body=raw, index={("prizepicks", "r1"): object()}, at=NOW-1,
                    good_until=NOW+41, built_at=NOW-18, primary_parity={"state": "read", "counts": {}})
        latest[sport] = snap
        grades[sport, None] = dict(src=raw, body=raw, at=NOW-1, id=71)
        return snap

    return publish, grader, latest, ready, time


@pytest.mark.parametrize("sport", ["cbb", "cfb", "cod", "nhl", "mlb", "wnba", "valorant"])
def test_exact_new_league_attachment_checked_only_while_active(boards, sport):
    publish, grader, latest, ready, time = boards
    snap = publish(sport)
    latest[sport] = dict(snap, body=pack(sample(sport, rid="other"), sport=sport))
    with audit.preparing(sport, snap, None, snap["body"], grader):
        seen = audit._observe(sport, NOW, grader)
        assert seen["evidence"] == "preparing" and seen["index_checked"] is True
        assert seen["price_pending"] is True and not seen.get("price_checked")
        assert seen["primary_parity"] is snap["primary_parity"]
        assert audit.assess(sport, seen, {"price_loss": NOW-3}, NOW, 500)[0] == "unknown"
        snap["index"] = {("prizepicks", "r2"):object()}
        lost = audit._observe(sport, NOW, grader)
        assert lost["counts"]["not_indexed"] == 1
        assert audit.assess(sport, lost, {}, NOW, 500)[0] == "wrong"
    assert not audit._PREPARING
    assert audit._observe(sport, NOW, grader)["state"] == "waiting"


@pytest.mark.parametrize("changes", [dict(good_until=NOW), dict(good_until=None), dict(index={}),
    dict(built_at=NOW-180), dict(built_at=NOW+1), dict(at=NOW-80), dict(primary_parity={"state":"partial"}),
    dict(primary_parity=None), dict(price_due=NOW)])
def test_inflight_reads_need_valid_document_price_and_index(boards, changes):
    publish, grader, latest, ready, time = boards
    snap = publish("cfb")
    latest["cfb"] = {}
    with audit.preparing("cfb", dict(snap, **changes), None, snap["body"], grader):
        assert audit._observe("cfb", NOW, grader)["state"] == "waiting"


@pytest.mark.parametrize("cause", ["grade_changed", "ready_expired"])
@pytest.mark.parametrize("result", ["ready", "missing", "none", "expired", "mismatch"])
def test_one_pass_and_no_reuse_of_old_grade_or_invalid_card_keys(monkeypatch, boards, cause, result):
    publish, grader, latest, ready, time = boards
    monkeypatch.setattr(audit, "SPORTS", {"nba":"NBA", "cfb":"CFB"})
    old = publish("nba")
    new = publish("cfb")
    built = grader._OUT["nba", None]
    proof = audit.bind("nba", old, None, old["body"], NOW, grader)
    ready["nba"] = dict(coverage=proof, at=NOW-1, snap_at=NOW-1, until=NOW if cause=="ready_expired" else NOW+12)
    if cause == "grade_changed":
        built["id"] += 1
    latest["nba"] = dict(old, body=pack(sample("nba", rid="new")))
    measures = []
    original = audit.measure

    def while_checking(sport, *parts, **kw):
        measures.append(sport)
        if sport == "cfb":
            time[0] += 4
            if result != "none":
                if result == "missing":
                    old["index"] = {}
                granted = audit.bind("nba", old, None, old["body"], NOW+3, grader)
                ready["nba"] = dict(coverage=granted, at=NOW+3, snap_at=NOW-1,
                                    until=NOW+4 if result == "expired" else NOW+15)
                if result == "mismatch":
                    grader._OUT["nba", None] = dict(built)
        return original(sport, *parts, **kw)

    monkeypatch.setattr(audit, "measure", while_checking)
    seen = audit.collect(NOW)["nba"]
    if result in {"ready", "missing"}:
        assert measures == ["cfb", "nba"]
        assert seen["state"] == "read" and seen["evidence"] == "served"
        assert seen["counts"].get("not_indexed", 0) == int(result == "missing")
    else:
        assert measures == ["cfb"]  # The memory guard drops unmatched bodies before decoding.
        assert seen["state"] == "waiting" and not seen["index_checked"]
        assert audit.assess("nba", seen, {"blind": NOW-audit.SHIFT_S}, NOW, 3000)[0] == "wrong"


def test_all_unmatched_checked_once_and_ordering_failure_is_local(monkeypatch, boards):
    publish, grader, latest, ready, time = boards
    monkeypatch.setattr(audit, "SPORTS", {"nba":"NBA", "cfb":"CFB", "cod":"CoD"})
    for sport in audit.SPORTS:
        publish(sport)
        latest[sport] = {}
    assert list(audit._scan_order(NOW, grader)) == ["nba", "cfb", "cod"]
    ready["nba"] = {"coverage": True}
    result = audit.collect(NOW)
    assert result["nba"]["state"] == "unread"
    assert result["cfb"]["state"] == result["cod"]["state"] == "waiting"


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("gap", ["expired", "generation", "future"])
@pytest.mark.parametrize("replaced", [True, False])
def test_stale_live_listing_waits_for_one_same_pass_refresh(monkeypatch, boards, sport, gap, replaced):
    publish, grader, latest, ready, time = boards
    monkeypatch.setattr(audit, "SPORTS", {sport: sport.upper(), "cfb": "CFB"})
    old = publish(sport)
    publish("cfb")
    snap = latest[sport] = dict(old, gen=5, body=pack(sport=sport), index={})
    view = dict(gen=5, at=NOW-3, stop=NOW+10, body=old["body"], cards=old["index"])
    sys.modules["workspace_listings"].LIVE[sport] = view
    proof = audit.bind(sport, snap, view, old["body"], NOW-1, grader)
    assert proof
    ready[sport] = dict(coverage=proof, at=NOW-1, snap_at=NOW-2, until=NOW)
    if gap == "expired":
        view["stop"] = NOW
    elif gap == "generation":
        snap["gen"] = 6
    else:
        view["at"] = NOW+9
    original, measures = audit.measure, []

    def check(league, *args, **kw):
        measures.append(league)
        if league == "cfb":
            time[0] += 4
            if replaced:
                # A new valid listing arrives during a different league's verification.
                sys.modules["workspace_listings"].LIVE[sport] = dict(view, gen=snap["gen"], at=NOW+3, stop=NOW+12)
        return original(league, *args, **kw)

    monkeypatch.setattr(audit, "measure", check)
    seen = audit.collect(NOW)[sport]
    if replaced:
        assert seen["state"] == "read" and seen["evidence"] == "current"
        assert seen["index_checked"] and seen["counts"]["listed"] == 1
        assert measures == ["cfb", sport]
    else:
        assert seen["state"] == "waiting" and seen["cause"] == "ready_expired"
        assert not seen["index_checked"] and measures == ["cfb"]
