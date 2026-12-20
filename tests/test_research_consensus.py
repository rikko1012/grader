"""The exact member endpoint and its JS reader. All quotes here are synthetic."""
import copy
import gzip
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import board_parity
import market_column as mc
import payout_modifiers as pm
import workspace_api as api
import workspace_books as wb
import workspace_live_prices as live
import workspace_sports as ws

NOW = 1_800_000_000
ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def evaluate(*cases):
    if not NODE:
        pytest.skip("Node not installed")
    script = """
      const reader = require('./web/v3/research-consensus.js');
      const rows = JSON.parse(require('fs').readFileSync(0,'utf8'));
      const result = rows.map(([r,d,side,t]) => [
        reader.market(r,side,d,t),reader.payout(r,side,t)
      ]);
      process.stdout.write(JSON.stringify(result));
    """
    data = [[r, d, side, (now[0] if now else NOW) * 1000] for r, d, side, *now in cases]
    result = subprocess.run([NODE, "-e", script], input=json.dumps(data), capture_output=True,
                            text=True, encoding="utf-8", cwd=ROOT, timeout=15, check=True)
    return json.loads(result.stdout)


def price(book, line=5.5, over=1.9, under=1.9, age=30, **opts):
    mid = isinstance(over, list)
    b = dict(p=book, l=line, t=wb._iso(NOW - age), kind="mid" if mid else "devig", v="main",
             over=over, under=None if mid else under, c=sum(over) / 2 if mid else round(under / (over + under), 4))
    return {**b, "in": True, **opts}


def offer(sport="nba", platform="prizepicks", side="over", line=5.5, push=0.0, books=None,
          marks=(1, 1), variant="standard", dirs=(1, 1), age=10, clock=NOW):
    """Use the actual adapter to produce both its JSON record and private index entry."""
    e = sport + ":espn:42"
    stat = "points" if sport == "nba" else "rec"
    a, b = .6 * (1 - push), .4 * (1 - push)
    doc = {"fc": {"f1": {"po": a if side == "over" else b, "pu": b if side == "over" else a,
                          "pp": push, "m": "sm-1", "mu": line + (1 if side == "over" else -1)}},
           "events": {e: {"start_utc": wb._iso(clock + 3600)}}}
    q = dict(p=platform, r="offer:" + platform + ":test", l=line, v=variant, o=list(dirs),
             t=wb._iso(clock - age), m=list(marks), f="f1",
             x={"v": "cf-2", "ln": side, "gr": "B", "gp": "sports-gp-1", "pbasis": "excl_push", "pp": push})
    if books is None:
        books = [price("betrivers", line), price("fanduel", line), price("kalshi", line, [.49, .51])]
    m = {"k": f"{e}|p-1|{stat}|full_game", "e": e, "pid": "p-1", "n": "Fixture player",
         "st": stat, "mk": {"bk": books}}
    r, x = ws.record_of(sport, doc, m, q, {})
    board_parity.attach(r)
    pm.attach(r)
    x.update(rec=json.dumps(r).encode(), books=ws._book_rows(m["mk"], line))
    return r, x


def snap(*pairs, gen=1, clock=NOW):
    return {"as_of": wb._iso(clock - 90), "built_at": wb._iso(clock - 60), "gen": gen,
            "body": json.dumps({"records": [r for r, x in pairs]}).encode(),
            "feeds": {k: {"state": "ok"} for k in wb.PICKEM},
            "index": {(x["p"], x["rid"]): x for r, x in pairs}}


