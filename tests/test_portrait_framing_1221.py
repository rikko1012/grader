"""No network. Landmarks stand in for the crown, eyes and chin on a transparent cutout."""

import io
import os

import pytest
from PIL import Image, ImageDraw

import img_cache as ic
from tests.test_img_cache import cache  # noqa: F401


def landmarks(w, h):
    im = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(im)
    for position, color in [(0.10, "red"), (0.45, "lime"), (0.87, "blue")]:
        y = int(h * position)
        draw.rectangle((w * .42, y - h * .04, w * .58, y + h * .04), fill=color)
    stream = io.BytesIO()
    im.save(stream, "PNG")
    return stream.getvalue()


def visible(encoded, size=40):
    # Both the board and detail use a circular mask on a square thumbnail.
    disc = Image.open(io.BytesIO(encoded)).convert("RGBA")
    assert disc.size == (160, 160)
    disc = disc.resize((size, size))
    return tuple(disc.getpixel((size // 2, int(size * y)))[i] > 160
                 for i, y in enumerate((.10, .45, .87)))


@pytest.mark.parametrize("dims", [(300, 436), (128, 160), (60, 78), (384, 384), (600, 436)])
@pytest.mark.parametrize("size", [40, 56])
def test_single_portraits_keep_full_vertical_extent(cache, dims, size):
    key = ("p", "soccer", "pp17")
    assert ic.register(key, ["https://static.prizepicks.com/images/players/soccer/17.webp"])
    assert ic.fetch_one(key, lambda _: landmarks(*dims)) == "stored"
    assert visible(ic.read(key)[0], size) == (True, True, True)


def test_framing_uses_actual_winning_source_not_the_first_registered_url(cache):
    key = ("p", "nba", "17")
    espn = ic.espn_headshot("nba", 17)
    pp = "https://static.prizepicks.com/images/players/nba/17.webp"
    raw = landmarks(600, 436)
    assert ic.register(key, [espn, pp])
    assert ic.fetch_one(key, lambda _: raw) == "stored"
    cutout = Image.open(io.BytesIO(ic.read(key)[0])).convert("RGBA")
    assert cutout.getpixel((80, 90))[1] > 160  # eyes at 45% / 0.8 as in existing wide ESPN framing

    def only_pp(url):
        if url == espn:
            raise ic.Refused("404")
        return raw

    assert ic.fetch_one(key, only_pp) == "stored"
    assert visible(ic.read(key)[0]) == (True, True, True)
    assert visible(ic.encode(landmarks(300, 436), "p", wide_cutout=True)) == (True, True, True)


def test_existing_soccer_portrait_stays_visible_until_paced_refresh(cache, monkeypatch):
    cutoff = ic.SOCCER_FRAMING_S
    monkeypatch.setattr(ic.time, "time", lambda: cutoff + 60)
    legacy = ic.encode(landmarks(160, 160), "p")
    player = ("p", "soccer", "e17")
    for key in (player, ("t", "soccer", "17"), ("p", "soccer", "duo17"), ("p", "nba", "17")):
        p = ic.path_of(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(legacy)
        os.utime(p, (cutoff - 20, cutoff - 20))
        assert ic.register(key, [ic.espn_headshot(key[1], 17)])
    assert ic._next() == player and ic._next() is None
    previous = ic.ready(player)[0]
    assert ic.fetch_one(player, lambda _: b"not an image") == "miss"
    assert ic.read(player)[0] == legacy
    assert ic.register(player, [ic.espn_headshot("soccer", 17)])
    assert ic._next() is None  # respects negative cache
    monkeypatch.setattr(ic.time, "time", lambda: cutoff + ic.MISS_S + 120)
    assert ic.register(player, [ic.espn_headshot("soccer", 17)])
    assert ic._next() == player
    assert ic.fetch_one(player, lambda _: landmarks(300, 436)) == "stored"
    assert ic.ready(player)[0] != previous
    os.utime(ic.path_of(player), (cutoff + ic.MISS_S + 120,) * 2)
    ic.reset()
    assert ic.register(player, [ic.espn_headshot("soccer", 17)])
    assert ic._next() is None
