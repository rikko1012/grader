"""The optional Fantasy Score data is only a display on an existing player card."""
from copy import deepcopy
from pathlib import Path
import time

import pytest

from offer_contracts import cfb_fantasy_prices as panel, new_sports_prices as wire
import workspace_newsports as web

FIELD, PP = panel.FIELD, wire.PP
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    for switch in ("SPORTS_CFB_PP_FANTASY_1229", "SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS"):
        monkeypatch.setenv(switch,"1")


def fixture(now, direction=None):
    seen, end, start = wire.iso(now-2), wire.iso(now+298), wire.iso(now+7200)
    o = dict(platform=PP,sport="cfb",player_id="cfb:prizepicks:22",event_id="cfb:prizepicks:777",
             offer_id="115",player="Test Player",role="WR",team="MIA",opponent="UTAH",teams=["MIA","UTAH"],
             match="MIA @ UTAH",scope="full_game",stat="rec_yds",label="Receiving Yards",
             observed_at=seen,start=start,variant="standard",revision="1"*64,line=55.5,
             sides={"over":{"multiplier":None},"under":{"multiplier":None}})
    row = dict(offer=o,row_id=wire.rid(o),quote=dict(observed_at=seen,evaluated_at=seen,expires_at=end),
               no_forecast="no_forecast")
    quotes = [["18","standard",28.5,direction],["19","goblin",23,"over"],["20","demon",34,"over"]]
    item = panel.seal(seen,end,[panel.witness(o)],quotes)
    block = dict(sport="cfb",platform=PP,seen=seen,main={},other=[],cfb_fantasy_prices=[item])
    doc = dict(sport="cfb",feeds={PP:dict(state="ok",at=seen)},research_prices={PP:block},rows=[row])
    return doc, row, item


def build(doc):
    row, = doc["rows"]
    rec = web._bare_record(row,"cfb")
    k = PP, row["row_id"]
    table = {k:dict(row=row,offer=row["offer"],rec=rec)}
    before = deepcopy(rec)
    assert list(web._price_rows(doc,"cfb",table,time.time())) == []
    assert list(table)==[k] and table[k]["rec"]==before
    return dict(index=table, feeds=doc["feeds"]), k


def line(view):
    snap,k = view
    code,card = web.line_doc(None,"cfb",*k,snap=snap)
    assert code == 200
    return card


def test_distinct_market_never_a_card_action_or_a_grade(monkeypatch):
    now = int(time.time())
    doc,row,item = fixture(now)
    snap,k = build(doc)
    card = line((snap,k))
    key = web.price_state(snap,*k)
    shown = card.pop(FIELD)
    assert shown["label"] == "Fantasy Score" and card["record"]["market"]["stat_label"] == "Receiving Yards"
    assert shown["prices"] == [dict(line_type="standard",line=28.5,direction=None),
                                dict(line_type="goblin",line=23,direction="over"),
                                dict(line_type="demon",line=34,direction="over")]
    assert card["forecast"] is None and not card["history"]["series"]
    for oid, *_ in item[2]:
        rid = wire.rid(dict(row["offer"],offer_id=oid))
        assert web.line_doc(None,"cfb",PP,rid,snap=snap)[0] == 404
    monkeypatch.setenv("SPORTS_CFB_PP_FANTASY_1229","0")
    assert key != web.price_state(snap,*k)
    assert line((snap,k)) == line(build(doc)) == card


@pytest.mark.parametrize("change", ["start","player_id","event_id","team","role","opponent","offer_id",
                                     "observed_at","revision","scope","stat","line"])
def test_no_receipt_for_a_different_parent(change):
    doc,row,_ = fixture(int(time.time()))
    offer = row["offer"]
    if change == "line":
        offer[change] += 1
    elif change in ("start","observed_at"):
        offer[change] = wire.iso(wire.ts(offer[change])-1)
    else:
        offer[change] += "2"
    row["row_id"] = wire.rid(offer)
    assert FIELD not in line(build(doc))


def test_earliest_deadline_and_wrong_display_identity(monkeypatch):
    now = int(time.time())
    doc,row,item = fixture(now)
    row["link"] = dict(event_id="cfb:espn:9",player_id="cfb:espn:5")
    row["source_lock"] = wire.iso(now+7)
    snap,k = build(doc)
    data = line((snap,k))[FIELD]
    assert data["expires_at"] == row["source_lock"] and data["player_id"] == row["link"]["player_id"]
    snap["index"][k]["rec"]["player"]["id"] = "cfb:espn:6"
    assert FIELD not in line((snap,k))
    snap,k = build(doc)
    item[2][0][2] = 99
    assert FIELD not in line((snap,k))
    doc,row,item = fixture(now)
    item[:] = panel.seal(doc["feeds"][PP]["at"],wire.iso(now+8),item[1],item[2])
    snap,k = build(doc)
    key = web.price_state(snap,*k)
    monkeypatch.setattr(time,"time",lambda:now+8)
    assert FIELD not in line((snap,k)) and key != web.price_state(snap,*k)