class Local:
    def __init__(self):
        self.bodies = {}

    def shared(self, key, compute, ttl):
        assert ttl == {"ws_market_column": mc.TTL, "ws_line": api.LINE_TTL}[key[0]]
        if key not in self.bodies:
            self.bodies[key] = compute()
        return self.bodies[key]

    def send(self, status, doc):
        return status, doc

    def send_shared(self, key, status, body, keep):
        assert keep == 60 and key[0] == "ws_market_column"
        return status, json.loads(body)

    def read(self, league="nba", status=200):
        code, doc = api.GET["market-column"](self, self, {"sport": league}, "fixture", False, "market-column")
        assert code == status
        return doc


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(mc, "time", SimpleNamespace(time=lambda: NOW))
    monkeypatch.setattr(ws, "_SNAP", {})
    monkeypatch.setattr(live, "_CACHE", {})
    monkeypatch.setattr(api, "access", lambda *_: {"nba": True, "nfl": True})
    monkeypatch.setattr(api, "read_sports", lambda: ("nba", "nfl", "cs2"))
    monkeypatch.setattr(ws, "call", lambda *_a, **_k: pytest.fail("Unexpected remote read"))
    monkeypatch.setattr(wb, "snap", lambda *_a, **_k: pytest.fail("The endpoint must pin the published snapshot"))
    monkeypatch.setattr(live, "_read", lambda *_a: pytest.fail("Market columns cannot start a price request"))
    for flag in ("SCOUT_PARITY_EDGE", "SCOUT_MARKET_COLUMN", "SCOUT_PAYOUT_MODIFIERS", "SCOUT_LIVE_BOOK_PRICES"):
        monkeypatch.setenv(flag, "1")
    return Local()


@pytest.mark.parametrize("sport,app,side", [("nba", "prizepicks", "over"), ("nfl", "underdog", "under")])
def test_real_endpoint_to_adapter(client, sport, app, side):
    r, x = offer(sport, app, side)
    before = copy.deepcopy(r)
    ws._SNAP[sport] = snap((r, x))
    doc = client.read(sport)
    assert doc["board_at"] == ws._SNAP[sport]["as_of"]
    assert doc["counts"]["with_fair"] == doc["counts"]["with_prediction_market"] == 1
    other = "under" if side == "over" else "over"
    (m, pay), (opp, rev), (expired, _), (old, stale) = evaluate(
        (r, doc, side), (r, doc, other), (r, doc, side, NOW + 60), (r, doc, side, NOW + 1790))
    assert m["fair"]["p"] == .5 and m["fair"]["gap"] == .1 and m["fair"]["disagree"]
    assert m["fair"]["families"] == 3 and m["pm"][0]["gap"] == .1
    assert pay["be"] == r["parity"]["be"] and abs(pay["gap"] - (.6 - pay["be"])) < .0001
    assert opp["fair"]["gap"] is None and opp["pm"][0]["gap"] is None and rev["gap"] is None
    assert expired is old is stale is None
    assert r == before and client.read(sport) == doc and len(client.bodies) == 1


def test_canonical_key_can_cover_both_apps_but_not_another_record(client):
    r, x = offer(books=[price("betrivers"), price("fanduel"), price("kalshi", over=[.56, .58])])
    u, y = offer(platform="underdog", side="under", books=[price("kalshi", over=[.56, .58])])
    assert r["key"] == u["key"]
    ws._SNAP["nba"] = snap((r, x), (u, y))
    doc = client.read()
    cases = [(r, doc, "over"), (u, doc, "under")]
    for group, keys in {"player": ["id", "key"], "event": ["id", "start_utc"],
                        "market": ["stat", "period", "line_type"], "scout": ["read_rev", "side"],
                        "offer": ["platform", "revision", "offer_id", "seen_at", "line"]}.items():
        for k in keys:
            alt = copy.deepcopy(r)
            alt[group][k] = 3.5 if k == "line" else "changed"
            cases.append((alt, doc, "over"))
    raw = doc["rows"][r["key"]]
    for invalid in [{**raw, "id": None}, {**raw, "also": [raw]}, {"fair": raw["fair"], "pm": raw["pm"]}]:
        cases.append((r, dict(doc, rows={r["key"]: invalid}), "over"))
    first, second, *bad = evaluate(*cases)
    assert first[0]["fair"]["families"] == 3 and first[0]["pm"][0]["p"] == .57
    assert second[0]["fair"] is None and second[0]["pm"][0]["p"] == .43
    assert second[0]["pm"][0]["gap"] == .17
    assert all(m is None for m, _ in bad)


