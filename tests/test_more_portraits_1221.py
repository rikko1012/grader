"""Fallback photos share only the exact same player and league."""
import pytest

import img_cache as ic
import img_index as ix

SPORTS = "nba nfl soccer tennis cs2 lol dota cbb cfb nhl wnba mlb valorant cod".split()


@pytest.mark.parametrize("sport", SPORTS)
def test_member_portrait_route(sport):
    assert ic.INDEX_ROUTE.fullmatch(f"/img/index/{sport}.json")
    token = "17" if sport == "cs2" else "pp17"
    assert ic.key_ok("p", sport, token)
    assert ic.ROUTE.fullmatch(f"/img/p/{sport}/{token}.webp")


def test_exact_nfl_candidates():
    own = "nfl:player:espn:123"
    pp = "nfl:prizepicks:123"
    ud = "nfl:underdog:123"
    one = "https://static.prizepicks.com/images/players/123.png"
    two = "https://assets.underdogfantasy.com/player-images/nfl/123.png"
    meta = {own: [two, one], pp: [one], ud: [two]}
    def paths(pid):
        return ix._candidates("nfl", {"player": {"id": pid}}, meta)[0]
    assert paths(own) == (("p", "nfl", "123"), [ic.espn_headshot("nfl", 123), two, one])
    assert paths(pp)[0] != paths(ud)[0]
    assert paths(pp)[1] == [one]
    assert paths(ud)[1] == [two]
    for missing in ("nfl:prizepicks:124", "nba:prizepicks:123", ""):
        assert paths(missing) == (None, None)
    for bad in [None, 1, {}, "text", ["https://assets.underdogfantasy.com/team/logo.png"]]:
        meta[pp] = bad
        assert paths(pp) == (None, None)


def test_player_photo_hosts():
    for url in ("https://owcdn.net/img/66193fcfde2a8.png",
                "https://dfpiiufxcciujugzjvgx.supabase.co/storage/v1/render/image/public/players/2026/m1/CleanX.webp?width=384&quality=85"):
        assert ic.safe_url(url) == url
    for url in ("https://owcdn.net/team/p.png", "https://owcdn.net/img/a.svg",
                "https://dfpiiufxcciujugzjvgx.supabase.co/storage/v1/object/public/teams/logo.png",
                "https://static.prizepicks.com:bad/p.png"):
        assert ic.safe_url(url) is None


def test_nfl_only_same_league_athlete_headshot_for_unresolved_listing():
    listed = "nfl:underdog:123"
    canonical = "nfl:player:espn:451"
    url = ic.espn_headshot("nfl", "712")
    def candidates(pid, link):
        return ix._candidates("nfl", {"player": {"id": pid}}, {pid: [link]})[0]
    assert candidates(listed, url)[1] == [url]
    assert candidates(listed, ic.espn_headshot("nba", "712")) == (None, None)
    assert candidates(listed, url + "?other") == (None, None)
    assert candidates(canonical, url)[1] == [ic.espn_headshot("nfl", "451")]
