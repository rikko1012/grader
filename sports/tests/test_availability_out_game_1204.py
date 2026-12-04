"""av-1204 (repair 2026-12-04): the card and the grade never disagree about a game.

Live case (2026-12-04): ESPN listed a player Out (status Out, fantasyStatus GTD, return date 12-05, entry for the 12-03
game); his 12-06 00:30Z game (12-05 in New York) kept letters and stakes while his card said Out. Rule now:
  - Out + GTD + return date AFTER the game's US date -> held (no chance / letter / stake / leg) and shown Out;
  - a ruling (or Out + GTD) with no return date -> held and shown Out;
  - return date on / before the game's US date (expected back) -> not held, and NOT shown Out for that game (card,
    board tag, teammates list, slate / match context of that game);
  - ESPN's designation for the entry unknown (archive unreadable, not yet archived) -> not held, shown as av-1;
  - Questionable / Doubtful / Day-to-day records never hold and are never turned into Out; NFL Out + QUESTIONABLE /
    DOUBTFUL and no designation still never hold, so they are not shown Out either.
SPORTS_AVAIL_DATES_1204=0 restores av-1 exactly. Every name in the fixtures is a TEST FIXTURE."""
import json

import pytest

from sports import availability as av
from sports import store
from sports.tests import test_availability_av1 as base
from sports.tests.test_availability_av1 import KAT, MATE, GAME, inj, desig

# the live entry's exact shape (dates as ESPN sent them)
LIVE_REC = dict(status="out", at="2026-12-02T21:31:47Z", as_of="2026-12-02T18:05:00Z")
LIVE_DESIG = {"status": "Out", "fantasy_status": "GTD", "return_date": "2026-12-05", "espn_date": "2026-12-02T18:05Z"}
LIVE_GAME = "2026-12-06T00:30:00Z"          # 19:30 on 12-05 in New York


def _live(**kw):
    return inj(KAT, LIVE_REC["status"], LIVE_REC["at"], as_of=LIVE_REC["as_of"], **kw)


# ------------------------------------------------------------------------------------------------------ pure rules
def test_expected_back_by_the_game_is_not_held_and_not_shown_out():
    assert av.hold(_live(), LIVE_DESIG, LIVE_GAME) is None
    assert av.shown_out(_live(), LIVE_DESIG, LIVE_GAME) is False


def test_out_gtd_with_return_after_the_game_is_held_and_shown_out():
    wed = "2026-12-03T00:00:00Z"                                        # 19:00 on 12-02 in New York: the listed game
    assert av.hold(_live(), LIVE_DESIG, wed) == "av_out"
    assert av.shown_out(_live(), LIVE_DESIG, wed) is True
    # US date, not the UTC date: return 12-06 vs a game at 00:30Z on 12-06 (still 12-05 in New York) -> out for it
    later = dict(LIVE_DESIG, return_date="2026-12-06")
    assert av.hold(_live(), later, LIVE_GAME) == "av_out" and av.shown_out(_live(), later, LIVE_GAME) is True


def test_ruled_out_reads_the_same_dates():
    ruled = dict(LIVE_DESIG, fantasy_status="OUT")
    assert av.hold(_live(), dict(ruled, return_date="2026-12-08"), LIVE_GAME) == "av_out"
    assert av.shown_out(_live(), dict(ruled, return_date="2026-12-08"), LIVE_GAME) is True
    assert av.hold(_live(), ruled, LIVE_GAME) is None                    # back by the game's date
    assert av.shown_out(_live(), ruled, LIVE_GAME) is False


@pytest.mark.parametrize("fs", ["QUESTIONABLE", "DOUBTFUL", "PROBABLE", "IR-R", None, ""])
def test_out_with_a_non_ruling_designation_is_never_held_nor_shown_out(fs):
    d = dict(LIVE_DESIG, fantasy_status=fs, return_date="2026-12-13")     # NFL early-week Out shape
    assert av.hold(_live(), d, LIVE_GAME) is None
    assert av.shown_out(_live(), d, LIVE_GAME) is False


@pytest.mark.parametrize("st,fs", [("out", "OUT"), ("out", "GTD"), ("injured_reserve", "IR"), ("suspended", "SUSP")])
def test_a_ruling_with_no_return_date_is_held_and_shown_out(st, fs, monkeypatch):
    rec = inj(KAT, st, LIVE_REC["at"], as_of=LIVE_REC["as_of"])
    d = dict(LIVE_DESIG, fantasy_status=fs, return_date=None)            # nothing says he is back before the game
    assert av.hold(rec, d, LIVE_GAME) == f"av_{st}"
    assert av.shown_out(rec, d, LIVE_GAME) is True
    monkeypatch.setenv("SPORTS_AVAIL_DATES_1204", "0")                    # av-1: no return date was never held
    assert av.hold(rec, d, LIVE_GAME) is None and av.shown_out(rec, d, LIVE_GAME) is True


