"""seo-1210: the site icons (favicon.ico, apple-touch-icon, the web-manifest / JSON-LD logo PNGs) drawn from the landing's own
brand mark - the "1T" tile in the nav and footer (web/v3/landing-story.css .mark: #2BB3E0 fill, #05121A ink, weight 600, small
rounded corners). The letters are set in the repo's own Inter (web/v3/font, SIL OFL). No new art: run once, commit the files.

    python scripts/seo_icons.py            # writes web/seo/*.png + web/seo/favicon.ico
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "seo"
FILL, INK = (43, 179, 224, 255), (5, 18, 26, 255)
FONT = ROOT / "web" / "v3" / "font" / "inter-latin.woff2"


def tile(size, radius=0.125, bleed=False):
    """The mark at `size` px (drawn 4x, then downsampled). bleed=True: square, no transparent corners (iOS rounds them itself)."""
    s = size * 4
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if bleed:
        d.rectangle((0, 0, s, s), fill=FILL)
    else:
        d.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * radius), fill=FILL)
    f = ImageFont.truetype(str(FONT), int(s * 0.46))
    f.set_variation_by_name("SemiBold")
    box = d.textbbox((0, 0), "1T", font=f)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((s - w) / 2 - box[0], (s - h) / 2 - box[1]), "1T", font=f, fill=INK)
    return im.resize((size, size), Image.LANCZOS)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    tile(180, bleed=True).convert("RGB").save(OUT / "apple-touch-icon.png", optimize=True)
    for n in (192, 512):
        tile(n).save(OUT / f"icon-{n}.png", optimize=True)
    # each size drawn at its own size (a 16 px tile downsampled from 48 px blurs the letters)
    tile(48).save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)], append_images=[tile(16), tile(32)])


if __name__ == "__main__":
    main()
