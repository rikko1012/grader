"""Same-byte 304s and transient failures must not freeze the board."""
import types
import pytest
import grade_every as g
from tests.test_grade_every_1223 import body, read, row, NOW


@pytest.fixture(autouse=True)
def grading(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY","1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT","0")
    monkeypatch.setenv("SCOUT_PRICE_GUARD","0")
    clock=[NOW]
    monkeypatch.setattr(g, "STATS", dict(g.STATS))
    monkeypatch.setattr(g,"time",types.SimpleNamespace(
        time=lambda:clock[0],monotonic=lambda:clock[0],perf_counter=g.time.perf_counter))
    g.reset()
    yield clock
    g.reset()


def test_same_bytes_retry_at_bounded_intervals(grading,monkeypatch):
    src=body(row())
    calls=[]
    real=g.build
    def flaky(*a,**kw):
        calls.append(1)
        if len(calls)<=6:raise TimeoutError("feed")
        return real(*a,**kw)
    monkeypatch.setattr(g,"build",flaky)
    for i,delay in enumerate((1,2,4,8,16,16),1):
        assert g.board_body("nba",src) is src
        assert g.state()["boards"]["nba"]["retry_in_s"]==delay
        grading[0]+=delay-.01
        for _ in range(700):assert g.board_body("nba",src) is src
        assert len(calls)==i
        grading[0]+=.01
    result=g.board_body("nba",src)
    assert read(result)["o1"]["scout"]["ga"]==g.MARK
    assert "consecutive_failures" not in g.state()["boards"]["nba"]
    assert g.board_body("nba",src) is result
    assert len(calls)==7


def test_new_feed_and_other_league_are_not_blocked(monkeypatch):
    src=body(row())
    real=g.build
    def flaky(sport,b,*a,**kw):
        if b is src:raise ValueError()
        return real(sport,b,*a,**kw)
    monkeypatch.setattr(g,"build",flaky)
    assert g.board_body("nba",src) is src
    assert set(read(g.board_body("nfl",body(row(3,sport="nfl")))))=={"o3"}
    assert set(read(g.board_body("nba",body(row(2)))))=={"o2"}


def test_stale_queued_copy_cannot_replace_newer_foreground_result(monkeypatch):
    late=[]
    class Later:
        def __init__(self,target,**kw):late.append(target)
        def start(self):pass
    first=g.board_body("nba",body(row()))
    monkeypatch.setattr(g.threading,"Thread",Later)
    assert g.board_body("nba",body(row(2))) is first
    assert len(late)==1
    fresh=body(row(3))
    final=g.board_body("nba",fresh,wait=True)
    late[0]()
    assert g.board_body("nba",fresh) is final
    assert set(read(final))=={"o3"}
    assert not g._BUSY


def test_busy_flag_recovers_from_os_refusal(monkeypatch):
    class Busy:
        def __init__(self,**kw):pass
        def start(self):raise RuntimeError("thread count")
    one=g.board_body("nba",body(row()))
    monkeypatch.setattr(g.threading,"Thread",Busy)
    two=body(row(2))
    assert g.board_body("nba",two) is one and not g._BUSY
    assert set(read(g.board_body("nba",two,wait=True)))=={"o2"}


def test_new_sizing_policy_does_not_serve_old_grades(monkeypatch):
    src=body(row(scout={"projection": 15.0}))
    before=g.board_body("nba",src)
    monkeypatch.setenv("SCOUT_PRICE_GUARD","1")
    after=g.board_body("nba",src)
    assert before!=after
    assert read(after)["o1"]["scout"]["units"]==0
