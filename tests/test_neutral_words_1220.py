"""nw-1220 (owner 2026-12-20): member-facing text never uses he / him / his / she / her / hers.

Covers: the card's grade-input labels (card_grade_inputs), the LoL factor labels, the server's public flag texts, the
comparison data status, the reason / note phrases that frozen model files (pick_verdict.py, cs2_scout.py - byte-pinned by
tests/test_workspace_api.py) still write, after grade_display.neutral_words (applied in server.board_payload and
server.public), and every string literal of the member pages' scripts and markup (comments are not member text and are
skipped by a small tokenizer). Text only: no number, grade, chance, stake or side is touched."""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GENDERED = re.compile(r"\b(he|him|his|she|her|hers)\b", re.I)


def _bad(texts):
    return [t for t in texts if isinstance(t, str) and GENDERED.search(t)]


# ---------------------------------------------------------------------------------------------------------- Python text
def test_card_grade_input_labels_and_notes_are_neutral():
    import card_grade_inputs as C
    texts = [C.CM2_NOTE, C.PERF2_NOTE]
    for label, _ in C.CM2_SHOW.values():
        texts += [label({"lan": True}), label({"lan": False})] if callable(label) else [label]
    texts += [t[1] for t in C.PERF2_TERMS] + [t[1] for t in C.CS2_CONTEXT]
    texts.append(C._band_text({"maps": 9, "kpr": 0.635, "ratio": 0.96}))
    assert not _bad(texts), _bad(texts)
    assert "Days since last map" in texts and "Rounds per map, own team" in texts
    assert "Kills per round, adjusted for opponents faced" in texts


def test_lol_factor_labels_are_neutral():
    from lol import factors
    assert not _bad(factors.LABEL.values()), _bad(factors.LABEL.values())


def test_server_public_flags_and_comparison_text_are_neutral(monkeypatch):
    import comparison
    import server
    assert not _bad([t for _, t in server._FLAG_RULES]), _bad([t for _, t in server._FLAG_RULES])
    for ua in ("1", "0"):
        monkeypatch.setenv("SCOUT_UNITS_ALL", ua)
        for f in ("FORM FIGHT: model says Over but the last 10 matches went over 3/10", "TAPE FIGHT: x",
                  "TAPE: projection 24.0 vs last-10 average 27.4 (-3.4) - display only"):
            assert server._public_flag(f) and not GENDERED.search(server._public_flag(f)), f
    flag = "HLTV STALE: the projection's HLTV history ends 2025-10-30 - 4 newer matches (to 2026-12-06) are not in it"
    assert not _bad(comparison.data_status({"flags": [flag], "hltv_ends": "2025-10-30"}, {}))
    assert not _bad(comparison.data_status({"flags": [flag]}, {}))