@pytest.mark.parametrize("history", [False, True])
def test_event_only_link_keeps_the_receipted_pp_player(history):
    doc,row,item = fixture(int(time.time()))
    row["link"] = {"event_id":"cfb:espn:401874299"}
    if history:
        row["research_log"] = dict(event_id=row["link"]["event_id"], player_id="cfb:espn:5159175",
                                   games=[], stat="rec_yds", scope="full_game")
    snap,k = build(doc)
    card = line((snap,k))
    assert card[FIELD]["event_id"] == "cfb:espn:401874299"
    assert card[FIELD]["player_id"] == card["record"]["player"]["id"] == "cfb:prizepicks:22"
    assert card[FIELD]["prices"][0]["line"] == 28.5
    before = deepcopy(row)
    snap["index"][k]["rec"]["player"].update(id="cfb:espn:5159175", key="cfb:espn:5159175")
    assert FIELD not in line((snap,k)) and row == before


@pytest.mark.parametrize("bad", ["game","league","missing","blank","log","reschedule","receipt","forecast"])
def test_event_only_never_repairs_a_conflicting_link(bad):
    now = int(time.time())
    doc,row,item = fixture(now)
    row["link"] = {"event_id":"cfb:espn:401874299"}
    if bad == "league": row["link"]["event_id"] = "cfb:other:401874299"
    if bad == "missing": row["link"] = {"player_id":"cfb:espn:9"}
    if bad == "blank": row["link"]["player_id"] = ""
    snap,k = build(doc)
    x = snap["index"][k]
    if bad == "game": x["rec"]["event"]["id"] = "cfb:espn:123"
    if bad == "log": row["research_log"] = {"event_id":"cfb:espn:123"}
    if bad == "reschedule": row["research_log"] = dict(event_id=row["link"]["event_id"], schedule_difference=True)
    if bad == "receipt": item[2][0][2] = 29.5
    if bad == "forecast": row.update(forecast={},identity=row["link"])
    assert panel.display(snap,x,now,now+200) is None


def test_warm_copy_expires_even_when_the_parent_is_unchanged(monkeypatch):
    import card_ready
    now = int(time.time())
    doc,_,item = fixture(now)
    item[:] = panel.seal(doc["feeds"][PP]["at"],wire.iso(now+10),item[1],item[2])
    snap,k = build(doc)
    monkeypatch.setattr(card_ready,"_current",lambda *a:(snap,"cfb"))
    monkeypatch.setattr(card_ready,"_SIGS",{})
    sig = card_ready.signature("cfb", *k, now=now)
    assert sig[2] == now+10
    copy = dict(sig=sig[0],at=now,life=300,until=sig[2])
    key = ("cfb",*k)
    monkeypatch.setattr(card_ready,"_STORE",{key:copy})
    assert card_ready.ready(key,now+9) == copy and card_ready.ready(key,now+10) is None
    monkeypatch.setenv("SPORTS_CFB_PP_FANTASY_1229","0")
    assert card_ready.ready(key,now+1) is None
    monkeypatch.setenv("SPORTS_CFB_PP_FANTASY_1229","1")
    assert card_ready.ready(key,now+1) == copy
    snap["index"][k].pop(FIELD)
    assert card_ready.ready(key,now+1) is None


@pytest.mark.parametrize("bad", ["expiry","seal","parent","quote","variant","missing_standard","alternate_side",
                                  "duplicate","same_line","duplicate_group","unavailable","stale"])
def test_tamper_or_malformed_even_with_valid_digest(bad):
    now = int(time.time())
    doc,row,item = fixture(now)
    block = doc["research_prices"][PP]
    if bad == "expiry": item[0] = wire.iso(now+9999)
    if bad == "seal": item[3] = "1"*32
    if bad == "parent": item[1][0] = "0"*32
    if bad == "quote": item[2][0][2] += 1
    if bad == "variant": item[2][1][1] = "another"
    if bad == "missing_standard": item[2].pop(0)
    if bad == "alternate_side": item[2][2][3] = None
    if bad == "duplicate": item[2][1][0] = item[2][0][0]
    if bad == "same_line": item[2][2][2] = item[2][0][2]
    if bad == "duplicate_group": block[FIELD].append(deepcopy(item))
    if bad == "unavailable": doc["feeds"][PP]["state"] = "stale"
    if bad == "stale": doc["feeds"][PP]["at"] = wire.iso(now-300)
    if bad not in ("seal","quote"):
        item[:] = panel.seal(block["seen"], *item[:3])
    assert FIELD not in line(build(doc))


