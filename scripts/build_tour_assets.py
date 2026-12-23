"""Rebuild the small files the product tour (/tour) carries inside its own page: python scripts/build_tour_assets.py

- web/tour/font-head.woff2 and font-body.woff2: the member app's own two faces (web/v3/font Manrope and Inter, Open Font License),
  cut down to the letters the tour can print and the weights it uses. Names, app names and prices are plain Latin.
- web/tour/logos.webp: one row of the app and sportsbook logos of web/book-logos, 96 px each, in the order of ORDER.
  tour_v2.LOGOS reads that order, so a new logo is added at the END and the file rebuilt.
Inside the page they need no request of their own: the first picture on screen is the finished one.
"""
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "web" / "tour"
FONTS = {"font-head.woff2": ("manrope-latin.woff2", 600, 800), "font-body.woff2": ("inter-latin.woff2", 400, 700)}
LETTERS = "".join(map(chr, range(0x20, 0x7F))) + "\u00a0\u00b7\u00d7\u00e9\u2013\u2014\u2018\u2019\u201c\u201d\u2022\u2026\u2212"
ORDER = ("prizepicks", "underdog", "sleeper", "splash", "hotstreak", "draftkings", "unibet_au", "fanduel", "betrivers",
         "hardrockbet", "thunderpick", "kalshi", "polymarket", "novig", "betmgm", "caesars", "fanatics", "bet365", "thescore", "dabble")
SIZE = 96


def fonts():
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer
    for name, (src, low, high) in FONTS.items():
        font = TTFont(ROOT / "web" / "v3" / "font" / src)
        opt = subset.Options(layout_features=["kern", "liga", "tnum", "calt", "ccmp", "mark", "mkmk"], hinting=False,
                             name_IDs=["*"], notdef_outline=True)
        cut = subset.Subsetter(opt)
        cut.populate(text=LETTERS)
        cut.subset(font)
        font = instancer.instantiateVariableFont(font, {"wght": (low, high)})
        font.flavor = "woff2"
        font.save(OUT / name)
        print(name, (OUT / name).stat().st_size)


def logos():
    from PIL import Image
    files = {p.stem: p for p in (ROOT / "web" / "book-logos").iterdir()}
    row = Image.new("RGBA", (SIZE * len(ORDER), SIZE), (0, 0, 0, 0))
    for i, key in enumerate(ORDER):
        im = Image.open(files[key]).convert("RGBA")
        side = max(im.size)
        square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        square.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
        row.paste(square.resize((SIZE, SIZE), Image.LANCZOS), (i * SIZE, 0))
    buf = io.BytesIO()
    row.save(buf, "WEBP", quality=86, method=6, alpha_quality=90)
    (OUT / "logos.webp").write_bytes(buf.getvalue())
    print("logos.webp", len(buf.getvalue()), row.size)


if __name__ == "__main__":
    fonts()
    logos()
    sys.exit(0)
