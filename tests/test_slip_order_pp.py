"""po-1 (switch SLIP_PP_RECORD, 2026-12-22): on PrizePicks the NBA / NFL C letters are Auto-build legs and slip_order_pp's settled record orders the
picks. Underdog, the chance, the letter and the all-hit chance never change, and without the switch or the record file everything is as before.
It is OFF unless set (it did no better on settled slips), so these tests turn it on."""
import json
import math
from datetime import datetime, timezone

import pytest

import autobuild_log
import slip_order_pp as po
import slip_quality as sq
import workspace_api
from tests.test_audit1128_autobuild import _nba_snap, rec
from tests.test_autobuild_stages import _gen, _opts

DOC = {"version": "po-1", "prior": 30, "centre": 0.54, "own": 0.6,
       "records": {"nba": {"threes|full_game": {"over": [30, 100], "under": [70, 100]}, "rebounds|full_game": {"under": [50, 100]}}}}


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    for name in (*sq.V2_PARTS.values(), "SLIP_FILL_EMPTY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SLIP_PP_RECORD", "1")
    monkeypatch.setattr(workspace_api, "_slip_table", lambda srv: None)
    monkeypatch.setattr(po, "load", lambda t=po.shares(DOC): t)
    workspace_api._SLIP_POOL.clear()
    workspace_api._SLIP_RESERVE.clear()
    yield
    workspace_api._SLIP_POOL.clear()
    workspace_api._SLIP_RESERVE.clear()


def _row(i, grade="B", stat="threes", side="under", p=0.6, book="prizepicks", **kw):
    return rec("nba", book=book, rid=f"{book[0]}{i}", event=f"g{i}", player=f"p{i}", team=f"T{i}", stat=stat, side=side, p=p, grade=grade,
               now=datetime.now(timezone.utc), **kw)


def _board(monkeypatch, rows):
    snap = _nba_snap([(r, "f", True) for r in rows])
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, sport: snap if sport == "nba" else None)
    workspace_api._SLIP_POOL.clear()


def _used(doc):
    return [{l["row_id"] for l in s["legs"]} for s in doc["slips"]]


def test_shares_are_shrunk_side_to_stat_to_sport():
    t = po.shares(DOC)
    sport = (150 + 30 * 0.54) / 330
    threes = (100 + 30 * sport) / 230
    assert t["sports"]["nba"] == pytest.approx(sport)
    assert t["cells"]["nba", "threes", "full_game", "over"] == pytest.approx((30 + 30 * threes) / 130)
    rebounds = (50 + 30 * sport) / 130
    assert t["cells"]["nba", "rebounds", "full_game", "over"] == pytest.approx(rebounds)           # no Over has settled: the stat's own share


def test_score_is_the_record_plus_a_part_of_the_chance():
    share = po.shares(DOC)["cells"]["nba", "threes", "full_game", "under"]
    lo = lambda q: math.log(q / (1 - q))                                                          # noqa: E731
    assert lo(po.score("nba", "threes", "full_game", "under", 0.6)) == pytest.approx(lo(share) + 0.6 * (lo(0.6) - 0.25))
    assert po.score("nba", "points", "full_game", "under", 0.6) is not None                       # an unknown stat reads its sport's share
    assert po.score("tennis", "games_won", "full_game", "under", 0.6) is None and po.score("lol", "kills", "maps12", "over", 0.6) is None


@pytest.mark.parametrize("bad", [{}, dict(DOC, version="x"), dict(DOC, records={}), dict(DOC, prior=0),
                                 dict(DOC, records={"nba": {"threes|full_game": {"over": [5, 4]}}}), dict(DOC, records={"nba": {"threes|full_game": {"over": [0.5, 4]}}})])