def paint(page,card):
    """Run the actual v3 player renderer with just the local card. No server."""
    page.route("**/*",lambda route:route.abort())
    page.set_content("""<!DOCTYPE html><html data-ui-v3="1" data-pg-switch="1"><head>
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <style>body{margin:0;font-family:Arial,sans-serif} #hub-detail{--c-gut:12px;--c-body:Arial;--c-head:Arial}</style>
      </head><body><main id="u-hub"><div id="hub-detail" class="v3p-l3">
      <div class="h-card-head"></div><div id="hub-decision"></div><div id="hub-card-body"></div>
      </div></main></body></html>""")
    page.add_style_tag(content=(ROOT/"web/v3/player3.css").read_text("utf8"))
    page.evaluate("""doc=>{
      const box=document.querySelector('#hub-detail'),r=doc.record,h=box.querySelector('.h-card-head');
      window.scoutCardDefault=3;
      window.ScoutV3={esc:v=>String(v).replaceAll('&','&amp;').replaceAll('<','&lt;'),onHub:f=>window.initCard=f,setSport:()=>{}};
      window.scoutNow=()=>Date.parse(doc.record.offer.seen_at)+2000;
      box.dataset.id=[r.sport,r.offer.platform,r.offer.offer_id].join('|');
      h.__v3Card={doc,row:JSON.parse(JSON.stringify(r)),rec:r,card:r.player.id,offers:[r],markets:[r],wait:false};
      h.textContent=r.player.name+' · '+r.market.stat_label;
    }""",card)
    page.add_script_tag(content=(ROOT/"web/v3/player.js").read_text("utf8"))
    page.evaluate("window.initCard()")
    page.locator(".v3p-cfb-prices").wait_for(state="visible",timeout=4000)


def test_newer_fantasy_companion_requires_the_same_current_quote_and_expires_with_the_board():
    browser = pytest.importorskip("playwright.sync_api")
    now = int(time.time())
    doc,_,_ = fixture(now)
    card = line(build(doc))
    card["record"]["offer"]["expires_at"] = wire.iso(now + 298)
    with browser.sync_playwright() as pw:
        app = pw.webkit.launch()
        page = app.new_page(viewport=dict(width=390, height=844), has_touch=True, is_mobile=True)
        errors = []
        page.on("pageerror",lambda exc:errors.append(str(exc)))
        paint(page,card)
        result = page.evaluate("""async () => {
          const box=document.querySelector('#hub-detail'), h=box.querySelector('.h-card-head').__v3Card;
          const row=h.row, start=Date.parse(row.offer.seen_at);
          async function show(mutate) {
            const a=h.row=JSON.parse(JSON.stringify(row));
            a.offer.seen_at=new Date(start-136000).toISOString();
            a.offer.expires_at=new Date(start+164000).toISOString();
            window.scoutNow=()=>start+134000;
            mutate(a);
            box.__paint();
            await Promise.resolve();
            const panel=box.querySelector('.v3p-cfb-prices');
            return panel ? panel.querySelectorAll('dd').length : 0;
          }
          const counts = [await show(()=>{})];
          for (const mutate of [
            a=>a.offer.line+=1, a=>a.offer.over.payout=1.5, a=>a.offer.under.offered=false,
            a=>a.offer.revision='changed', a=>a.offer.revision_kind='approximate',
            a=>a.offer.seen_at=new Date(start+1000).toISOString(), a=>a.offer.seen_at='invalid',
            a=>delete a.offer.expires_at, a=>a.offer.expires_at=new Date(start+165000).toISOString(),
            a=>a.player.opponent='OTHER', a=>a.player.id='other', a=>a.event.lock_utc=new Date(start+150000).toISOString(),
            a=>a.withdrawn=true, a=>a.offer.suspended=true, a=>a.market.period='first_half',
            a=>window.scoutNow=()=>start+164000
          ]) counts.push(await show(mutate));
          return counts;
        }""")
        assert result == [3] + [0] * 16
        assert not errors
        app.close()


@pytest.mark.parametrize("width,direction",[(320,None),(390,"over")])
def test_phone_neutral_or_explicit_over_no_actions_no_foreign_card(width,direction):
    browser = pytest.importorskip("playwright.sync_api")
    doc,_,_ = fixture(int(time.time()),direction)
    card = line(build(doc))
    with browser.sync_playwright() as pw:
        app = pw.webkit.launch()
        page = app.new_page(viewport=dict(width=width,height=800),has_touch=True,is_mobile=True)
        errors = []
        page.on("pageerror",lambda ex:errors.append(str(ex)))
        paint(page,card)
        pane = page.locator(".v3p-cfb-prices")
        assert pane.locator("dt").all_text_contents() == ["Standard","Goblin","Demon"]
        assert pane.locator("dd").all_text_contents() == ["Over 28.5" if direction else "28.5","Over 23","Over 34"]
        assert "Other market" in pane.inner_text() and "Fantasy Score" in pane.inner_text()
        assert pane.locator("button,a,input,[data-hub]").count() == 0
        assert pane.evaluate("n=>n.scrollWidth <= n.clientWidth && n.getBoundingClientRect().right<=innerWidth")
        page.evaluate("""flag=>{
          const box=document.querySelector('#hub-detail'), h=box.querySelector('.h-card-head').__v3Card;
          if (flag) h.row.player.id='cfb:prizepicks:222';
          else window.scoutNow=()=>Date.parse(h.doc.cfb_fantasy_prices.expires_at);
          box.__paint();
        }""", bool(direction))
        pane.wait_for(state="detached",timeout=3000)
        assert not errors
        app.close()
