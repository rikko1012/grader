"""Owner rule (rel-1210b / no-hitrate-1210): member pages and the public landing never say "hit rate". The facts stay, in plain
words: "Over in 6 of 10", "Won of 120 decided", "Share won", "Past results are not a model estimate".

No browser needed. Every page, script, style and JSON file under web/ that a member or visitor is served (the admin-only pages
below are the one exception) is read with its comments removed - JS line / block comments (string-, template- and regex-aware),
CSS comments, HTML comments - and what is left (strings, markup, attributes, aria labels) must not match /hit[ -]rate/i.
Identifiers such as hit_rate, hitRate or hitCell never match that pattern, so code and JSON field names need no allowlist.
The Python modules whose strings reach member pages or the landing are checked the same way on their string constants
(docstrings excluded), with a short allowlist of strings that are not shown (a ban list, a server log line)."""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
PATTERN = re.compile(r"hit[ -]rate", re.I)

# served only behind the admin token (server.py /admin/diagnostics, /admin/lol, /admin/learning; reviews.py admin page;
# sports/gateway.py results.html admin-only since 2026-11-09; sports/api_lab.py lab page)
ADMIN_ONLY = {"diagnostics.html", "lol_admin.html", "learning.html", "reviews-admin.html",
              "sports/results.html", "sports/lab.html", "sports/lab.js", "sports/lab.css"}

# Python modules whose strings render on member pages / the landing (record rules, slip reasons, results notes, the landing
# and SEO builders, POTD, the two-map history block, LoL slips)
MEMBER_PY = ("landing_v3.py", "landing_multi.py", "landing_multi2.py", "landing_multi3.py", "seo.py", "start_v2.py", "public_record.py", "records.py", "potd.py", "ui_v3.py", "workspace_lol.py",
             "workspace_sports.py", "workspace_expansion.py", "workspace_api.py", "slip_quality.py", "two_map_history.py",
             "sports/results_public.py", "sports/picks.py", "lol/center/slips.py")
PY_ALLOW = {
    ("potd.py", "hit rate|unconfirmed|not confirmed|unverified|line moved"),      # potd.BANNED: the ban list itself
    ("seo.py", r"\b(picks?|slips?|bets?|betting|wager\w*|sportsbooks?|pick.?em|gambl\w*|parlay\w*|payouts?|prizepicks|underdog|"
               r"hit rate|win rate|profit\w*|guarantee\w*|lock\w*)\b"),         # seo.AD_WORDS: the ad page's ban list itself
    ("workspace_api.py", "  hit rates: a row could not be filled: "),              # a server log line (stderr), never on a page
    ("sports/picks.py", "hit rate = wins / (wins + losses); pushes, voids and unresolved are listed, not counted"),  # admin aggregate
}

_REGEX_BEFORE = set("(,=:[!&|?{};+-*%<>~^")


def strip_js(src):
    """JS source with // and /* */ comments removed; strings, template literals (with ${} nesting) and regex literals kept."""
    out, i, n, tmpl, depth = [], 0, len(src), [], 0
    while i < n:
        c, nx = src[i], src[i + 1] if i + 1 < n else ""
        if c == "/" and nx == "/":
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and nx == "*":
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
            continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:j + 1])
            i = j + 1
            continue
        if c == "`" or (c == "}" and tmpl and tmpl[-1] == depth):
            if c == "}":
                tmpl.pop()
            j = i + 1
            while j < n and src[j] != "`" and not (src[j] == "$" and src[j + 1:j + 2] == "{"):
                j += 2 if src[j] == "\\" else 1
            if j < n and src[j] == "$":
                out.append(src[i:j + 2])
                tmpl.append(depth)
                i = j + 2
                continue
            out.append(src[i:j + 1])
            i = j + 1
            continue
        if c == "/":
            before = "".join(out[-40:]).rstrip()
            if not before or before[-1] in _REGEX_BEFORE or re.search(r"\b(return|typeof|case|in|of)$", before):
                j, cls = i + 1, False
                while j < n and src[j] != "\n":
                    if src[j] == "\\":
                        j += 2
                        continue
                    if src[j] == "[":
                        cls = True
                    elif src[j] == "]":
                        cls = False
                    elif src[j] == "/" and not cls:
                        break
                    j += 1
                out.append(src[i:j + 1])
                i = j + 1
                continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        out.append(c)
        i += 1
    return "".join(out)


