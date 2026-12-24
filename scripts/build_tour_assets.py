"""Rebuild the small files the product tour (/tour) carries inside its own page: python scripts/build_tour_assets.py

- web/tour/font-head.woff2 and font-body.woff2: the member app's own two faces (web/v3/font Manrope and Inter, Open Font License),
  cut down to the letters the tour can print and the weights it uses. Names, app names and prices are plain Latin.
- web/tour/logos.webp: one row of the app and sportsbook logos of web/book-logos, 96 px each, in the order of ORDER.
  tour_v2.LOGOS reads that order, so a new logo is added at the END and the file rebuilt.
- web/tour/door-face.webp and door-mark.webp: the first face of the iPhone app's opening screen (cut from the tour's own strip of
  faces) and our icon at the size its sign-in screen shows it.
- only with a folder, python scripts/build_tour_assets.py <folder>: the saved boards of the sports in BOARDS (web/tour/day.json "boards")
  and their players' pictures at the end of the strip web/iphone/tour-faces-*.webp. The folder holds what the member app answered:
  board_<sport>.json (/api/upgrade/board?sport=, with "_read", the time it was read) and face_<sport>_<Name>.webp (our own /img pictures).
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
FACE = 112
BOARD_DAY = "2026-12-23"                                    # the US date the boards below were read on (04:43 UTC of the 24th)
# (player, stat on the board, app, side): picked to show both sides and the range of letters, a Lean and a D among them, not the best plays
BOARDS = {
    "nhl": (("Tage Thompson", "Shots On Goal", "prizepicks", "under"), ("Mark Stone", "Assists", "prizepicks", "under"),
            ("Macklin Celebrini", "Assists", "prizepicks", "over"), ("Anton Lundell", "Shots On Goal", "prizepicks", "over"),
            ("Cole Hutson", "Assists", "prizepicks", "under"), ("Sidney Crosby", "Points", "underdog", "over")),
    "soccer": (("Kai Havertz", "Shots", "prizepicks", "under"), ("Harvey Barnes", "Shots", "prizepicks", "over"),
               ("Rio Ngumoha", "Shots", "prizepicks", "under"), ("Calvin Bassey", "Passes Attempted", "prizepicks", "over"),
               ("Florian Wirtz", "Passes Attempted", "prizepicks", "under"), ("Erling Haaland", "Goals", "underdog", "over")),
    "cfb": (("Javion Kinnard", "Rush Attempts", "prizepicks", "under"), ("Devon Dampier", "Pass TDs", "underdog", "over"),
            ("Darian Mensah", "INT", "prizepicks", "under"), ("CJ Carr", "Pass TDs", "prizepicks", "over"),
            ("Nathan Acevedo", "Receiving Yards", "prizepicks", "under"), ("Byrum Brown", "Rush Yards", "underdog", "over")),
    "dota": (("Niku", "Kills", "prizepicks", "under"), ("gotthejuice", "Kills", "prizepicks", "under"),
             ("Ainkrad", "Kills", "prizepicks", "over"), ("Riddys", "Kills", "prizepicks", "under"),
             ("WoE", "Kills", "prizepicks", "over"), ("shigetsu", "Kills", "underdog", "over")),
}
# one prop, two apps' names for it; and the board's label in the tour's own spelling
SAME = {"shots attempted": "shots", "int": "ints thrown"}
WORDS = {"INT": "Interceptions", "Pass TDs": "Pass TDs"}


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


def door():
    import json
    import re
    from PIL import Image
    day = json.loads((OUT / "day.json").read_text(encoding="utf-8"))
    sport, name = re.search(r'DOOR = \(\("(\w+)", "([^"]+)"\)', (ROOT / "tour_v2.py").read_text(encoding="utf-8")).groups()
    strip, n = Image.open(ROOT / "web" / "iphone" / day["strip"]).convert("RGBA"), day["faces"].index(sport + ":" + name)
    strip.crop((n * 112, 0, n * 112 + 112, 112)).save(OUT / "door-face.webp", "WEBP", quality=88, method=6, alpha_quality=90)
    icon = Image.open(ROOT / "web" / "icons" / "icon-512.png").convert("RGBA").resize((192, 192), Image.LANCZOS)
    icon.save(OUT / "door-mark.webp", "WEBP", quality=88, method=6, alpha_quality=90)
    print("door", (OUT / "door-face.webp").stat().st_size, (OUT / "door-mark.webp").stat().st_size)


def saved_row(sport, records, name, stat, app, side):
    """One board row in the shape of web/v3/landing-multi3.json's rows. It must be a line members read a letter on: the prop's standard
    line, its side offered, nothing held. What the board does not hold is left out."""
    key = lambda r: SAME.get(r["market"]["stat_label"].lower(), r["market"]["stat_label"].lower())      # noqa: E731
    mine = [r for r in records if r["player"]["name"] == name and r["market"]["period_label"] in ("Full game", "Full match", "Maps 1-2")]
    row, = [r for r in mine if (r["market"]["stat_label"], r["offer"]["platform"], r["scout"].get("side")) == (stat, app, side)]
    sc, o = row["scout"], row["offer"]
    assert sc["grade"] and sc["units"] > 0 and not sc.get("hold") and not sc.get("std"), name
    assert row["market"]["line_type"] == "standard" and o[side]["offered"] and row["state"]["kind"] == "ok", name
    lines = {}
    for r in [row, *mine]:                                  # its own line first, then the other app's standard line of the same prop
        s, x = r["scout"], r["offer"]
        if key(r) == key(row) and x["platform"] not in lines and not s.get("std") and r["market"]["line_type"] == "standard":
            lines[x["platform"]] = {"app": x["platform"], "label": x["platform_label"], "line": x["line"],
                                    **({"side": s["side"], "p": round(s["p_side"] * 100, 1), "g": s["grade"]} if s.get("grade") else {}),
                                    **({"from": x["moved_from"]} if x.get("moved_from") is not None else {})}
    main = lines[app]
    out = {"sport": sport, "match": row["event"]["label"], "name": name, "team": row["player"]["team"], "opp": row["player"]["opponent"],
           "role": row["player"]["role"], "stat": WORDS.get(stat, stat[0] + stat[1:].lower()),
           "per": "Full game" if row["market"]["period_label"] == "Full match" else row["market"]["period_label"],
           "app": app, "line": main["line"], "side": side, "p": main["p"], "g": main["g"]}
    if sc.get("projection") is not None:
        out["proj"] = round(sc["projection"], 1)
    out["hist"] = {k: {side: t[side], "n": t["n"]} for k in ("l5", "l10", "l20") if (t := row["history"].get(k)) and t.get("n")}
    out["lines"] = sorted(lines.values(), key=lambda x: x["app"] != "prizepicks")
    if not all(o[s].get("offered") for s in ("over", "under")):
        out["only"] = True                                  # the app lists this side alone
    if sc.get("pays_less"):
        out["less"] = True                                  # the side pays less than the app's usual, and the letter counts that
    return out


def boards(folder):
    import hashlib
    import json
    from PIL import Image
    path = OUT / "day.json"
    day = json.loads(path.read_text(encoding="utf-8"))
    n = next((i for i, f in enumerate(day["faces"]) if f.split(":")[0] in BOARDS), len(day["faces"]))       # a second run starts from the same strip
    faces, old = day["faces"][:n], Image.open(ROOT / "web" / "iphone" / day["strip"]).convert("RGBA")
    pictures, day["boards"] = [old.crop((0, 0, n * FACE, FACE))], {}
    for sport, picks in BOARDS.items():
        board = json.loads((folder / f"board_{sport}.json").read_text(encoding="utf-8"))
        records = board["records"]
        rows = [saved_row(sport, records, *pick) for pick in picks]
        day["boards"][sport] = {"date": BOARD_DAY, "at": board["_read"], "rows": rows, "counts": {
            "lines": len(records), "graded": sum(bool(r["scout"].get("grade")) and not r["scout"].get("hold") for r in records)}}
        for row in rows:
            shot = folder / f"face_{sport}_{row['name'].replace(' ', '_')}.webp"
            if not shot.exists():
                continue                                    # no picture: the tour's two letters
            im = Image.open(shot).convert("RGBA")
            gap = im.getchannel("A").getbbox()[1] - round(im.height * .06)
            if gap > im.height * .06:                       # a head far down in its picture: closer, as the others are
                im = im.crop((gap // 2, gap, im.width - gap + gap // 2, im.height))
            pictures.append(im.resize((FACE, FACE), Image.LANCZOS))
            faces.append(sport + ":" + row["name"])
    strip = Image.new("RGBA", (FACE * len(faces), FACE), (0, 0, 0, 0))
    x = 0
    for im in pictures:
        strip.paste(im, (x, 0))
        x += im.width
    buf = io.BytesIO()
    strip.save(buf, "WEBP", quality=76, method=6, alpha_quality=80)
    name = "tour-faces-" + hashlib.sha256(buf.getvalue()).hexdigest()[:10] + ".webp"
    (ROOT / "web" / "iphone" / name).write_bytes(buf.getvalue())
    day["strip"], day["faces"] = name, faces
    text = json.dumps({**day, "boards": "__BOARDS__"}, ensure_ascii=False, indent=1)
    each = [f'  {json.dumps(sp)}: {{"date": "{b["date"]}", "at": "{b["at"]}", "counts": {json.dumps(b["counts"])}, "rows": [\n   '
            + ",\n   ".join(json.dumps(r, ensure_ascii=False) for r in b["rows"]) + "]}" for sp, b in day["boards"].items()]
    path.write_text(text.replace('"__BOARDS__"', "{\n" + ",\n".join(each) + "\n }"), encoding="utf-8", newline="\n")      # one saved row a line
    print(name, len(buf.getvalue()), strip.size, {sp: b["counts"] for sp, b in day["boards"].items()})


if __name__ == "__main__":
    if len(sys.argv) > 1:
        boards(Path(sys.argv[1]))
        sys.exit(0)
    fonts()
    logos()
    door()
    sys.exit(0)
