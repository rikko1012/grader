"""Offline contract for the existing collector's match-page JSON and Dota aliases."""
import gzip
import json
from unittest.mock import MagicMock

import dota_history as dh
import img_cache as ic
import img_dota as dl
import img_esports
import img_index as ix
import workspace_dota as wd
from tests.test_img_cache import cache, png  # noqa: F401

URL = "https://dltv.org/uploads/players/" + "X" * 32 + ".png.webp"


def owner(pid=7, sid=123, url=URL):
    return {"series_id": sid, "player_id": pid, "player": {"id": pid, "image": url}}


def page(*players, sid=123):
    body = {"series_item": {"id": sid, "series_players": players}}
    return gzip.compress(b'<script type="application/json" data-js-module="match-page" data-js-module-done="">'
                         + json.dumps(body).encode() + b"</script>")


def test_archive_parser_accepts_only_exact_id_pairs():
    assert dl.extract(123, page(owner())) == {"7": URL}
    assert dl.extract(123, page(owner(url=URL[:-5]))) == {"7": URL[:-5]}
    for invalid in (page(owner(), sid=124), page(owner(sid=124)), page(owner(), owner()),
                    page(dict(owner(), player_id=8)), page(owner(True)), page(owner(0)),
                    page(owner(url="https://dltv.org/images/desktop/empty/team.svg")),
                    page(), page(owner()) * 2, b"bad", gzip.compress(b" " * (dl.MAX_HTML + 1)),
                    page(owner()) + bytes(dl.MAX_GZ)):
        assert not dl.extract(123, invalid)


def test_dltv_host_and_key_binding(cache):
    key = ic.dltv_key("7", URL)
    assert ic.safe_url(URL) == URL
    assert ic.register(key, [URL])
    for bad in (URL.replace("https", "http"), URL + "?v=1", URL + "#1", URL.replace("players", "teams"),
                URL.replace("org", "org:443"), URL.replace("X", "."), URL.replace("X", "%58"),
                URL.replace("org", "org.evil.invalid"), URL.replace("https://", "https://user@")):
        assert ic.safe_url(bad) is None
    assert not ic.register(key, [URL.replace("X", "Y")])
    assert not ic.register(key, ["https://static.prizepicks.com/images/players/dota/a.png"])
    for other in (("p", "dota", "pp7"), ("p", "lol", key[2]), ("p", "nba", "7"), ("t", "dota", key[2])):
        assert not ic.register(other, [URL])


def test_underdog_only_verified_alias_reaches_member_index_without_db_in_request(cache, monkeypatch):
    monkeypatch.setattr(wd._TL, "psrc", {}, raising=False)
    monkeypatch.setattr(wd._TL, "portrait_sources", {}, raising=False)
    monkeypatch.setattr(dh, "card_data_enabled", lambda: True)
    entry = {"id": 7, "rows": [(123, 1), (123, 2)]}
    row = {"sport": "dota", "player": {"id": "ud-a", "source_id": "7", "name": "Foo"},
           "offer": {"platform": "underdog", "offer_id": "offer"}}
    snap = {"index": {("underdog", "offer"): row}, "player_src": wd._psrc(),
            "portrait_sources": wd._TL.portrait_sources}
    monkeypatch.setattr(ix, "_records", lambda *_: (b"unchanged", [row], snap))
    reads = []
    monkeypatch.setattr(dl, "_read_archive", lambda sid: reads.append(sid) or page(owner()))
    wd._player_src([row], {"foo": entry})
    assert ix.build(None, "dota")[1] == ix.EMPTY
    dl.run_due()
    assert not reads  # a unique nickname is insufficient
    wd._player_src([row], {dh.alias_key(("underdog", "a")): entry})
    assert ix.build(None, "dota")[1] == ix.EMPTY
    assert not reads  # a member request cannot read the archive
    assert dl.run_due in ic.STEPS
    dl.run_due()
    assert reads == [123]
    key = ic.dltv_key("7", URL)
    assert ic.fetch_one(key, get=lambda u: png() if u == URL else None) == "stored"
    body, index = ix.build(None, "dota")
    assert body == b"unchanged" and b"dltv.org" not in index
    path = json.loads(index)["p"]["ud-a"][0].split("?")[0]
    assert path == ic.url_path(key) and ic.answer(path)[0] == 200
    snap["portrait_sources"]["verified"].clear()
    assert ix.build(None, "dota")[1] == ix.EMPTY


def test_shared_across_pages_and_malformed_history_refused(cache, monkeypatch):
    def lookup(pid, sid):
        return dl.lookup(str(pid), {"p": {"id": pid, "rows": [(sid, 1)]}})
    pages = {123: page(owner()), 124: page(owner(8, 124, URL[:-5]), sid=124)}
    monkeypatch.setattr(dl, "_read_archive", pages.get)
    assert not lookup(7, 123)
    dl.run_due()
    assert lookup(7, 123) and not lookup(8, 124)
    monkeypatch.setattr(dl, "_NEXT", 0)
    dl.run_due()
    assert not lookup(7, 123) and not lookup(8, 124)
    assert not dl.lookup("8", {"p": {"id": 7, "rows": [(123,)]}})
    assert not dl.lookup("7", {"p": {"id": 7, "rows": None}})


def test_unavailable_pp_asset_only_falls_back_after_exact_proof(cache, monkeypatch):
    url = "https://static.prizepicks.com/images/players/dota/a.png"
    row = {"sport": "dota", "offer": {"platform": "prizepicks", "offer_id": "o"},
           "player": {"id": "pp-1", "source_id": "7"}}
    ixkey = ("prizepicks", "o")
    snap = {"index": {ixkey: row}, "player_src": {ixkey: {"p": {"id": 7, "rows": [(123,)]}}},
            "portrait_sources": {"verified": {"pp-1": "7"}, "pp": [("1", url, True)]}}
    monkeypatch.setattr(dl, "_read_archive", lambda sid: page(owner()))
    ppkey, urls = img_esports.candidates("dota", snap, [row])["pp-1"]
    assert not dl._WANT and ic.register(ppkey, urls)
    def refused(_):
        raise ic.Refused("404")
    assert ic.fetch_one(ppkey, get=refused) == "miss"
    assert img_esports.candidates("dota", snap, [row])["pp-1"][0] == ppkey
    dl.run_due()
    assert img_esports.candidates("dota", snap, [row])["pp-1"] == (ic.dltv_key("7", URL), [URL])
    snap["portrait_sources"]["verified"].clear()
    assert img_esports.candidates("dota", snap, [row])["pp-1"][0] == ppkey


def test_bounded_read_and_failure_cooldown(cache, monkeypatch):
    conn = MagicMock()
    reader = MagicMock(return_value=conn)
    monkeypatch.setattr(dh, "_connect_ro", reader)
    monkeypatch.setenv("DOTA_READ_DSN", "test-only")
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = [(memoryview(page(owner())),)]
    assert dl.extract(123, dl._read_archive(123)) == {"7": URL}
    sql, params = cur.execute.call_args.args
    assert "octet_length(html_gz)" in sql and params == (123, dl.MAX_GZ) and "LIMIT 1" in sql
    conn.close.assert_called_once()
    reader.side_effect = RuntimeError("offline")
    assert not dl.lookup("7", {"p": {"id": 7, "rows": [(123,)]}})
    dl.run_due()
    dl.run_due()
    assert reader.call_count == 2 and not ic._SRC
    monkeypatch.setenv("SCOUT_DOTA_PORTRAITS", "0")
    monkeypatch.setattr(dl, "_NEXT", 0)
    dl.run_due()
    assert reader.call_count == 2