def strip_css(src):
    return re.sub(r"(?s)/\*.*?\*/", " ", src)


def strip_html(src):
    src = re.sub(r"(?s)<!--.*?-->", " ", src)
    src = re.sub(r"(?is)(<script\b[^>]*>)(.*?)(</script>)", lambda m: m.group(1) + strip_js(m.group(2)) + m.group(3), src)
    return re.sub(r"(?is)(<style\b[^>]*>)(.*?)(</style>)", lambda m: m.group(1) + strip_css(m.group(2)) + m.group(3), src)


def shown(path):
    """What a file can put on a page: its source with the comments removed."""
    s = path.read_text(encoding="utf-8")
    return {".js": strip_js, ".css": strip_css, ".html": strip_html}.get(path.suffix, lambda x: x)(s)


def web_files():
    for p in sorted(WEB.rglob("*")):
        rel = p.relative_to(WEB).as_posix()
        if p.is_file() and p.suffix in (".js", ".html", ".css", ".json") and rel not in ADMIN_ONLY:
            yield rel, p


def hits(text):
    return [text[max(0, m.start() - 60):m.end() + 40] for m in PATTERN.finditer(text)]


def test_scanner_keeps_strings_and_drops_comments():
    js = ("// hit rate in a line comment\n/* hit rate in a block */ var a = 'Hit rate, ' + n; var b = x / 2; var re = /a\\/b/;"
          " var t = `L10 ${f({k: 1})} hit-rate`; var url = \"https://x.test/a\"; // trailing hit rate\n")
    s = strip_js(js)
    assert hits(s) and len(hits(s)) == 2, s                                # the string and the template, not the comments
    assert "https://x.test/a" in s and "/a\\/b/" in s and "var b = x / 2" in s
    page = "<!-- hit rate --><style>/* hit rate */ .a{}</style><p title=\"Hit rate\">x</p><script>// hit rate\nvar q = 1;</script>"
    assert len(hits(strip_html(page))) == 1                                # the title attribute only
    assert not hits(strip_js("var hit_rate = r.hitRate; el.className = 'u-hits';"))   # identifiers never match


@pytest.mark.parametrize("rel,path", list(web_files()), ids=lambda x: x if isinstance(x, str) else "")
def test_member_and_landing_web_files_never_say_hit_rate(rel, path):
    assert not hits(shown(path)), (rel, hits(shown(path)))


def _strings(rel):
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body
            and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


@pytest.mark.parametrize("rel", MEMBER_PY)
def test_member_facing_python_strings_never_say_hit_rate(rel):
    bad = [s for s in _strings(rel) if PATTERN.search(s) and (rel, s) not in PY_ALLOW]
    assert not bad, (rel, bad)


def test_the_allowlist_is_still_needed():
    for rel, s in PY_ALLOW:                                                # a stale entry would hide nothing; drop it
        assert s in _strings(rel), (rel, s)


def test_sports_l10_sort_is_on_graders_side_only():
    """The sports board's 'L10 % on Grader's side' sort: a row with no lean has no Grader's side, so it has no value there
    (sorted last); leaned rows keep the hitRate key. sports/tests/ui_table_test.js checks the order in node."""
    js = (WEB / "sports" / "table.js").read_text(encoding="utf-8")
    m = re.search(r"l10: \{label: \"L10 % on Grader's side\", dir: -1, val: function \(r\) \{ return (.*?); \}\}", js)
    assert m and m.group(1) == 'r.lean === "over" || r.lean === "under" ? hitRate(r) : null'