def test_known_push_and_settlement(client):
    books = [price(k, 5) for k in ["betrivers", "hardrockbet", "fanduel"]] + [price("kalshi", 5, [.48, .52])]
    r, x = offer(line=5, push=.05, books=books)
    ws._SNAP["nba"] = snap((r, x))
    doc = client.read()
    (m, pay), = evaluate((r, doc, "over"))
    assert m["fair"]["books"] == ["betrivers", "hardrockbet"] and m["pm"] == []
    assert m["fair"]["gap"] == .1 and pay["gap"] == .0226


def test_unverified_contract_hold_cap_and_no_deferred_expiry(client):
    books = [price("kalshi", over=[.30, .32], age=292), price("polymarket", over=[.49, .51], age=280)]
    r, x = offer("nfl", side="under", books=books)
    ws._SNAP["nfl"] = snap((r, x))
    doc = client.read("nfl")
    (m, _), (one, _), (none, _) = evaluate(*[(r, doc, "under", NOW + t) for t in (0, 8, 20)])
    assert m["fair"] is None and m["until"] == (NOW + 8) * 1000
    assert all(row["held"] and row["gap"] is None for row in m["pm"])
    assert [v["platform"] for v in one["pm"]] == ["polymarket"]
    assert none is None


def test_access_and_flags(client, monkeypatch):
    assert client.read(status=503)["error"] == "board_unavailable"
    monkeypatch.setenv("SCOUT_MARKET_COLUMN", "0")
    assert client.read(status=404)["error"] == "not found"
    monkeypatch.setenv("SCOUT_MARKET_COLUMN", "1")
    monkeypatch.setattr(api, "access", lambda *_: {"nba": False})
    assert client.read(status=404)["error"] == "not found"


def _page(client, index=0, member="fixture"):
    q = {"sport": "nba", "view": "pages", "part": str(index)}
    return api.GET["market-column"](client, client, q, member, False, "market-column")


def _read_pages(pages, records):
    if not NODE:
        pytest.skip("Node not installed")
    script = """
      const api = require('./web/v3/research-consensus.js');
      const {pages,records,at} = JSON.parse(require('fs').readFileSync(0,'utf8'));
      (async()=>{
        const calls=[];
        const d=await api.load(async p=>{
          calls.push(p);
          const n=Number(new URLSearchParams(p.split('?')[1]).get('part') || 0);
          if (!pages[n]) throw Error('disconnected');
          return pages[n];
        },'market-column?sport=nba',()=>at);
        process.stdout.write(JSON.stringify({calls,count:Object.keys(d.rows).length,
          values:records.map(r=>api.market(r,r.scout.side,d,at))}));
      })().catch(e=>{ console.error(e); process.exitCode=1; });
    """
    args = json.dumps(dict(pages=pages, records=records, at=NOW * 1000))
    result = subprocess.run([NODE, "-e", script], input=args, capture_output=True,
                            text=True, encoding="utf-8", cwd=ROOT, timeout=20, check=True)
    return json.loads(result.stdout)


def test_paged_transport_honors_feature_and_member_access_before_read(client, monkeypatch):
    assert _page(client, -1)[0] == _page(client, "01")[0] == _page(client, mc.PAGE_COUNT_LIMIT)[0] == 400
    assert not client.bodies
    monkeypatch.setenv("SCOUT_MARKET_COLUMN", "0")
    assert _page(client)[0] == 404
    monkeypatch.setenv("SCOUT_MARKET_COLUMN", "1")
    monkeypatch.setattr(api, "access", lambda *_: {"nba": False})
    assert _page(client)[0] == 404
    assert not client.bodies


