"""Member headshots use opaque IDs and the same provider reads. No offer or identity field changes."""
import json

import pytest

from sports import pp_slate, ud_slate
from sports.new_sports import member, offers, player_images as images, quotes
from sports.tests import test_combined_slate_1213 as slate, test_new_sports_member_1211 as fixtures


PP = "https://static.prizepicks.com/images/players/"


def pp(pid, url, sport="cbb", **extra):
    return {"type": "new_player", "id": pid,
            "attributes": {"image_url": url, "league_id": offers.PP_LEAGUES[sport], **extra}}


def row(pid, identity=None, sport="cbb", platform="prizepicks"):
    offer = {"player_id": f"{sport}:{platform}:{pid}", "sport": sport, "platform": platform}
    return {"offer": offer, **({"identity": {"player_id": identity}} if identity else {})}


@pytest.mark.parametrize("sport", list(offers.PP_LEAGUES))
def test_one_exact_player_per_provider_and_canonical_id(tmp_path, sport):
    url = PP + "sample.webp"
    images.remember(tmp_path, sport, "prizepicks", {"included": [pp("42", url, sport), pp("43", PP + "other.png", sport)]})
    canonical = f"{sport}:{images.SOURCES[sport]}:71"
    group = [row("42", canonical, sport), row("91", canonical, sport, "underdog"), row("41", None, sport)]
    assert images.for_board(tmp_path, sport, group) == {
        f"{sport}:prizepicks:42": url, canonical: url, f"{sport}:underdog:91": url}
    group.append(row("42", f"{sport}:{images.SOURCES[sport]}:72", sport))
    assert images.for_board(tmp_path, sport, group) == {}


def test_shared_manual_team_and_bad_art_rejected_and_stale_art_removed(tmp_path):
    good = PP + "individual.png"
    images.remember(tmp_path, "cbb", "prizepicks", {"included": [pp(1, good)]})
    rows = [row(n) for n in range(16)]
    assert images.for_board(tmp_path, "cbb", rows) == {"cbb:prizepicks:1": good}
    rejected = [pp(1, good), pp(2, good), pp(3, PP + "placeholder.png"), pp(4, PP + "jersey.png"),
                pp(5, PP + "cbb.png", combo=True), pp(6, PP + "other.png", sport="cfb"),
                pp(7, "https://static.prizepicks.com/images/manual/SomeTeam.png", name="Jane Doe"),
                pp(8, "https://static.prizepicks.com@other.example/images/players/8.png"),
                pp(9, PP + "../teams/9.png"), pp(10, "http://static.prizepicks.com/images/players/10.png"),
                pp(11, PP + "eleven.png?redirect=x"), pp(12, PP + "one.png"), pp(12, PP + "two.png")]
    images.remember(tmp_path, "cbb", "prizepicks", {"included": rejected})
    assert images.for_board(tmp_path, "cbb", rows) == {}
    for name, sport, source in [("pp_cod", "cod", "prizepicks"), ("pp_valorant", "valorant", "prizepicks"),
                                ("ud_val", "valorant", "underdog")]:
        body = json.loads((slate.FIX / (name + ".json")).read_text())
        images.remember(tmp_path, sport, source, body)
        assert not images._read(images._path(tmp_path, source))


def test_real_nhl_roster_requires_matching_official_id(tmp_path):
    body = json.loads((slate.FIX / "nhl_roster_sjs.json").read_text())
    player = body["forwards"][0]
    canonical = f"nhl:nhl:{player['id']}"
    images.remember(tmp_path, "nhl", "roster", body)
    linked = row(11, sport="nhl")
    linked["link"] = {"player_id": canonical}
    assert images.for_board(tmp_path, "nhl", [linked]) == {
        "nhl:prizepicks:11": player["headshot"], canonical: player["headshot"]}
    images.remember(tmp_path, "nhl", "roster", {"goalies": [{"id": 12, "headshot": player["headshot"]}]})
    assert images.for_board(tmp_path, "nhl", [row(12, "nhl:nhl:12", "nhl")]) == {}


