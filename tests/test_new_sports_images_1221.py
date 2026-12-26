"""The board and line card share an exact player id; only ready local portraits enter the index."""
import json
import time

import pytest

import img_cache as cache
import img_index
import img_newsports as photos
import img_profiles as profiles
import workspace_newsports as adapter
from tests.test_img_cache import png


PP = "https://static.prizepicks.com/images/players/Test/First.webp"
UD = "https://assets.underdogfantasy.com/player-images/cbb/uniquefile.png"
VLR = "https://owcdn.net/img/66193fcfde2a8.png"
BP = "https://dfpiiufxcciujugzjvgx.supabase.co/storage/v1/object/public/players/2026/m1/CleanX.webp"
BP_THUMB = BP.replace("/object/public/", "/render/image/public/") + "?width=384&quality=85"
VAL_PAGE = (f'<link href="https://www.vlr.gg/player/7458/moose" rel="canonical">'
            f'<meta property="og:image" content="{VLR}"><img src="//owcdn.net/img/66193fcfde2a8.png" alt="moose">')
COD_PAGE = (f'<meta property="og:image" content="{BP}"><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps({"props": {"pageProps": {"player": {"id": 9, "tag": "CleanX", "headshot": BP}}}}) + "</script>")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_IMG_DIR", str(tmp_path / "images"))
    monkeypatch.setenv("SCOUT_IMG_WARM", "0")
    monkeypatch.setattr(cache, "HOST_GAP_S", 0)
    cache.reset()
    img_index.reset()
    adapter.reset()
    yield
    cache.reset()
    img_index.reset()
    adapter.reset()


@pytest.mark.parametrize("pid,name,path", [
    ("cbb:espn:5313542", "Myles Mayfield", "/mens-college-basketball/players/full/5313542.png"),
    ("cfb:espn:4870906", "Arch Manning", "/college-football/players/full/4870906.png"),
    ("wnba:espn:4432830", "Jordan Horston", "/wnba/players/full/4432830.png"),
    ("nhl:nhl:8484145", "Z. Benson", "/mugs/nhl/latest/8484145.png"),
    ("mlb:mlb:689266", "Dylan Dodd", "/people/689266/headshot/67/current.png"),
    ("valorant:vlr:7458", "moose", VLR),
    ("cod:breakingpoint:9", "CleanX", BP_THUMB),
])
def test_real_snapshot_board_and_detail_share_photo(tmp_path, monkeypatch, pid, name, path):
    from sports.new_sports import member
    from sports.tests import test_new_sports_member_1211 as M
    M.clock()
    sport, source, number = pid.split(":")
    provider = sport + ":prizepicks:271"
    offer = M.offer(sport, player=name, player_id=provider)
    identity = dict(M.proof(offer), source=source, player_id=pid, event_id=sport + ":" + source + ":1")
    M.offers_file(tmp_path, sport, [offer])
    M.put(tmp_path, M.receipt(offer, ident=identity))
    doc = member.build(tmp_path, sport, env=M.on(sport))
    monkeypatch.setattr(adapter.remote, "call", lambda *a, **kw: (doc, None))
    st, original = adapter._build(None, sport)
    assert st == 200
    doc["images"] = {} if sport in ("cod", "valorant") else {provider: PP}
    st, body = adapter._build(None, sport)
    assert body == original and b"https://" not in body
    record = json.loads(body)["records"][0]
    code, detail = adapter.line_doc(None, sport, "prizepicks", record["offer"]["offer_id"])
    assert code == 200 and detail["record"]["player"]["id"] == record["player"]["id"] == pid
    monkeypatch.setattr(img_index, "_snap", lambda *a: adapter._SNAP[sport])
    pages = []

    def read(url, limit):
        pages.append(url)
        return COD_PAGE if sport == "cod" else VAL_PAGE

    monkeypatch.setattr(profiles, "_read", read)
    assert not json.loads(img_index.build(None, sport)[1])["p"]
    assert not pages
    profiles.run_due()
    key = ("p", sport, source + number)
    assert cache._SRC[key][-1].endswith(path)
    if doc["images"]:
        assert cache._SRC[key][0] == PP
    assert cache.fetch_one(key, get=lambda url: png()) == "stored"
    result = json.loads(img_index.build(None, sport)[1])
    assert result["n"] == {name: pid}
    local = result["p"][pid][0]
    assert local.startswith(f"/img/p/{sport}/{source}{number}.webp?v=")
    assert cache.answer(local.split("?")[0])[0] == 200


def _research_item(sport="cfb", platform="prizepicks"):
    from sports.new_sports import member
    from sports.tests import test_new_sports_member_1211 as M
    M.clock()
    ident = "271" if platform == "prizepicks" else "75242de7-a08d-4b1e-8369-40c1c711b27a"
    o = M.offer(sport, platform=platform, player_id=f"{sport}:{platform}:{ident}")
    row = member._bare_row(sport, "a", o, M.NOW)
    prefix = sport + ":" + photos.SPORTS[sport] + ":"
    row["research_log"] = dict(player_id=prefix+"711", event_id=prefix+"888", stat=o["stat"],
                               scope=o["scope"], games=[[prefix+"111", "2024-01-01T00:00:00Z", "Other", 16]])
    return {"row": row, "rec": adapter._bare_record(row, sport)}


@pytest.mark.parametrize("sport,platform", [("cbb","prizepicks"), ("cfb","prizepicks"),
                                          ("cfb","underdog"), ("nhl","underdog")])
def test_existing_exact_research_roster_on_provider_only_row(tmp_path, sport, platform):
    from sports.new_sports import player_images
    item = _research_item(sport, platform)
    row, rec = item["row"], item["rec"]
    pid = row["offer"]["player_id"]
    canonical = row["research_log"]["player_id"]
    assert rec["player"]["id"] == pid and rec["history"]["l10"]["n"] == 1
    assert not rec["slip_ok"] and not rec["scout"]["grade"]
    before = json.dumps(item, sort_keys=True)
    assert not player_images.for_board(tmp_path, sport, [row])
    if sport == "nhl":
        url = "https://assets.nhle.com/mugs/nhl/20262027/ANA/711.png"
        roster = {"forwards":[{"id":711, "headshot":url}]}
    else:
        url = cache.espn_headshot(photos.ESPN[sport], 711)
        roster = {"athletes":[{"items":[{"id":"711", "headshot":{"href":url}}]}]}
    player_images.remember(tmp_path, sport, "roster", roster)
    images = player_images.for_board(tmp_path, sport, [row])
    assert images == {canonical: url}
    snap = {"index":{1:item}, "images":images}
    assert photos.sources(sport, snap) == {pid:[url]}
    assert photos.candidates(sport, pid, photos.sources(sport, snap))[1] == [url]
    assert json.dumps(item, sort_keys=True) == before
    # An image under a different official player ID or an app's URL cannot fill the gap.
    for bad in (url.replace("711.png", "712.png"), PP, UD):
        snap["images"] = {canonical:bad}
        assert not photos.sources(sport, snap)
    if platform == "prizepicks":
        snap["images"] = {canonical:url, pid:PP}
        assert photos.sources(sport, snap) == {pid:[PP]}


@pytest.mark.parametrize("case", ["event", "stat", "scope", "stale", "cross", "missing", "future",
                                  "conflict", "ambiguous", "unbound", "refresh"])
def test_research_photo_never_borrows_on_bad_evidence(case):
    from copy import deepcopy
    item = _research_item()
    row, snap = item["row"], {"index":{1:item}}
    log = row["research_log"]
    snap["images"] = {log["player_id"]:cache.espn_headshot("college-football", 711)}
    if case == "event":
        row["link"] = {"event_id":"cfb:espn:999"}
    if case == "stat":
        log["stat"] = "other"
    if case == "scope":
        log["scope"] = "first_half"
    if case == "stale":
        row["quote"]["fresh"] = False
    if case == "cross":
        log["event_id"] = "cbb:espn:888"
    if case == "missing":
        row.pop("research_log")
    if case == "future":
        log["games"][0][1] = row["offer"]["start"]
        item["rec"] = adapter._bare_record(row, "cfb")
    if case == "conflict":
        row["link"] = {"player_id":"cfb:espn:999"}
    if case == "ambiguous":
        other = deepcopy(item)
        other["row"]["research_log"]["player_id"] = "cfb:espn:712"
        snap["index"][2] = other
    if case == "unbound":
        row["quote"]["missing_reason"] = "identity_not_bound"
    if case == "refresh":
        log["history_at"] = row["quote"]["observed_at"]
    assert not photos.sources("cfb", snap)


def _item(provider, canonical=None):
    sport, platform, _ = provider.split(":")
    row = {"offer": {"sport": sport, "platform": platform, "player_id": provider}}
    if canonical:
        row["link"] = {"player_id": canonical}
    return {"rec": {"player": {"id": canonical or provider}}, "row": row}


def _first_page_photo(monkeypatch, sport, rec, snap):
    """Exercise a cold start with only the unjoined player visible."""
    with monkeypatch.context() as patch:
        patch.setenv("SCOUT_FACES_FIRST", "1")
        def forbidden(*_args, **_kwargs):
            pytest.fail("first page must only read an existing verified portrait")
        for name in ("register", "start_warmer", "enqueue"):
            patch.setattr(cache, name, forbidden)
        patch.setattr(profiles, "lookup", forbidden)
        page = img_index.first(None, sport, [rec], snap)
        assert not page.get("n")
        return page.get("p", {}).get(rec["player"]["id"], [""])[0]


@pytest.mark.parametrize("sport,platform", [("cfb","prizepicks"), ("cbb","underdog"), ("nhl","underdog")])
def test_ready_roster_photo_survives_an_agreeing_linked_sibling(monkeypatch, sport, platform):
    item = _research_item(sport, platform)
    pid = item["row"]["offer"]["player_id"]
    log = item["row"]["research_log"]
    official = log["player_id"]
    linked = _item(pid, official)
    linked["row"]["link"]["event_id"] = log["event_id"]
    url = ("https://assets.nhle.com/mugs/nhl/20262027/ANA/711.png" if sport == "nhl"
           else cache.espn_headshot(photos.ESPN[sport], 711))
    records = [item["rec"], linked["rec"]]
    snap = {"index": {1: item, 2: linked}, "images": {official:url}}
    monkeypatch.setattr(img_index, "_records", lambda *args: (b"body", records, snap))
    def local():
        ready = json.loads(img_index.build(None, sport)[1])["p"]
        assert _first_page_photo(monkeypatch, sport, item["rec"], snap) == ready.get(pid, [""])[0]
        return ready
    assert not local()
    key = ("p", sport, photos.SPORTS[sport]+"711")
    assert cache.fetch_one(key, get=lambda _url: png()) == "stored"
    p = local()
    assert p[pid][0] == p[official][0] and p[pid][0].startswith("/img/p/")
    assert set(cache._SRC) == {key}
    # A second athlete, different event, an old log or a book photo
    # alone is never proof, even when the other photo is already cached.
    snap["index"][3] = _item(pid, official[:-1]+"2")
    assert pid not in local()
    snap["index"].pop(3)
    linked["row"]["link"]["event_id"] = log["event_id"]+"1"
    assert pid not in local()
    linked["row"]["link"]["event_id"] = log["event_id"]
    snap["images"][official] = PP
    assert pid not in local()
    snap["images"][official] = url
    item["row"]["quote"]["fresh"] = False
    assert pid not in local()


@pytest.mark.parametrize("sport,platform", [("cfb","prizepicks"), ("cbb","underdog")])
def test_fresh_quote_sibling_needs_current_app_player_fixture_and_one_verified_join(monkeypatch, sport, platform):
    from copy import deepcopy
    from sports.new_sports import member
    from sports.tests import test_new_sports_member_1211 as M
    M.clock()
    number = "413" if platform == "prizepicks" else "30a1b7b6-21cf-4b14-b031-7267aca6bf34"
    provider = f"{sport}:{platform}:{number}"
    official = f"{sport}:espn:711"
    raw = M.offer(sport, platform=platform, player_id=provider, event_id=f"{sport}:{platform}:104")
    pending = member._bare_row(sport, "a", raw, M.NOW, pending=True)
    linked = {"offer":dict(pending["offer"],offer_id="q2",revision="rev2",stat="other"),
              "identity":{"event_id":f"{sport}:espn:888","player_id":official,"proof_sha256":"a"*64},
              "forecast":{"id":"fc"}, "join":{"quote_fresh":True,"offer_revision":"rev2","forecast_receipt_id":"fc"}}
    fresh = {"row":pending, "rec":adapter._bare_record(pending, sport)}
    done = {"row":linked, "rec":{"player":{"id":official}}}
    url = cache.espn_headshot(photos.ESPN[sport], 711)
    snap = {"index":{1:fresh,2:done},"images":{official:url}}
    baseline = deepcopy(snap)
    monkeypatch.setattr(img_index, "_records", lambda *args: (b"body",[fresh["rec"],done["rec"]],snap))
    def local():
        ready = json.loads(img_index.build(None, sport)[1])["p"]
        assert _first_page_photo(monkeypatch, sport, fresh["rec"], snap) == ready.get(provider, [""])[0]
        return ready
    assert not local()
    key = ("p",sport,"espn711")
    assert cache.fetch_one(key,get=lambda _:png()) == "stored"
    assert local()[provider][0] == local()[official][0]
    assert set(cache._SRC) == {key} and baseline == snap
    for field in ("player_id","event_id","player","role","team","opponent","start","platform"):
        with monkeypatch.context() as patch:
            patch.setitem(linked["offer"], field, "different")
            assert provider not in local()
    for obj, field, bad in [(pending["quote"],"fresh",False),(pending["quote"],"missing_reason","identity_not_bound"),
                            (linked["identity"],"proof_sha256",""),(linked["join"],"quote_fresh",False),
                            (linked["join"],"offer_revision","old"),(snap["images"],official,PP),
                            (linked,"inferred_roster",True),(pending,"research_log",{"history_at":"old"})]:
        with monkeypatch.context() as patch:
            patch.setitem(obj, field, bad)
            assert provider not in local()
    snap["index"][3] = _item(provider, f"{sport}:espn:712")
    assert provider not in local()


def test_no_cross_player_art_or_placeholder_even_on_unjoined_offers():
    u = "cbb:underdog:f59c7877-3b8c-4f5c-8953-01eda822391a"
    a, b = "cbb:prizepicks:12", "cbb:prizepicks:34"
    snap = {"images": {u: UD, a: PP, b: PP + "?version=2"}, "index": {k: _item(k) for k in (a, b, u)}}
    found = photos.sources("cbb", snap)
    assert photos.candidates("cbb", u, found)[1] == [UD]
    assert photos.candidates("cbb", a, found) == (None, None)
    snap["images"][b] = "https://static.prizepicks.com/images/players/placeholder.png"
    found = photos.sources("cbb", snap)
    assert photos.candidates("cbb", b, found) == (None, None)
    assert photos.candidates("cbb", a, found)[1] == [PP]
    snap["index"] = {1: _item(a, "cbb:espn:1"), 2: _item(a, "cbb:espn:2")}
    assert not photos.sources("cbb", snap)
    for pid in ("cbb:espn:../1", "cbb:espn:0", "cfb:espn:1", "cbb:nhl:1"):
        assert photos.candidates("cbb", pid, found) == (None, None)


def test_vlr_profile_uses_verified_identity_for_unaccented_provider_names():
    page = VAL_PAGE.replace("/7458/moose", "/5565/ros").replace('alt="moose"', 'alt="Rosé"')
    assert profiles.extract("valorant", "5565", "Rosé", page) == VLR
    assert profiles.extract("valorant", "5565", "Rose", page) == VLR
    assert profiles.extract("valorant", "5565", "ROSE", page.replace("Rosé", "Rose\u0301")) == VLR
    assert profiles.extract("valorant", "5555", "Rose", page) is None
    assert profiles.extract("valorant", "5565", "R0se", page) is None
    assert profiles.extract("valorant", "5565", "Rosè", page) is None
    assert profiles.extract("valorant", "5565", "Rose", page.replace("Rosé", "R.o.s.e")) is None
    assert profiles.extract("valorant", "5565", "Rose", page.replace("Rosé", "Rоse")) is None  # Cyrillic o
    assert profiles.extract("valorant", "5565", "Rose", page.replace(VLR, "https://www.vlr.gg/img/vlr/card.png")) is None
    assert profiles.extract("valorant", "5565", "Rose", page.replace("img/66193fcfde2a8.png\" alt", "img/ff4913ffde2a9.png\" alt")) is None


def test_only_exact_profile_photos_and_throttled_misses(monkeypatch):
    assert not profiles.extract("valorant", "11", "moose", VAL_PAGE)
    assert not profiles.extract("valorant", "7458", "other", VAL_PAGE)
    assert not profiles.extract("valorant", "7458", "moose", VAL_PAGE.replace("66193fcfde2a8.png", "base/ph/sil.png"))
    assert not profiles.extract("cod", "10", "CleanX", COD_PAGE)
    assert not profiles.extract("cod", "9", "other", COD_PAGE)
    assert not profiles.extract("cod", "9", "CleanX", COD_PAGE.replace("headshot", "other"))
    assert not profiles.extract("cod", "9", "CleanX", COD_PAGE.replace("CleanX.webp", "default.webp"))
    assert not profiles.extract("cod", "9", "CleanX", COD_PAGE.split("headshot")[0])
    assert profiles.run_due in cache.STEPS
    clock = [time.monotonic()]
    monkeypatch.setattr(profiles, "time", type("Clock", (), {"monotonic": lambda: clock[0]}))
    calls = []
    monkeypatch.setattr(profiles, "_read", lambda url, limit: calls.append(url) or "")
    monkeypatch.setattr(profiles, "QUEUE_LIMIT", 2)
    for pid in ("9", "9", "10", "11"):
        photos.candidates("cod", "cod:breakingpoint:" + pid, {}, "CleanX")
    assert not calls and len(profiles._WANT) == 2
    profiles.run_due()
    profiles.run_due()
    assert calls == ["https://breakingpoint.gg/players/9/CleanX"]
    clock[0] += profiles.GAP_S + 1
    profiles.run_due()
    photos.candidates("cod", "cod:breakingpoint:9", {}, "CleanX")
    assert len(calls) == 2 and not profiles._WANT


@pytest.mark.parametrize("sport,folder,sport_id", [("cod", "esports", "ESPORTS"), ("valorant", "val", "VAL")])
def test_exact_underdog_esports_source_folder_survives_both_services(tmp_path, sport, folder, sport_id):
    from sports.new_sports import player_images
    uid = "f59c7877-3b8c-4f5c-8953-01eda822391a"
    provider = f"{sport}:underdog:{uid}"
    url = f"https://assets.underdogfantasy.com/player-images/{folder}/20261108_22-{uid}.png"
    player = {"id": uid, "sport_id": sport_id, "first_name": "CoD:", "image_url": url}
    player_images.remember(tmp_path, sport, "underdog", {"players": [player]})
    item = _item(provider)
    images = player_images.for_board(tmp_path, sport, [item["row"]])
    found = photos.sources(sport, {"images": images, "index": {1: item}})
    assert photos.candidates(sport, provider, found)[1] == [url]
    images[provider] = url.replace(f"/{folder}/", "/nba/")
    assert not photos.sources(sport, {"images": images, "index": {1: item}})


def test_unsupported_roster_image_falls_back_to_exact_book_without_losing_it(tmp_path):
    from sports.new_sports import player_images, offers
    sport = "nhl"
    canonical = "nhl:nhl:987"
    provider = "nhl:prizepicks:1432"
    roster = "https://assets.nhle.com/mugs/nhl/20252026/SJS/987.png"
    player_images.remember(tmp_path, sport, "roster", {"forwards": [{"id": 987, "headshot": roster}]})
    pp = {"type": "new_player", "id": "1432", "attributes": {"league_id": offers.PP_LEAGUES[sport], "image_url": PP}}
    player_images.remember(tmp_path, sport, "prizepicks", {"included": [pp]})
    item = _item(provider, canonical)
    images = player_images.for_board(tmp_path, sport, [item["row"]])
    found = photos.sources(sport, {"images": images, "index": {1: item}})
    key, urls = photos.candidates(sport, canonical, found)
    assert urls[:2] == [roster, PP]
    cache.register(key, urls)

    def fake_get(url):
        if url == PP:
            return png()
        raise cache.Refused()

    assert cache.fetch_one(key, get=fake_get) == "stored"