def test_a_damaged_file_is_refused_and_the_old_rules_stay(monkeypatch, tmp_path, bad):
    monkeypatch.undo()
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    monkeypatch.setenv("SLIP_PP_RECORD", "1")
    f = tmp_path / "r.json"
    monkeypatch.setattr(po, "FILE", f)
    now = datetime.now(timezone.utc)
    try:
        for text in (None, "{", json.dumps(bad)):
            if text is not None:
                f.write_text(text, encoding="utf-8")
            po.load.cache_clear()
            assert po.load() is None and not sq.pp_record_on()
            assert sq.exclusion(_row(1, "C"), now, research_ok=True) == "grade"                    # never C letters without the order
            assert "selection_score" not in sq.make_leg(_row(1), None)
    finally:
        po.load.cache_clear()


def test_the_committed_file_loads_and_covers_the_markets_with_letters(monkeypatch):
    monkeypatch.undo()
    po.load.cache_clear()
    t = po.load()
    assert set(t["sports"]) == {"cs2", "nba", "nfl", "soccer"} and all(0.4 < s < 0.7 for s in t["sports"].values())
    for cell in (("nba", "threes", "full_game", "under"), ("nba", "rebounds", "full_game", "over"), ("nba", "assists", "full_game", "under"),
                 ("nfl", "rec", "full_game", "under"), ("cs2", "hs", "maps12", "under"), ("soccer", "shots", "full_game", "under")):
        assert cell in t["cells"]


def test_it_is_off_unless_set_and_the_website_does_not_set_it(monkeypatch):
    import scout_flags
    assert sq.pp_record_on() and "SLIP_PP_RECORD" not in {s.name for s in scout_flags.SWITCHES}
    now, row = datetime.now(timezone.utc), _row(1, "C", p=0.54)
    assert sq.exclusion(row, now, research_ok=True) is None
    for v in (None, "", "0", "off"):
        monkeypatch.delenv("SLIP_PP_RECORD", raising=False) if v is None else monkeypatch.setenv("SLIP_PP_RECORD", v)
        assert not sq.pp_record_on() and sq.exclusion(row, now, research_ok=True) == "grade" and "selection_order" not in sq.make_leg(_row(1), None)
        assert all(sq.part_on(p) for p in sq.V2_PARTS if p != "pp")


def test_only_the_order_of_prizepicks_legs_changes(monkeypatch):
    rows = [_row(1), _row(2, side="over", p=0.62), _row(3, "C", p=0.54), _row(1, book="underdog"), _row(2, side="over", p=0.62, book="underdog"),
            _row(3, "C", p=0.54, book="underdog")]
    new = {l["key"]: l for l in sq.pool(rows, research_ok=True)[0]}
    monkeypatch.setenv("SLIP_PP_RECORD", "0")
    old = {l["key"]: l for l in sq.pool(rows, research_ok=True)[0]}
    assert len(new) == 5 and len(old) == 4                                                       # the PrizePicks C letter joined, the Underdog one did not
    extra = {"selection_score", "selection_order"}
    for k, l in old.items():
        a, b = {x: v for x, v in l.items() if x != "rank"}, {x: v for x, v in new[k].items() if x not in extra | {"rank"}}
        assert a == b and (extra <= set(new[k])) == (l["book"] == "prizepicks")
    assert [l["rank"] for l in old.values() if l["book"] == "underdog"] == [new[k]["rank"] for k, l in old.items() if l["book"] == "underdog"]
    first = lambda legs: next(l["row_id"] for l in legs.values() if l["book"] == "prizepicks")   # noqa: E731
    assert first(old) == "p2" and first(new) == "p1"                                              # 62% Over (30/100) stands behind 60% Under (70/100)


def test_the_chance_is_read_on_a_decided_result():
    whole = sq.make_leg(_row(1, p=0.54, p_push=0.1), None)["selection_score"]
    assert whole == pytest.approx(po.score("nba", "threes", "full_game", "under", 0.6))


def test_a_matched_results_leg_takes_the_prizepicks_order_and_keeps_its_record_text(monkeypatch):
    import auto_build_evidence
    ev = {"n": 40, "matches": 30}
    monkeypatch.setattr(auto_build_evidence, "selection", lambda *a: {"selection_score": 0.111, "selection_evidence": ev})
    pp, ud = (sq.make_leg(dict(_row(1, book=b), _ab_profile=("a", "b", None)), None) for b in sq.PLATFORMS)
    assert pp["selection_score"] == po.score("nba", "threes", "full_game", "under", 0.6) and pp["selection_evidence"] is ev
    assert ud["selection_score"] == 0.111 and "selection_order" not in ud
    logged = autobuild_log._leg(pp)
    assert logged["selection_order"] == "po-1" and logged["selection_score"] == round(pp["selection_score"], 4)
    assert "selection_order" not in autobuild_log._leg(ud)