@pytest.mark.parametrize("sport,name,filename", [
    ("nhl", "Jonathan Lekkerimäki", "Jonathan_Lekkerimaki.png"),
    ("cfb", "Cam'ron Lacy", "Cam'ron Lacy.png"),
])
def test_manual_player_veto_preserves_latin_letters_and_exact_player_id(tmp_path, sport, name, filename):
    url = "https://static.prizepicks.com/images/manual/" + filename
    player = pp("101", url, sport, name=name)
    rows = [row(101, sport=sport), row(102, sport=sport)]
    images.remember(tmp_path, sport, "prizepicks", {"included": [player]})
    assert images.for_board(tmp_path, sport, rows) == {f"{sport}:prizepicks:101": url}
    images.remember(tmp_path, sport, "prizepicks", {"included": [player, pp(102, url, sport, name="Someone Else")]})
    assert images.for_board(tmp_path, sport, rows) == {}
    for bad in ("Another_Team.png", "../bad.png", "bad%20name.png", filename + "?redirect=a"):
        images.remember(tmp_path, sport, "prizepicks", {"included": [pp(101, url.replace(filename, bad), sport, name=name)]})
        assert images.for_board(tmp_path, sport, rows) == {}


def test_sidecar_refresh_updates_cached_member_response_only(tmp_path):
    fixtures.clock()
    offer = fixtures.offer("cbb", player_id="cbb:prizepicks:81")
    fixtures.offers_file(tmp_path, "cbb", [offer])
    fixtures.put(tmp_path, fixtures.receipt(offer))
    env = fixtures.on("cbb")
    member.run(tmp_path, env=env, sports=["cbb"])
    old = json.loads(member.board(tmp_path, "cbb", env)[1])
    assert "images" not in old
    directory = tmp_path / "cbb"
    snapshot = (directory / member.SNAPSHOT_NAME).read_bytes()
    url = PP + "eighty-one.png"
    images.remember(directory, "cbb", "prizepicks", {"included": [pp(81, url), pp(82, PP + "other.png")]})
    cur = json.loads(member.board(tmp_path, "cbb", env)[1])
    canonical = old["rows"][0]["identity"]["player_id"]
    assert cur.pop("images") == {"cbb:prizepicks:81": url, canonical: url}
    assert cur == old
    assert (directory / member.SNAPSHOT_NAME).read_bytes() == snapshot
    (directory / "images-prizepicks.json").write_text("{")
    assert json.loads(member.board(tmp_path, "cbb", env)[1]) == old


@pytest.mark.parametrize("platform,sport,provider,source", [
    ("prizepicks", "nhl", pp_slate, slate.prize), ("underdog", "cbb", ud_slate, slate.dog)])
def test_combined_collector_reuses_one_provider_answer(tmp_path, monkeypatch, platform, sport, provider, source):
    calls = []

    def reader(path):
        calls.append(path)
        return provider.save_stream(path, slate.chunks(source()), slate.NOW)

    monkeypatch.setattr(quotes, "record_quote_history", lambda *a, **kw: {"state": "ok"})
    result = quotes.combined(tmp_path, platform=platform, reader=reader, clock=lambda: slate.NOW + 4)
    assert result["status"] == "captured" and len(calls) == 1
    directory = tmp_path / sport
    target = "offers.json" if platform == "prizepicks" else "underdog-offers.json"
    board = json.loads((directory / target).read_text())
    found = images.for_board(directory, sport, [{"offer": o} for o in board["offers"]])
    assert found and set(found) <= {o["player_id"] for o in board["offers"]}
    assert "image" not in json.dumps(board)


def test_fallback_collector_revisions_unchanged(tmp_path, monkeypatch):
    body = json.loads((slate.FIX / "pp_cbb.json").read_text())
    monkeypatch.setattr(quotes, "record_quote_history", lambda *a, **kw: {"state": "ok"})
    result = quotes.tick(tmp_path, now=slate.NOW, reader=lambda sport: body)
    assert result["status"] == "captured" and result["sport"] == "cbb"
    directory = tmp_path / "cbb"
    assert images._read(images._path(directory, "prizepicks"))
    board = json.loads((directory / "offers.json").read_text())
    assert board["offers"] == offers.prizepicks(body, "cbb", board["built_at"])["offers"]
