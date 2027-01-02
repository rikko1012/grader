"""Human-crafted matte obsidian visual polish for / and /start (SCOUT_LANDING_CRAFT, on unless "0").

Layered strictly after landing_1223 on the finished template so landing-multi3.html / .css / .js and start2.html / .css remain
untouched and SCOUT_LANDING_CRAFT=0 (or SCOUT_LANDING_1223=0) restores the previous pages byte for byte."""
import os
import re
from pathlib import Path

import landing_1223

ROOT = Path(__file__).resolve().parent
FLAG = "SCOUT_LANDING_CRAFT"
MARK = ' data-craft="1"'
HOME_CSS = ROOT / "web" / "v3" / "landing-craft.css"
START_CSS = ROOT / "web" / "seo" / "start-craft.css"


def flag_on(env=None):
    env = os.environ if env is None else env
    return (env.get(FLAG) or "1").strip().lower() not in ("0", "false", "off", "no")


def _mt(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def mtimes():
    return (_mt(HOME_CSS),)


def start_mtime():
    return _mt(START_CSS)


def _min(path):
    body = re.sub(r"(?s)/\*.*?\*/", "", path.read_text(encoding="utf-8"))
    return re.sub(r"\n\s*", "", body).strip()


def apply(text):
    """Apply the matte obsidian visual sheet to the finished landing-1223 template, or return text unchanged."""
    if not flag_on() or landing_1223.MARK not in text:
        return text
    try:
        css = _min(HOME_CSS)
    except OSError:
        return text
    if not css or "{{" in css or text.count("</head>") != 1 or text.count(landing_1223.MARK) != 1:
        return text
    out = text.replace(landing_1223.MARK, landing_1223.MARK + MARK, 1)
    out = out.replace('<meta name="theme-color" content="#080B13">', '<meta name="theme-color" content="#060A12">', 1)
    return out.replace("</head>", f"<style>{css}</style></head>", 1)


def start_css():
    """Minified CSS appended on /start when both landing_1223 and SCOUT_LANDING_CRAFT are on."""
    if not flag_on():
        return ""
    try:
        css = _min(START_CSS)
    except OSError:
        return ""
    return "" if not css or "{{" in css else css
