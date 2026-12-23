"""look-b-1222: the phone look is one stylesheet, last in the member app's bundle, on by default, and SCOUT_LOOK_B=0 gives the earlier bytes."""
import re
from pathlib import Path

import pytest

import scout_flags
import ui_v3

CSS = (Path(__file__).resolve().parents[1] / "web/v3/look-b.css").read_text(encoding="utf-8")
BODY = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)


def _member():
    data = ui_v3.bundle("member.css")
    return data.decode("utf-8") if isinstance(data, bytes) else data


def _blocks():
    """the sheet's top-level blocks as (prelude, body)"""
    out, depth, start, head = [], 0, 0, ""
    for i, ch in enumerate(BODY):
        if ch == "{":
            if depth == 0:
                head, start = BODY[start:i].strip(), i + 1
            depth += 1
        elif ch == "}":
            depth -= 1
            assert depth >= 0
            if depth == 0:
                out.append((head, BODY[start:i]))
                start = i + 1
    assert depth == 0 and not BODY[start:].strip()
    return out


def test_sheet_is_last_and_on_by_default(monkeypatch):
    monkeypatch.delenv("SCOUT_LOOK_B", raising=False)
    parts = re.findall(r"/\* ---- web/v3/([\w.-]+) \*/", _member())
    assert parts[-1] == "look-b.css" and parts.count("look-b.css") == 1


@pytest.mark.parametrize("off", ["0", "false", "off", "no"])
def test_switch_off_gives_the_earlier_bytes(monkeypatch, off):
    monkeypatch.delenv("SCOUT_LOOK_B", raising=False)
    on = _member()
    monkeypatch.setenv("SCOUT_LOOK_B", off)
    before = _member()
    assert "look-b.css" not in before and on.startswith(before)


def test_the_switch_is_listed():
    assert any(s.name == "SCOUT_LOOK_B" for s in scout_flags.SWITCHES)


def test_phones_only():
    blocks = _blocks()
    assert blocks and all(h.startswith("@media") and "(max-width:" in h for h, _ in blocks), [h for h, _ in blocks if not h.startswith("@media")]
    assert all(int(w) <= 640 for h, _ in blocks for w in re.findall(r"max-width:(\d+)px", h))


def test_scrolling_stays_light():
    """no blur, no animation, no filter; the only outer shadows are the small glow of a grade letter and of Add"""
    assert "blur(" not in BODY and "@keyframes" not in BODY and not re.search(r"(?<![-\w])(animation|filter)\s*:", BODY)
    for shadow in re.findall(r"box-shadow:([^;}]+)", BODY):
        for part in re.split(r",(?![^(]*\))", shadow):
            if "inset" in part or part.strip().startswith(("none", "var(")):
                continue
            radius = re.match(r"\s*0 (\d+)(?:px)? (\d+)px", part)
            assert radius and int(radius.group(2)) <= 16, part


def test_text_floor():
    small = [s for s in re.findall(r"font-size:([\d.]+)px", BODY) if 0 < float(s) < 11]
    assert not small, small


def test_model_vs_form_badge_is_not_restyled_away():
    """the owner-ordered Model vs Form badge, its strip and its tiles keep the colours player3.css gives them"""
    for sel in ("v3p-parlay-sig", "v3p-ps-cell", "v3p-support-strip"):
        for head, rules in re.findall(r"([^{};]*" + sel + r"[^{}]*)\{([^{}]*)\}", BODY):
            assert not re.search(r"display:none|(?<!-)color:|background", rules), (head.strip(), rules)