def test_unknown_designation_is_not_held_and_stays_shown():
    # missing data never holds - and never removes a listed fact (archive unreadable, not yet archived, older entry)
    assert av.hold(_live(), None, LIVE_GAME) is None
    assert av.shown_out(_live(), None, LIVE_GAME) is True
    other = dict(LIVE_DESIG, espn_date="2026-11-30T18:05Z", return_date="2026-12-20")   # an older ESPN entry
    assert av.hold(_live(), other, LIVE_GAME) is None and av.shown_out(_live(), other, LIVE_GAME) is True
    # a bare Out ESPN sends with no designation for this same entry is known: not a ruling, not shown Out
    bare = dict(LIVE_DESIG, fantasy_status=None, return_date=None)
    assert av.hold(_live(), bare, LIVE_GAME) is None and av.shown_out(_live(), bare, LIVE_GAME) is False


@pytest.mark.parametrize("st", ["questionable", "doubtful", "day_to_day", "probable"])
@pytest.mark.parametrize("fs", ["GTD", "QUESTIONABLE", "DOUBTFUL", "OUT"])
def test_questionable_doubtful_day_to_day_never_hold(st, fs):
    rec = inj(KAT, st, LIVE_REC["at"], as_of=LIVE_REC["as_of"])
    d = dict(LIVE_DESIG, fantasy_status=fs, return_date="2026-12-20")
    assert av.hold(rec, d, LIVE_GAME) is None
    assert av.shown_out(rec, d, LIVE_GAME) is True                        # not an Out record: passed through unchanged


def test_nfl_inactive_list_is_shown_out():
    d = dict(LIVE_DESIG, fantasy_status="QUESTIONABLE", return_date=None)
    assert av.shown_out(_live(), d, LIVE_GAME, {"active": False}) is True


def test_rollback_restores_av1_exactly(monkeypatch):
    monkeypatch.setenv("SPORTS_AVAIL_DATES_1204", "0")
    assert av.hold(_live(), dict(LIVE_DESIG, return_date="2026-12-08"), LIVE_GAME) is None   # GTD never held
    assert av.hold(_live(), dict(LIVE_DESIG, fantasy_status="OUT", return_date="2026-12-08"), LIVE_GAME) == "av_out"
    for d in (LIVE_DESIG, None, dict(LIVE_DESIG, fantasy_status="QUESTIONABLE")):
        assert av.shown_out(_live(), d, LIVE_GAME) is True                 # every listed record shown, as av-1


# ------------------------------------------------------------------------------------------------ snapshot build
def _slate(tmp_path):
    from sports import snapshots
    return json.loads((snapshots.snap_root(tmp_path) / "nba" / "slate.json").read_text(encoding="utf-8"))


def _setup(tmp_path, monkeypatch, kat_rd, mate_rd, kat_fs="GTD", mate_fs="GTD"):
    con = store.connect()
    rid = base._world(con)
    store.put(con, inj(KAT, "out", "2026-10-23T20:30:00Z"))
    store.put(con, inj(MATE, "out", "2026-10-23T20:30:00Z", as_of="2026-10-23T17:00:00Z"))
    base._news(tmp_path, monkeypatch, {KAT: desig(kat_fs, kat_rd), MATE: desig(mate_fs, mate_rd, "2026-10-23T17:00Z")})
    return con, rid


def _slate_inj(base_dir):
    return {i["player_id"] for e in _slate(base_dir)["events"] for i in e["injuries"]}


def _mates(pf):
    return [i["player_id"] for c in pf["factors"]["context"] if c["key"] == "teammates_out" for i in c["items"]]


def test_build_expected_back_keeps_the_grade_and_shows_no_out(tmp_path, monkeypatch):
    # both listed Out (GTD) with ESPN's return date = the game's US date (2026-10-23): expected back for it
    con, rid = _setup(tmp_path, monkeypatch, "2026-10-23", "2026-10-23")
    board, pf, man, san = base._build(con, tmp_path / "b")
    qs = base._quotes(pf)
    assert qs and all((q.get("x") or {}).get("v") != "av-1" for q in qs)          # not held: the grade stands
    assert man["availability"]["held_rows"] == {} and man["availability"]["listed"] == 2
    assert not [k for k in san["keys"] if k[0] == rid and k[2] == "av_out"]
    assert pf["injury"] is None                                                     # card: no Out label
    assert KAT not in board["injuries"]                                             # board tag: none
    assert _slate_inj(tmp_path / "b") == set()                                      # slate / match context: none
    assert _mates(pf) == []                                                         # teammates list: no Out
    # rollback: av-1 exactly - not held, every listed record shown
    monkeypatch.setenv("SPORTS_AVAIL_DATES_1204", "0")
    board0, pf0, man0, _ = base._build(con, tmp_path / "c")
    assert pf0["injury"]["status"] == "out" and KAT in board0["injuries"] and _mates(pf0) == [MATE]
    assert _slate_inj(tmp_path / "c") == {KAT, MATE}
    assert man0["availability"]["held_rows"] == {}
    assert [q.get("x") for q in base._quotes(pf0)] == [q.get("x") for q in qs]      # same signal either way
    con.close()


