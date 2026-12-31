"""smooth-1231: a CSS :has() that hangs on the page itself (html, body, #u-hub, the board's scroller, a section, the board's table, the
card's sheet as a whole) makes the browser restyle everything inside it with every class that changes anywhere below: the card and the
board froze for up to a second a tap on phones. Such a state is a class or data attribute set by the code that changes it, for example
#hub-center[data-section], #hub-table[data-ask], #u-hub.has-session, html.v3p-dock-up. A :has() on a small local element is fine."""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "web"
PAGE = re.compile(r"^(html|:root|body|main)(?![\w-])|#u-hub(?![\w-])|#hub-center(?![\w-])|\.h-center(?![\w-])|#hub-(board|studio|picks|record)-section(?![\w-])"
                  r"|#hub-table(?![\w-])|#hub-rows(?![\w-])|\.h-table-wrap(?![\w-])|^&?$")
# the page of the old data-ui="next" look; members get the v3 page, which does not carry these rules' state
OLD = {"upgrade-next.css", "upgrade-next-base.css"}


def preludes(css):
    css = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), css, flags=re.S)
    for m in re.finditer(r"([^{};]+)\{", css):
        if ":has(" in m.group(1):
            yield css[:m.start(1)].count("\n") + 1, m.group(1).strip()


def compound(sel, end):
    """the compound that ends at `end`, and where the bracket around it opens (-1: none)"""
    depth, j, start = 0, end - 1, None
    while j >= 0:
        c = sel[j]
        if c in ")]":
            depth += 1
        elif c in "([":
            if not depth:
                break
            depth -= 1
        elif not depth and start is None and c in " >+~,\n":
            start = j + 1
        j -= 1
    return sel[j + 1 if start is None else start:end].strip(), j


def anchors(sel):
    """What each :has() hangs on. Inside :is(), :where() or :not() that is the compound outside as well: `html:not(:has(x))` is html's;
    after a combinator (`.bar>:has(x)`) an empty compound is any child of the one before it, so that one is named."""
    for m in re.finditer(r":has\(", sel):
        pos, own = m.start(), []
        while True:
            name, opened = compound(sel, pos)
            before = sel[max(opened, 0) + (opened >= 0):pos - len(name)].rstrip() if name == "" else ""
            if before.endswith((">", " ", "+", "~")) or (name == "" and before and before[-1] != ","):
                name = compound(sel, len(sel[:pos].rstrip(" >+~\n")))[0] + " > *"
            own.append(name)
            outer = re.search(r":(is|where|not)$", sel[:opened]) if opened >= 0 else None
            if not outer or name.endswith("> *"):
                break
            if not re.match(r"^$", name):
                break
            pos = outer.start()
        yield own[-1]


def page_wide(css):
    return [(line, sel) for line, sel in preludes(css) for a in anchors(sel) if not a.endswith("> *") and PAGE.search(a)]


def test_no_rule_restyles_the_page_with_every_change_inside_it():
    bad = [f"{p.relative_to(WEB).as_posix()}:{line}: {sel[:160]}" for p in sorted(WEB.rglob("*.css")) if p.name not in OLD
           for line, sel in page_wide(p.read_text(encoding="utf-8"))]
    assert not bad, "a :has() on a page-level element; set a class or data attribute where the state changes instead:\n" + "\n".join(bad)


def test_the_guard_sees_the_ways_such_a_rule_was_written():
    for sel in ("html:has(.x) .y", "html[data-ui-v3]:not(:has(.x)) .y", "body:is(.a,.b):has(>.x)", "#u-hub:has(#u-session) .y", ".q #hub-center:has(#s:not([hidden])) .y",
                "#hub-board-section:not(.potd-on):has(tr) .y", "html #hub-table:has([data-ask]) td", ":root:has(.x)", ".z,html:has(.x)", "@media (max-width:760px){#hub-rows:has(.x)",
                "html:not(:is(:has(.x))) .y", ":has(.x) .y"):
        assert page_wide(sel + "{}") if "{" not in sel else page_wide(sel + "{}}"), sel
    for sel in (".h-toolbar:has(.x) .y", "html .h-toolbar>:has(.x)", "#hub-center .h-title:not(:has(.x))", "#hub-rows tr:has(.x) .y", ":is(.h-table-title:not(:has(.x))) b",
                "#hub-table-note:has(b)", "html .p:is(.a:has(.b),.c)", "/* html:has(.x) */ .y"):
        assert not page_wide(sel + "{}"), sel
