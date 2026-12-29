"""Offline book picker. Exercise the real API, retry, expiry and board readers with ordered replies."""

import pytest

from tests.test_page_restart_1223 import HUB, UP, cut
from tests.test_upgrade_browser import browser  # noqa: F401


PAGE = r"""
(() => {
  const SPORTS={nba:'NBA',nhl:'NHL'}, providers=['a','b'].map(id=>({id,sports:Object.keys(SPORTS)}));
  const R={me:{member:'one',sports:{nba:true,nhl:true},features:{extra_books:providers}}};
  const H={book:'a',sport:'nba',section:'board',extraRecs:[],extraState:null};
  const SESSION={},API='',TOKEN=null,failed=async(status,doc)=>new ApiError(status,doc);
  // The context blocks external requests. Simulate the connectivity of
  // our controlled transport independently of that network isolation.
  Object.defineProperty(navigator,'onLine',{configurable:true,value:true});
  const syncBooks=()=>{},paintBookStrip=()=>{};
  const calls=[],timers=new Map(),paints=[];
  let now=Date.parse('2026-12-28T10:00:00Z'),secondary=0;
  Date.now=()=>now; Math.random=()=>0;
  const setTimeout=(f,ms)=>{timers.set(f,now+ms);return f;},clearTimeout=f=>timers.delete(f);
  const fetch=path=>new Promise((reply,reject)=>calls.push({path,reply,reject}));
  const tick=ms=>{
    now+=ms;
    for(const [fn,t] of Array.from(timers))if(t<=now){timers.delete(fn);fn();}
  };
  const answer=(i,doc,status=200,headers={})=>calls[i].reply({
    ok:status>=200&&status<300,status,headers:new Headers(headers),json:async()=>doc
  });
  const iso=ms=>new Date(now+ms).toISOString();
  const board=(id,sport='nba',book='a',life=120000)=>({book,sport,feed:{state:'ok'},records:[
    {sport,offer:{platform:book,offer_id:id,seen_at:iso(-1000),expires_at:iso(life)},event:{start_utc:iso(3600000)}}
  ]});
  const ids=()=>H.extraRecs.map(r=>r.offer.offer_id);
  const paintBoard=()=>paints.push(ids()),paintBoardSoon=paintBoard;
  const additionalCount=()=>secondary,noteDeadline=()=>{};
""" + cut(UP, "  class ApiError extends", "  /* journey 2026-11-30") + cut(
    UP, "  const locks = new WeakMap()", "  const startWord ="
) + """
  const C={serverNow,started};
""" + cut(HUB, "  const EXTRA =", "  // Exchanges use") + cut(
    HUB, "  const allowed =", "\n"
) + "\n" + cut(HUB, "  const visibleSports =", "\n") + "\n" + cut(
    HUB, "  const contractLife=", "  function expirePrices()"
) + cut(HUB, "  const primaryBookCount=", "  function bookLinesState") + cut(
    HUB, "  const BOOK_LINES_EVERY=", "  // Bound the expensive reads"
) + cut(HUB, "  async function loadExtra()", "  function cutNote()") + """
  const choose=(book='a',sport=H.sport)=>{H.book=book;H.sport=sport;loadExtra();};
  const counts=(force=true)=>{loadBookLines(force);};
  Object.assign(window,{choose,counts,answer,ids,calls,tick,board,H,R,paints,bookCount,iso,
    more:()=>{loadExtraMore();}, comparisons:n=>{secondary=n;}, waits:()=>Array.from(timers.values(),t=>t-now)});
})();
"""