def test_paged_endpoint_one_edition_exact_rows_and_two_families(client, monkeypatch):
    # Two different app offers on the same row key, one of which has one book only.
    p = offer(books=[price("fanduel"), price("betrivers")])
    u = offer(platform="underdog", side="under", books=[price("kalshi", over=[.56, .58])])
    extra = offer(books=[price("betrivers"), price("unibet_au")])
    extra[0]["key"] = "single-family"
    extra[0]["offer"]["offer_id"] = extra[1]["rid"] = "different-offer"
    extra[0]["player"]["id"] = extra[1]["pid"] = "different-player"
    extra[1]["rec"] = json.dumps(extra[0]).encode()
    ws._SNAP["nba"] = snap(p, u, extra)
    status, page = _page(client)
    assert status == 200 and page["part"] == 0 and page["count"] == 2
    assert _page(client, 1)[0] == 409
    assert _page(client, member="different-account") == (status, page)
    assert len(client.bodies) == 1
    records = [p[0], u[0], extra[0]]
    read = _read_pages([page], records)
    assert len(read["calls"]) == read["count"] == 1
    a, b, c = read["values"]
    assert a["fair"]["families"] == 2 and b["fair"] is None and b["pm"][0]["p"] == .43 and c is None
    legacy = _read_pages([client.read()], records)
    assert legacy["values"] == read["values"]


def _varied_records(n):
    import random
    rng = random.Random(12122)
    source, idx = offer()
    for i in range(n):
        pid = f"p-{i}"
        ids = ["%032x" % rng.getrandbits(128) for _ in range(3)]
        rec = {**source, "key": f"row-{i}", "player": {**source["player"], "id": pid, "key": pid},
               "offer": {**source["offer"], "offer_id": ids[0], "revision": ids[1]},
               "scout": {**source["scout"], "read_rev": ids[2]}}
        index = dict(idx, rid=ids[0], rev=ids[1], read_rev=ids[2], pid=pid, pkey=pid,
                     rec=json.dumps(rec).encode())
        yield rec, index


