import copy

import pytest

import cs2_member_positions as release
import workspace_api
from tests import test_cs2_veto_marginals_1215 as trial
from tests.test_cs2_veto_marginals_1215 import cached


@pytest.fixture
def graded(monkeypatch, cached):
    monkeypatch.setenv("SCOUT_CS2_POSITION_DISPLAY", "1")
    monkeypatch.setattr(workspace_api.lc, "contained", lambda *a: False)
    source = trial.native()
    seed = trial.seed(source)
    seed["version"] = release.BASE
    points = []
    trial.m.collect(points, source, seed, release.BASE)
    assert len(points) == 2
    assert points[1]["candidate_version"] == release.MODEL
    now = trial.op.ts(trial.c.T) + 60
    monkeypatch.setattr(release.time, "time", lambda: now)
    b = source["book"]
    offer = dict(id="pp:6", book=b["book"], market_id=b["market_id"], line=seed["line"],
                 start=b["start"], prop="kills", over_available=True, under_available=True)
    grade = dict(book=b["book"], player_id=7654, proj=seed["baseline"], side="More",
                 graded_model=release.BASE, graded_at=seed["known"], graded_line=seed["line"],
                 grade="B", p=.62, units=.5, match_start=b["start"], state="GRADE")
    return grade, offer, points


def test_saved_points_and_member_record_untouched(graded):
    g, o, pts = graded
    x = {**o, **g}
    rec = workspace_api.record_of(x)
    old = copy.deepcopy((g, pts, rec))
    release.capture(g, o, pts)
    assert release.comparison({o["id"]: g}, x, rec) == dict(total=pts[1]["candidate"], model=release.MODEL)
    assert (x, pts, rec) == ({**o, **old[0]}, old[1], old[2])
    assert workspace_api.record_of(x) == rec


@pytest.mark.parametrize("change", [
    dict(period="map1"), dict(stat="hs"), dict(version="changed"),
    dict(candidate_version="changed"), dict(sides_offered=["over"]),
    dict(variant="demon"), dict(candidate=float("nan")), dict(player="7655"), dict(offer="other"),
])
def test_wrong_candidate_never_released(graded, change):
    g, o, pts = graded
    pts[1].update(change)
    release.capture(g, o, pts)
    assert "_map_total" not in g


@pytest.mark.parametrize("change", [
    dict(line=30.5), dict(player_id=7655), dict(under_available=False), dict(graded_at="new"),
    dict(alt=True), dict(maps_known=["mirage"]), dict(odds_type="promo"), dict(unavailable=True),
])
def test_changed_offers(graded, change):
    g, o, pts = graded
    release.capture(g, o, pts)
    x = {**o, **g, **change}
    assert release.comparison({o["id"]: g}, x, workspace_api.record_of(x)) is None


def test_expiry_and_immediate_rollback(graded, monkeypatch):
    g, o, pts = graded
    release.capture(g, o, pts)
    x = {**o, **g}
    rec = workspace_api.record_of(x)
    monkeypatch.setenv("SCOUT_CS2_POSITION_DISPLAY", "0")
    assert release.comparison({o["id"]: g}, x, rec) is None
    monkeypatch.setenv("SCOUT_CS2_POSITION_DISPLAY", "1")
    monkeypatch.setattr(release.time, "time", lambda: trial.op.ts(trial.c.T) + 1800)
    assert release.comparison({o["id"]: g}, x, rec) is None


def test_letter_containment_preserves_research_only(graded, monkeypatch):
    g, o, pts = graded
    monkeypatch.setattr(workspace_api.lc, "contained", lambda sport, prop: prop == "kills")
    x = {**o, **g}
    rec = workspace_api.record_of(x)
    sc = rec["scout"]
    assert sc["letter_held"] and sc["grade"] is None and sc["units"] == 0
    original = copy.deepcopy(rec)
    release.capture(g, o, pts)
    board = {o["id"]: g}
    assert release.comparison(board, x, rec)["total"] == pts[1]["candidate"]
    assert rec == original
    for bad in (dict(hold={"reason": "held"}), dict(chance_withheld=True),
                dict(grade="A"), dict(units=.5), dict(side=None)):
        assert release.comparison(board, x, dict(rec, scout={**sc, **bad})) is None


def test_map_comparison_matches_scoped_release_only(graded, monkeypatch):
    from pathlib import Path
    import picklog

    # Match the LF bytes deployed by the Linux worker even on CRLF checkouts.
    read = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda path: read(path).replace(b"\r\n", b"\n"))
    assert picklog._model_version({"CS2_N0_KEEP_2400942_1215": "1"}) == release.BASE
    g, o, pts = graded
    release.capture(g, o, pts)
    assert g["_map_total"]["base"] == release.BASE
    x = {**o, **g}
    rec = workspace_api.record_of(x)
    old = dict(g, _map_total=dict(g["_map_total"], base="d8e6aa621b"))
    assert release.comparison({o["id"]: old}, x, rec) is None
    prior = dict(g, graded_model="d8e6aa621b")
    prior.pop("_map_total")
    release.capture(prior, o, [dict(p, version="d8e6aa621b") for p in pts])
    assert "_map_total" not in prior