@pytest.fixture
def tab(browser):
    page = browser.new_page(offline=True, viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.add_script_tag(content=PAGE)
    yield page.evaluate
    page.close()
    assert not errors


def test_old_count_response_cannot_replace_newer_counts_or_reset_throttle(tab):
    tab("counts();counts();counts()")
    tab("answer(2,{books:{a:{nba:5}},feeds:{a:{nba:{state:'ok'}}}})")
    tab("answer(1,{books:{a:{nba:0}}});answer(0,{},503)")
    assert tab("[bookCount('a','nba'),!!H.bookLinesAt,paints.length,waits()]") == [5, True, 1, []]
    tab("counts();answer(3,{books:{a:{nba:-1}}})")
    assert tab("bookCount('a','nba')") is None


def test_first_sport_counts_then_all_books_on_demand(tab):
    tab("H.book='all';counts(false);counts(false)")
    assert tab("calls.map(c=>c.path)") == ["book-lines?sport=nba&ready=1"]
    tab("answer(0,{books:{a:{nba:17}}})")
    assert tab("bookCount('a','nba')") == 17
    tab("H.section='books';counts(false);counts(false)")
    assert tab("calls[1].path") == "book-lines?ready=1"
    tab("answer(1,{books:{a:{nba:16,nhl:22}}});H.sport='nhl';H.section='board'")
    tab("counts(false)")
    assert tab("[bookCount('a','nhl'),bookCount('a','nba'),calls.length]") == [22,16,2]


def test_late_single_league_response_cannot_overwrite_full_counts(tab):
    tab("H.book='all';counts(false);H.sport='nhl';counts(false)")
    assert tab("calls.map(c=>c.path)") == ["book-lines?sport=nba&ready=1","book-lines?ready=1"]
    tab("answer(1,{books:{a:{nhl:5,nba:7}}})")
    tab("answer(0,{books:{a:{nba:1}}})")
    assert tab("[bookCount('a','nhl'),bookCount('a','nba')]") == [5,7]


def test_cold_count_retries_a_client_timeout_once(tab):
    tab("counts();calls[0].reject({name:'AbortError'})")
    assert tab("waits()") == [4000]
    tab("tick(4000)")
    assert tab("calls.map(c=>c.path)") == ["book-lines?ready=1","book-lines?ready=1"]
    tab("calls[1].reject({name:'AbortError'})")
    assert tab("[calls.length,waits(),H.bookLinesAt]") == [2,[],0]


def test_initial_book_can_finish_after_ordinary_request_limit_and_skips_old_prices(tab):
    tab("choose()")
    assert tab("waits()") == [30000]
    tab("const x=board('valid'); x.records.push(board('closed','nba','a',15000).records[0]);"
        "window.firstReply=x; tick(18918)")
    tab("answer(0,firstReply)")
    assert tab("[ids(),H.extraState.state,calls.length,waits()]") == [["valid"], "ok", 1, []]


@pytest.mark.parametrize("during_body", [True,False])
def test_tab_rejoins_interrupted_build_at_most_once(tab, during_body):
    tab("choose()")
    abort = ".reply({ok:true,status:200,headers:new Headers(),json:async()=>{throw {name:'AbortError'}}})" if during_body else ".reject({name:'AbortError'})"
    tab("calls[0]" + abort)
    assert tab("waits()") == [4000]
    tab("tick(4000)")
    assert tab("calls[1].path === calls[0].path") is True
    tab("calls[1]" + abort)
    assert tab("[ids(),H.extraState.state,calls.length,waits()]") == [[], "error", 2, []]


@pytest.mark.parametrize("change", ["choose('b')", "R.me.member='two'", "R.me.features.extra_books=[]",
                                    "document.dispatchEvent(new Event('scout:session-ended'))"])
def test_interrupted_tab_never_rejoins_an_obsolete_visit(tab,change):
    tab("choose();calls[0].reject({name:'AbortError'})")
    tab(change)
    tab("tick(4000)")
    assert tab("calls.filter(c=>c.path.endsWith('book=a')).length") == 1


def test_next_page_keeps_its_existing_budget_and_no_automatic_timeout_retry(tab):
    tab("choose();answer(0,{...board('base'),cut:{next:0,loaded:1,available:2}})")
    tab("more()")
    assert tab("waits()") == [15000]
    tab("calls[1].reject({name:'AbortError'})")
    assert tab("[ids(),calls.length,waits()]") == [["base"],2,[]]


def test_cold_count_does_not_drop_first_numbers_when_build_exceeds_34_seconds(tab):
    tab("H.book='all';counts(false)")
    for i, wait in enumerate((5000, 7000, 9000, 11000, 12000)):
        tab(f"answer({i},{{warming:true,retry_s:5}},202)")
        assert tab("waits()") == [wait]
        assert tab("bookCount('a','nba')") is None
        tab(f"tick({wait})")
    tab("answer(5,{books:{a:{nba:27}}})")
    assert tab("calls.map(c=>c.path)") == ["book-lines?sport=nba&ready=1"] * 6
    assert tab("[bookCount('a','nba'),waits()]") == [27,[]]


def test_warm_poll_is_bounded_and_honors_longer_server_deadlines(tab):
    tab("counts();answer(0,{warming:true,retry_s:19},202)")
    for i, wait in enumerate((19000,7000,9000,11000,12000,14000,16000),1):
        assert tab("waits()") == [wait]
        tab(f"tick({wait})")
        tab(f"answer({i},{{warming:true,retry_s:5}},202)")
    assert tab("[calls.length,H.bookLinesAt,waits()]") == [8,0,[]]


def test_offline_count_only_resumes_on_a_connection_for_its_owner(tab):
    tab("counts();answer(0,{warming:true,retry_s:5},202)")
    tab("Object.defineProperty(navigator,'onLine',{configurable:true,value:false});tick(5000)")
    assert tab("[calls.length,waits()]") == [1,[]]
    tab("R.me.member='two';Object.defineProperty(navigator,'onLine',{value:true});window.dispatchEvent(new Event('online'))")
    assert tab("[calls.length,waits()]") == [1,[]]


def test_hidden_tab_does_not_poll_and_only_resumes_when_visible(tab):
    tab("counts();answer(0,{warming:true,retry_s:5},202)")
    tab("Object.defineProperty(document,'hidden',{configurable:true,value:true});tick(5000)")
    assert tab("[calls.length,waits()]") == [1,[]]
    tab("delete document.hidden;document.dispatchEvent(new Event('visibilitychange'));window.dispatchEvent(new Event('online'))")
    tab("answer(1,{books:{a:{nba:11}}})")
    assert tab("[calls.length,bookCount('a','nba'),waits()]") == [2,11,[]]


def test_headers_arrive_before_timeout_but_counts_body_is_interrupted(tab):
    tab("H.book='all';counts(false)")
    tab("calls[0].reply({ok:true,status:200,headers:new Headers(),json:async()=>{throw {name:'AbortError'}}})")
    assert tab("waits()") == [4000]
    tab("tick(4000)")
    assert tab("calls.map(c=>c.path)") == ["book-lines?sport=nba&ready=1"] * 2
    tab("answer(1,{books:{a:{nba:9}}})")
    assert tab("[bookCount('a','nba'),waits()]") == [9,[]]


def test_switches_share_retry_after_and_never_retry_another_account(tab):
    tab("H.book='all';counts(false);answer(0,{},503,{'Retry-After':'22'})")
    tab("H.section='books';counts(false);tick(21000)")
    assert tab("calls.length") == 1
    tab("tick(1000)")
    assert tab("calls.map(c=>c.path)") == ["book-lines?sport=nba&ready=1","book-lines?ready=1"]
    tab("calls[1].reject({name:'AbortError'})")
    tab("R.me.member='two';tick(4000)")
    assert tab("calls.length") == 2


@pytest.mark.parametrize("doc", [
    "{books:{a:{nba:0}},kept:{a:['nba']}}", "{books:{}}",
    "{books:{a:{nba:0}},feeds:{a:{nba:{expires_at:iso(-1)}}}}",
    "{books:{a:{nba:0}},feeds:{a:{nba:{state:'stale'}}}}",
])
def test_only_a_fresh_primary_zero_skips_a_book_read(tab, doc):
    tab("counts();answer(0,{books:{a:{nba:0}}})")
    tab("comparisons(1);choose()")
    assert tab("[calls.length,H.book,H.extraState.secondary]") == [1, "a", True]
    tab("comparisons(0);counts();answer(1," + doc + ")")
    tab("choose()")
    assert tab("calls[2].path") == "book-board?sport=nba&book=a"
    tab("answer(2,board('live'))")
    assert tab("ids()") == ["live"]


def test_return_to_same_book_discards_first_visit_and_pending_page(tab):
    tab("choose();choose('b');choose();answer(2,board('new'))")
    tab("answer(0,board('old'));answer(1,board('other','nba','b'))")
    assert tab("ids()") == ["new"]
    tab("H.extraCut.sports.nba={pages:2};choose();answer(3,{...board('base'),cut:{next:0,loaded:1,available:3}})")
    assert tab("calls[4].path") == "book-board?sport=nba&book=a&cursor=0"
    tab("choose('b');choose();answer(6,board('latest'))")
    tab("answer(4,{...board('late-page'),cut:{cursor:0,next:1}});answer(5,{},504)")
    assert tab("[ids(),calls.length,waits()]") == [["latest"], 7, []]


def test_more_button_retries_only_the_failed_page_and_rechecks_expiry(tab):
    tab("choose();answer(0,{...board('base','nba','a',5000),cut:{next:0,loaded:1,available:2}})")
    tab("more();more();answer(1,{error:'busy'},503,{'Retry-After':'6'})")
    assert tab("[H.extraCutBusy,ids(),waits()]") == [True, ["base"], [6000]]
    tab("tick(6000)")
    assert tab("calls[1].path===calls[2].path") is True
    tab("answer(2,{...board('page'),cut:{cursor:0,next:null,available_cut:1}})")
    assert tab("[ids(),H.extraCut.sports.nba.pages,H.extraCutBusy]") == [["page"], 1, False]


def test_late_manual_page_cannot_unlock_or_replace_a_new_visit(tab):
    tab("choose();answer(0,{...board('base'),cut:{next:0,loaded:1,available:2}})")
    tab("more();choose('b');choose();answer(3,{...board('new'),cut:{next:0,loaded:1,available:2}})")
    tab("more();answer(1,{...board('late'),cut:{cursor:0,next:null}});answer(2,{},502)")
    assert tab("[ids(),H.extraCutBusy,waits().length]") == [["new"], True, 1]
    tab("answer(4,{...board('current'),cut:{cursor:0,next:null}})")
    assert tab("[ids(),H.extraCutBusy,waits()]") == [["new", "current"], False, []]


def test_manual_page_cannot_repaint_another_member(tab):
    tab("choose();answer(0,{...board('base'),cut:{next:0,loaded:1,available:2}})")
    tab("more();R.me.member='two';answer(1,{...board('late'),cut:{cursor:0,next:null}})")
    assert tab("[ids(),H.extraCut.sports.nba.pages,paints.length]") == [["base"], 0, 3]


@pytest.mark.parametrize("failure", [
    "{},502,{'Retry-After':'7'}", "{error:'busy'},503,{'Retry-After':new Date(iso(7000)).toUTCString()}",
    "{},504,{'Retry-After':'7'}", "{...board('warming'),warming:true,retry_s:7},202",
])
def test_good_sport_shows_during_retry_and_expired_rows_stay_gone(tab, failure):
    tab("choose('a','all');answer(0," + failure + ");answer(1,board('hockey','nhl','a',6000))")
    assert tab("[ids(),waits()]") == [["hockey"], [7000]]
    tab("tick(6999)")
    assert tab("calls.length") == 2
    tab("tick(1)")
    assert tab("calls[2].path") == "book-board?sport=nba&book=a"
    tab("answer(2,board('recovered'))")
    assert tab("[ids(),H.extraState.state,waits()]") == [["recovered"], "ok", []]


def test_busy_has_one_bounded_budget_and_keeps_the_healthy_sport(tab):
    tab("choose('a','all');answer(0,board('ok'));answer(1,{error:'busy'},503)")
    for index, delay in enumerate([4000, 10000], 2):
        assert tab("waits()") == [delay]
        tab(f"tick({delay})")
        tab(f"answer({index},{{error:'busy'}},503)")
    assert tab("[ids(),calls.length,H.extraState.state,waits()]") == [["ok"], 4, "ok", []]


def test_count_retry_respects_forced_refresh_and_invalidates_old_number(tab):
    tab("counts();answer(0,{books:{a:{nba:9}}})")
    tab("counts();answer(1,{},504,{'Retry-After':'12'})")
    assert tab("bookCount('a','nba')") is None
    tab("tick(1000);counts();tick(10999)")
    assert tab("calls.length") == 2
    tab("tick(1)")
    assert tab("calls.length") == 3
    tab("answer(2,{books:{a:{nba:4}}})")
    assert tab("[bookCount('a','nba'),waits()]") == [4, []]


@pytest.mark.parametrize("change", [
    "R.me.member='two'", "document.dispatchEvent(new Event('scout:account-changed'))",
    "document.dispatchEvent(new Event('scout:session-ended'))", "R.me.features.extra_books=[]",
])
def test_member_change_stops_late_counts_and_board_retry(tab, change):
    tab("counts();choose();answer(1,{warming:true,retry_s:4})")
    tab(change + ";answer(0,{books:{a:{nba:1}}});tick(5000)")
    assert tab("[H.bookLines,calls.length,waits()]") == [None, 2, []]


def test_no_stale_or_wrong_sport_rows_on_a_failed_refresh(tab):
    tab("choose();answer(0,board('old'))")
    tab("choose('a','all');answer(1,{...board('closed'),feed:{state:'stale'}});answer(2,board('wrong'))")
    assert tab("[ids(),H.extraState.state]") == [[], "stale"]
    tab("choose();answer(3,{},403);answer(4,{},404)")
    assert tab("[ids(),H.extraState.state,waits()]") == [[], "error", []]