def test_paged_stress_read_all_rows_no_partial_retry_or_mixed_edition(client, monkeypatch):
    samples = list(_varied_records(2000))
    ws._SNAP["nba"] = snap(*samples)
    status, chunks = mc.board(client, "nba", paged=True)
    assert status == 200 and 1 < len(chunks) <= mc.PAGE_COUNT_LIMIT
    assert max(len(gzip.compress(b, 6, mtime=0)) for b in chunks) <= 96000
    pages = [_page(client, n)[1] for n in range(len(chunks))]
    assert len(client.bodies) == 1
    assert sum(len(page["rows"]) for page in pages) == pages[0]["count"] == len(samples)
    records = [samples[i][0] for i in (0, len(samples) // 2, -1)]
    read = _read_pages(pages, records)
    assert read["count"] == len(samples) and all(a["fair"]["families"] == 3 for a in read["values"])
    assert read["calls"] == ["market-column?sport=nba&view=pages" + (f"&part={i}" if i else "")
                             for i in range(len(pages))]
    for bad in (None, dict(pages[1], rev="0" * 32), dict(pages[1], part=0), dict(pages[1], columns=[]),
                dict(pages[1], sport="nfl"), dict(pages[1], until=NOW * 1000)):
        invalid = _read_pages([pages[0], bad], records)
        assert len(invalid["calls"]) == 2 and invalid["count"] == 0 and invalid["values"] == [None] * len(records)
    ws._SNAP["nba"] = snap(*samples[:1], gen=2)
    replacement = _page(client)[1]
    assert replacement["rev"] != pages[0]["rev"] and replacement["count"] == 1
    assert _page(client, 1)[0] == 409


def test_paged_limit_never_silently_truncates(client, monkeypatch):
    monkeypatch.setattr(mc, "PAGE_RAW_LIMIT", 700)
    monkeypatch.setattr(mc, "PAGE_COUNT_LIMIT", 1)
    ws._SNAP["nba"] = snap(*_varied_records(12))
    assert _page(client)[0] == 503


@pytest.mark.parametrize("value", [
    [], [["p-1", "points", "full_game", 5.5, 2.05, 1.8, "main"]],
    [["p-1", "points", "full_game", 6.5, 1.9, 1.9, "main"]],
    [["p-1", "points", "full_game", 5.5, 1.9, 1.9, "main"], ["bad"]],
    [["p-1", "points", "full_game", 5.5, 1.9, 1.9, "main"],
     ["p-1", "points", "full_game", 5.5, 2.1, 1.9, "main"]],
])
def test_withdrawal_or_unverified_update_invalidates_cache_immediately(client, value):
    r, x = offer(books=[price("fanduel"), price("betrivers")])
    ws._SNAP["nba"] = snap((r, x))
    assert client.read()["rows"][r["key"]]["fair"]["families"] == 2
    live._CACHE["nba"] = {"srv": client, "groups": {("fanduel", x["e"]): (NOW - 1, value)}}
    assert not client.read()["rows"] and len(client.bodies) == 2


def test_reconfirmation_cannot_extend_quote_or_resurrect_stale_board(client):
    r, x = offer(books=[price("fanduel", age=895), price("betrivers")])
    ws._SNAP["nba"] = snap((r, x))
    raw = ["p-1", "points", "full_game", 5.5, 1.9, 1.9, "main"]
    live._CACHE["nba"] = {"srv": client, "groups": {("fanduel", x["e"]): (NOW - 1, [raw])}}
    # A remote reader may be busy. No call, or wait on its lock, is necessary.
    doc = client.read()
    (a, _), (b, _) = evaluate((r, doc, "over"), (r, doc, "over", NOW + 5))
    assert a["until"] == (NOW + 5) * 1000 and b is None
    ws._SNAP["nba"] = snap(offer(books=[price("fanduel")]), gen=2)
    assert not client.read()["rows"] and len(client.bodies) == 2


def test_families_relays_and_latest_observation_only(client):
    books = [price("fanduel"), price("oddsapi:fanduel"), price("betrivers"), price("unibet_au"),
             price("draftkings"), price("bovada"), price("oddsapi:unknown"), price("prizepicks")]
    r, x = offer(books=books)
    ws._SNAP["nba"] = snap((r, x))
    fair = client.read()["rows"][r["key"]]["fair"]
    assert fair["families"] == 2 and fair["books"] == ["betrivers", "fanduel", "unibet_au"]
    old, conflicting = books[0], price("fanduel", over=1.8)
    for i, latest in enumerate([conflicting, dict(old, t=None), price("fanduel", age=2, kind="one_sided"),
                                price("fanduel", age=1, **{"in": False}), price("fanduel", age=-1)]):
        ws._SNAP["nba"] = snap(offer(books=books + [latest]), gen=i + 2)
        assert not client.read()["rows"]


def test_newer_sibling_does_not_supply_or_leave_an_older_price(client):
    r, x = offer(books=[price("fanduel"), price("betrivers")])
    u, y = offer(platform="underdog", books=[price("fanduel", age=3, over=1.8), price("betrivers")])
    ws._SNAP["nba"] = snap((r, x), (u, y))
    doc = client.read()
    (old, _), (new, _) = evaluate((r, doc, "over"), (u, doc, "over"))
    assert old is None and new["fair"]["p"] > .50

    # Two conflicting observations at the same time are both unusable.
    ws._SNAP["nba"] = snap((r, x), offer(platform="underdog",
                            books=[price("fanduel", over=1.8), price("betrivers")]), gen=2)
    assert not client.read()["rows"]


def test_bad_record_does_not_remove_valid_prices_elsewhere(client):
    r, x = offer()
    bad = dict(x, rec=json.dumps({**r, "scout": "bad"}).encode())
    s = snap((r, x))
    s["index"].update({("prizepicks", "malformed"): bad, ("prizepicks", "broken"): {"books": [{}]},
                       ("prizepicks", "bad-json"): {"rec": b"{"}, "missing": []})
    ws._SNAP["nba"] = s
    assert client.read()["rows"][r["key"]]["fair"]["families"] == 3


@pytest.mark.parametrize("bad", [
    price("fanduel", age=900), price("fanduel", age=-1), price("fanduel", t="2027-01-15T08:00:00"),
    price("fanduel", c=.59), price("fanduel", kind="one_sided"), price("fanduel", line=6.5),
    price("fanduel", v="promo"), price("fanduel", **{"in": False}), price("kalshi", over=[.48, .52], age=300),
    price("kalshi", over=[.49, .51], c=.6), price("kalshi", over=[.48, .56]),
    price("kalshi", over=[.55, .45]), price("polymarket", over=[.48, .52], age=-1),
])
def test_no_stale_crossed_or_wrong_line_quote(client, bad):
    ws._SNAP["nba"] = snap(offer(books=[price("betrivers"), bad]))
    assert not client.read()["rows"]


def test_devig_from_confirmed_decimal_pair_when_redundant_reading_absent(client):
    r, x = offer(books=[price("fanduel", c=None), price("betrivers", c=None)])
    ws._SNAP["nba"] = snap((r, x))
    assert client.read()["rows"][r["key"]]["fair"]["p_over"] == .5
    x["books"][0][1].update(under=None)
    ws._SNAP["nba"] = snap((r, x), gen=2)
    assert not client.read()["rows"]


def test_bad_index_or_held_record_has_no_comparison(client):
    r, x = offer()
    broken = []
    for k in ["p", "rid", "rev", "pid", "pkey", "st", "scope", "line_type", "l", "e", "read_rev", "start"]:
        s = snap((r, x))
        s["index"][(x["p"], x["rid"])] = dict(x, **{k: "changed"})
        broken.append(s)
    for k in ("wh", "av", "started"):
        broken.append(snap((r, dict(x, **{k: True}))))
    stale = snap((r, x))
    stale["feeds"]["prizepicks"]["state"] = "stale"
    broken.extend([stale, snap(offer(age=1800)), snap(offer(age=-1)),
                   dict(snap((r, x)), built_at=wb._iso(NOW - ws.STALE_S))])
    for i, s in enumerate(broken):
        ws._SNAP["nba"] = dict(s, gen=i)
        assert not client.read()["rows"]


def test_withheld_held_and_conflicting_probabilities_never_leak(client):
    r, x = offer()
    ws._SNAP["nba"] = snap((r, x))
    original = client.read()
    cases = []
    changes = [{"chance_withheld": True}, {"letter_held": True}, {"hold": {"label": "Price old"}},
               {"uncalibrated": True}, {"offer_fact": {"actionable": False}},
               {"p_side": .58}, {"p_push": None}, {"p_under": .90},
               {"shown": {"basis": "excl_push", "p_side": .55, "p_push": 0}}]
    for i, fields in enumerate(changes):
        altered = copy.deepcopy(r)
        altered["scout"].update(fields)
        cases.append((copy.deepcopy(altered), original, "over"))
        pm.attach(altered)
        assert "edge_vs_own_break_even" not in altered["payout"]
        ws._SNAP["nba"] = snap((altered, dict(x, rec=json.dumps(altered).encode())), gen=i + 2)
        for row in client.read()["rows"].values():
            assert "gap" not in row.get("fair", {}) and all("edge" not in p for p in row.get("pm", []))
    for m, p in evaluate(*cases):
        assert m is None or (m["fair"]["gap"] is None and all(q["gap"] is None for q in m["pm"]))
        assert p is None or p["gap"] is None


def test_modifiers_are_side_specific_and_unpublished_thresholds_stay_blank(client):
    r, _ = offer(platform="underdog", marks=(.85, 1.07))
    assert "break_even" not in r["payout"] and "edge_vs_own_break_even" not in r["payout"]
    goblin, _ = offer(variant="goblin", dirs=(1, 0))
    single, _ = offer(dirs=(1, 0))
    assert "break_even" not in single["payout"]
    fake = copy.deepcopy(r)
    fake["offer"]["over"]["payout"] = 1.08
    (_, o), (_, u), (_, g), (_, na), (_, absent), (_, altered) = evaluate(
        (r, {}, "over"), (r, {}, "under"), (goblin, {}, "over"), (goblin, {}, "under"),
        (single, {}, "over"), (fake, {}, "over"))
    assert o["multiplier"] == .85 and u["multiplier"] == 1.07 and g["label"] == "Goblin"
    assert all(v["be"] is None and v["gap"] is None and v["reason"] for v in (o, u, g))
    assert na is absent is altered is None


def test_missing_releases_or_mismatched_terms_cannot_be_reconstructed(client, monkeypatch):
    r, x = offer()
    ws._SNAP["nba"] = snap((r, x))
    doc = client.read()
    row = doc["rows"][r["key"]]
    row["fair"].pop("gap")
    row["pm"][0].pop("edge")
    r["payout"].pop("edge_vs_own_break_even")
    bad = copy.deepcopy(r)
    bad["payout"]["break_even"]["over"] = .5
    (m, p), (_, altered) = evaluate((r, doc, "over"), (bad, doc, "over"))
    assert m["fair"]["gap"] is None and not m["fair"]["disagree"] and m["pm"][0]["gap"] is None
    assert p["gap"] is None and altered is None
    monkeypatch.setenv("SCOUT_PAYOUT_MODIFIERS", "0")
    assert "payout" not in pm.attach(r)


def test_retained_starter_loses_old_edge_on_board_and_detail(client, monkeypatch):
    """A partial read can carry a trusted withdrawal. Rebuilding just scout leaks the old chance."""
    from tests.test_nba_starter_web_1216 import AT, RetainedFeed
    feed = RetainedFeed(monkeypatch)
    monkeypatch.setattr(ws, "KEEP_MIN", 1)
    monkeypatch.setattr(ws, "_player", lambda *args: None)
    feed.head["markets"][0]["q"].append(
        dict(p="underdog", r="linked", l=7.5, g=1, o=[1, 1], t=AT, v="balanced", m=[1., 1.],
             lr=dict(f="f1", ln=8.0, po=.6, pu=.4, pp=0.), x=dict(v="cf-2", ln="over", gr="B")))
    original = feed.build()
    key = next(k for k, x in original["index"].items() if x["r"] == "linked")
    monkeypatch.setattr(ws, "snapshot", lambda *args: ws._SNAP["nba"])

    def load_detail():
        q = {"sport": "nba", "book": key[0], "id": key[1]}
        code, raw = api.GET["line"](client, client, q, "fixture", False, "line")
        assert code == 200
        return json.loads(raw)

    released = json.loads(original["index"][key]["rec"])
    assert released["payout"]["edge_vs_own_break_even"] == .0655
    assert load_detail()["record"]["payout"] == released["payout"]
    feed.remove_platform()
    retained = feed.build()
    held = json.loads(retained["index"][key]["rec"])
    assert held["scout"]["chance_withheld"] and held["scout"]["p_side"] is None
    assert "edge_vs_own_break_even" not in held["payout"]
    assert held in json.loads(retained["body"])["records"]
    status, card = ws.line_doc(None, "nba", *key, snap=retained)
    assert status == 200 and card["record"] == held
    assert all(row["p_side"] is None for row in card["books"] if row["row_id"] == key[1])
    assert "edge_vs_own_break_even" not in json.dumps(card)
    assert "edge_vs_own_break_even" not in json.dumps(load_detail()) and len(client.bodies) == 2
    assert json.loads(original["index"][key]["rec"]) == released