def test_prizepicks_builds_use_c_letters_without_the_shortage_note(monkeypatch):
    _board(monkeypatch, [_row(0, "A"), _row(1), _row(2, "C", p=0.54), _row(3, "C", p=0.54)])
    doc = _gen(_opts(size=4, count=2))
    assert _used(doc) == [{"p0", "p1", "p2", "p3"}]
    assert "first-choice" not in json.dumps(doc) and "no settled record yet" not in json.dumps(doc)
    assert doc["slips"][0]["why"].startswith("Ranked using settled results by stat and side where available. 4 matches, one leg each.")


def test_underdog_builds_keep_the_c_rule_and_its_note(monkeypatch):
    rows = [_row(i, g, p=p, book="underdog") for i, (g, p) in enumerate((("A", 0.62), ("B", 0.6), ("C", 0.54), ("C", 0.54)))]
    _board(monkeypatch, rows)
    o = dict(platform="underdog", entry_type="standard")
    got = {}
    for sw in ("0", "1"):
        monkeypatch.setenv("SLIP_PP_RECORD", sw)
        workspace_api._SLIP_POOL.clear()
        got[sw] = [[(s["why"], s["all_hit"], _l["row_id"]) for s in d["slips"] for _l in s["legs"]] for d in (_gen(_opts(size=n, count=2, **o)) for n in (2, 4))]
    assert got["0"] == got["1"] and {r for *_x, r in got["1"][0]} == {"u0", "u1"} and got["1"][1][0][0].endswith(workspace_api.RESERVE_NOTE)


def test_the_note_names_only_what_filled_the_build(monkeypatch):
    rows = [_row(i) for i in range(4)]
    for r in rows[2:]:
        r["market_chance"] = {"p_under": 0.50, "p_over": 0.50, "sources": 2}                      # between 47% and the NBA PrizePicks floor
    _board(monkeypatch, rows)
    doc = _gen(_opts(size=4, count=1))
    assert doc["slips"][0]["why"].endswith(workspace_api.RESERVE_NOTE_BOOKS) and "C letters" not in json.dumps(doc)
    monkeypatch.delenv("SLIP_PP_RECORD")
    workspace_api._SLIP_POOL.clear()
    assert _gen(_opts(size=4, count=1))["slips"][0]["why"].endswith(workspace_api.RESERVE_NOTE)     # off: the text of before too


def test_build_around_a_c_letter_works_on_prizepicks_only(monkeypatch):
    _board(monkeypatch, [_row(i, "C" if i == 3 else "B", p=0.54 if i == 3 else 0.6, book=b) for i in range(5) for b in sq.PLATFORMS])
    for book, ty in (("prizepicks", "power"), ("underdog", "standard")):
        rid = f"{book[0]}3"
        o = _opts(platform=book, entry_type=ty, size=2, count=3)
        doc = json.loads(workspace_api._generate(None, o, log=False, mode={"mode": "around", "around": ("nba", book, rid)})[1])
        if book == "prizepicks":
            assert len(doc["slips"]) == 3 and all(rid in s for s in _used(doc))
        else:
            assert not doc.get("slips")


def test_one_prizepicks_slip_never_holds_two_legs_of_one_match(monkeypatch):
    rows = []
    for i in range(6):
        r = _row(i)
        r["event"]["id"] = f"m{i // 3}"
        rows.append(r)
    _board(monkeypatch, rows)
    doc = _gen(_opts(size=2, count=8))
    assert doc["slips"] and all(len({l["event_id"] if "event_id" in l else l["event"] for l in s["legs"]}) == 2 for s in doc["slips"])
    assert not _gen(_opts(size=3, count=8))["slips"]                                              # two matches: no 3-pick, never a filler