def test_build_out_for_the_game_is_held_and_shown_out(tmp_path, monkeypatch):
    # Out + GTD with return 10-25, after the 10-23 game: held, and the card says Out
    con, rid = _setup(tmp_path, monkeypatch, "2026-10-25", "2026-10-25")
    board, pf, man, san = base._build(con, tmp_path / "b")
    qs = base._quotes(pf)
    assert qs and all(q["x"]["b"] == "av_out" and "g" not in q["x"] and "s" not in q["x"] for q in qs)
    assert man["availability"]["held_rows"] == {"av_out": 1}
    assert [k for k in san["keys"] if k[0] == rid][0][2] == "av_out"
    assert pf["injury"]["status"] == "out" and board["injuries"][KAT]["status"] == "out"
    assert _slate_inj(tmp_path / "b") == {KAT, MATE}
    assert _mates(pf) == [MATE]
    # rollback: GTD is not a ruling under av-1 -> not held, Out still shown (the old disagreement, exactly)
    monkeypatch.setenv("SPORTS_AVAIL_DATES_1204", "0")
    _, pf0, man0, _ = base._build(con, tmp_path / "c")
    assert man0["availability"]["held_rows"] == {} and pf0["injury"]["status"] == "out"
    assert all((q.get("x") or {}).get("v") != "av-1" for q in base._quotes(pf0))
    con.close()


def test_build_teammate_list_follows_the_teammates_own_game(tmp_path, monkeypatch):
    # KAT expected back (no Out on his card, grade stands); MATE ruled out past the game (listed as out on KAT's card)
    con, _ = _setup(tmp_path, monkeypatch, "2026-10-23", "2026-11-02", mate_fs="OUT")
    _, pf, _, _ = base._build(con, tmp_path / "b")
    assert pf["injury"] is None and _mates(pf) == [MATE]
    assert all((q.get("x") or {}).get("v") != "av-1" for q in base._quotes(pf))
    con.close()


def test_build_questionable_record_is_unchanged(tmp_path, monkeypatch):
    con = store.connect()
    base._world(con)
    store.put(con, inj(KAT, "questionable", "2026-10-23T20:30:00Z"))
    base._news(tmp_path, monkeypatch, {KAT: dict(desig("QUESTIONABLE"), status="Questionable")})
    board, pf, man, _ = base._build(con, tmp_path / "b")
    assert pf["injury"]["status"] == "questionable" and man["availability"]["held_rows"] == {}
    assert all((q.get("x") or {}).get("v") != "av-1" for q in base._quotes(pf))
    con.close()


def test_build_unreadable_archive_shows_what_av1_shows(tmp_path, monkeypatch):
    con = store.connect()
    base._world(con)
    store.put(con, inj(KAT, "out", "2026-10-23T20:30:00Z"))
    store.put(con, inj(MATE, "out", "2026-10-23T20:30:00Z", as_of="2026-10-23T17:00:00Z"))
    monkeypatch.setenv("SPORTS_NEWS_DB", str(tmp_path / "none.db"))              # archive missing: designation unknown
    board, pf, man, _ = base._build(con, tmp_path / "b")
    monkeypatch.setenv("SPORTS_AVAIL_DATES_1204", "0")
    board0, pf0, man0, _ = base._build(con, tmp_path / "c")
    assert pf["injury"] == pf0["injury"] and pf["injury"]["status"] == "out"
    assert board["injuries"] == board0["injuries"] and KAT in board["injuries"]
    assert _mates(pf) == _mates(pf0) == [MATE]
    assert _slate_inj(tmp_path / "b") == _slate_inj(tmp_path / "c") == {KAT, MATE}
    assert man["availability"]["held_rows"] == man0["availability"]["held_rows"] == {}
    assert [q.get("x") for q in base._quotes(pf)] == [q.get("x") for q in base._quotes(pf0)]
    con.close()


def test_build_nfl_shaped_non_rulings_are_neither_held_nor_shown_out(tmp_path, monkeypatch):
    # ESPN's NFL report shapes on the same build path (the rule is league-free): early-week Out + QUESTIONABLE and IR
    # designated to return (IR-R) with return dates after the game - not rulings (av-1), so not held and not listed Out
    con = store.connect()
    base._world(con)
    store.put(con, inj(KAT, "out", "2026-10-23T20:30:00Z"))
    store.put(con, inj(MATE, "injured_reserve", "2026-10-23T20:30:00Z", as_of="2026-10-23T17:00:00Z"))
    base._news(tmp_path, monkeypatch, {KAT: desig("QUESTIONABLE", "2026-10-26"),
                                       MATE: desig("IR-R", "2026-11-02", "2026-10-23T17:00Z")})
    board, pf, man, _ = base._build(con, tmp_path / "b")
    assert man["availability"]["held_rows"] == {}
    assert all((q.get("x") or {}).get("v") != "av-1" for q in base._quotes(pf))
    assert pf["injury"] is None and KAT not in board["injuries"] and _mates(pf) == []
    assert _slate_inj(tmp_path / "b") == set()
    con.close()