def _member_strings(path):
    """Every non-docstring string constant of a module that carries a gendered word."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body
            and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docs and GENDERED.search(n.value)]


@pytest.mark.parametrize("name", ["pick_verdict.py", "cs2_scout.py"])
def test_frozen_model_text_reaches_members_in_neutral_words(name):
    """pick_verdict.py and cs2_scout.py stay byte-identical (model hash); each of their gendered reason / note pieces
    has a neutral_words phrase, so what the board and the card send is neutral."""
    import grade_display
    found = _member_strings(ROOT / name)
    assert found                                                    # the guard reads real strings
    left = [s for s in found if GENDERED.search(grade_display.neutral_words(s))]
    assert not left, left


def test_pick_verdict_reason_shapes_are_neutral_after_the_boundary():
    import grade_display
    nw = grade_display.neutral_words
    shapes = ["No upcoming match found for his team - scouting view only. Leans Over (60.0%): projection 22.0 vs line 20.5",
              "FORM FIGHT - his last 10 matches at this line disagree with the projection - 0 units",
              "TAPE FIGHT - model Over 60.0%, but his recent record at this line disagrees - max 0.5U",
              "Projection 20.1 vs line 20.5 (-0.4 kills) is small next to how much his totals swing from match to match - "
              "leans Under 53.1%, 0 units"]
    out = [nw(s) for s in shapes]
    assert not _bad(out), out
    assert [re.sub(r"[^0-9.%U]", "", s) for s in out] == [re.sub(r"[^0-9.%U]", "", s) for s in shapes]   # numbers unchanged
    assert out[1].startswith("FORM FIGHT") and out[2].startswith("TAPE FIGHT")                         # prefixes kept
    assert nw(None) is None and nw(1.5) == 1.5 and nw("Projection 22.0 vs line 20.5") == "Projection 22.0 vs line 20.5"
    zero = grade_display._zero_reason({"form_fight": True}, {})
    assert zero and not GENDERED.search(zero)


def test_card_and_board_boundaries_apply_neutral_words():
    import server
    res = {"verdict": {"reason": "FORM FIGHT - his last 10 matches at this line disagree with the projection - 0 units",
                       "stake_reason": "FORM FIGHT - his last 10 matches at this line disagree with the projection",
                       "units": 0.0, "p": 0.58},
           "ladder": [{"line": 20.5, "stake_reason": "TAPE FIGHT - model Over 60.0%, but his recent record at this line disagrees"}],
           "regional_note": "Regional extension disabled - his lineup is unknown",
           "player_block": {"team_note": "HLTV profile still shows Alpha; Bravo's roster lists him"},
           "perf": {"error": "HLTV database unreachable right now (his HLTV maps could not be read)", "transient": True}}
    server._neutral_card_text(res)
    texts = [res["verdict"]["reason"], res["verdict"]["stake_reason"], res["ladder"][0]["stake_reason"], res["regional_note"],
             res["player_block"]["team_note"], res["perf"]["error"]]
    assert not _bad(texts), texts
    assert res["verdict"]["units"] == 0.0 and res["verdict"]["p"] == 0.58 and res["perf"]["transient"] is True
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert "_neutral_card_text(res)\n" in src.replace("\r\n", "\n") and "x[k] = grade_display.neutral_words(x[k])" in src


# ------------------------------------------------------------------------------------------------------ page scripts
_REGEX_BEFORE = set("(,=:[!&|?{};+-*%<>~^")
_REGEX_WORDS = ("return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do")


def js_strings(src):
    """The string literals of a JS source (quoted strings and template-literal text, ${...} parts read as code); comments
    and regex literals are skipped. A small state machine - enough for the site's own scripts."""
    out, i, n, stack, prev = [], 0, len(src), [], ""
    while i < n:
        c = src[i]
        if c in " \t\r\n":
            i += 1
            continue
        if src.startswith("//", i):
            i = src.find("\n", i)
            i = n if i < 0 else i
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c in "'\"":
            j, buf = i + 1, []
            while j < n and src[j] != c and src[j] != "\n":
                if src[j] == "\\":
                    buf.append(src[j:j + 2])
                    j += 2
                    continue
                buf.append(src[j])
                j += 1
            out.append("".join(buf))
            i, prev = j + 1, "s"
            continue
        if c == "`" or (c == "}" and stack and stack[-1] == 0):
            if c == "}":
                stack.pop()
            j, buf = i + 1, []
            while j < n and src[j] != "`":
                if src[j] == "\\":
                    buf.append(src[j:j + 2])
                    j += 2
                    continue
                if src.startswith("${", j):
                    break
                buf.append(src[j])
                j += 1
            out.append("".join(buf))
            if j < n and src[j] == "`":
                i, prev = j + 1, "s"
            else:
                stack.append(0)
                i, prev = j + 2, "("
            continue
        if c == "{":
            if stack:
                stack[-1] += 1
        elif c == "}":
            if stack:
                stack[-1] -= 1
        if c == "/":
            word = re.search(r"([A-Za-z_$][\w$]*)\s*$", src[max(0, i - 12):i])
            if prev == "" or prev in _REGEX_BEFORE or (word and word.group(1) in _REGEX_WORDS and prev == "w"):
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
                i = j + 1
                while i < n and src[i].isalpha():
                    i += 1
                prev = "s"
                continue
        if c.isalnum() or c in "_$":
            j = i
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            prev = "w" if src[i:j] in _REGEX_WORDS else "s"
            i = j
            continue
        prev = c
        i += 1
    return out


def html_texts(src):
    """Markup text (comments removed) plus the string literals of its inline scripts."""
    src = src.replace("\r\n", "\n")
    scripts = re.findall(r"(?is)<script\b[^>]*>(.*?)</script>", src)
    markup = re.sub(r"(?is)<script\b[^>]*>.*?</script>", " ", src)
    markup = re.sub(r"(?s)<!--.*?-->", " ", markup)
    markup = re.sub(r"(?is)<style\b[^>]*>.*?</style>", " ", markup)
    texts = [markup]
    for s in scripts:
        texts += js_strings(s)
    return texts


def test_the_tokenizer_keeps_strings_and_drops_comments():
    src = ("/* his comment */ const a = 'one', b = \"two\"; // his line\n"
           "const r = /\\b(he|his)\\b/i, d = x / 2, t = `x ${his.length ? `in ${y}` : ''} z`;\n"
           "if (/^'/.test(q)) w = 'after';")
    got = js_strings(src)
    assert "one" in got and "two" in got and "after" in got and "x " in got and " z" in got and "in " in got
    assert not any("comment" in s or "line" in s for s in got) and not _bad(got)


JS = ["web/upgrade-cards.js", "web/upgrade-hub.js", "web/sports/app.js", "web/sports/without.js",
      "web/v3/landing-features.js", "web/v3/landing-story.js", "web/v3/player.js"]
HTML = ["web/index.html", "web/landing.html", "web/lol.html", "web/sports/assistant.html", "web/v3/landing-story.html"]


@pytest.mark.parametrize("rel", JS)
def test_member_script_strings_are_neutral(rel):
    texts = js_strings((ROOT / rel).read_text(encoding="utf-8"))
    assert len(texts) > 10                                          # the tokenizer read the file
    assert not _bad(texts), [GENDERED.search(t).group(0) + ": " + t[:120] for t in _bad(texts)]


@pytest.mark.parametrize("rel", HTML)
def test_member_page_text_is_neutral(rel):
    texts = html_texts((ROOT / rel).read_text(encoding="utf-8"))
    bad = []
    for t in texts:
        for m in GENDERED.finditer(t):
            bad.append(t[max(0, m.start() - 60):m.end() + 40])
    assert not bad, bad
