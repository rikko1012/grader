"""app-native-1223: the iPhone app's own copy of the member page (ui_v3.page(app=True)), as the real Handler sends it. No browser."""
import threading

import iphone_welcome
import ui_v3
from tests.test_ui_v3_gate import env, get, v3env  # noqa: F401

APP = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 PropGraderApp/1.0"
SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
OPEN = b"scout-app-place"


def ask(base, ua, path="/", extra=None):
    return get(base, path, "good-u1", {"User-Agent": ua, **(extra or {})})


def test_the_app_is_told_apart_by_the_name_the_iphone_shell_sends():
    assert ui_v3.APP_UA.pattern == iphone_welcome.APP_UA.pattern
    assert ui_v3.for_app("cs2", APP) and not ui_v3.for_app("cs2", SAFARI) and not ui_v3.for_app("cs2", None)
    assert not ui_v3.for_app("cs2", "x" * 1100 + " PropGraderApp/1.0") and not ui_v3.for_app("cs2", "MyPropGraderApp/1.0")
    assert not ui_v3.for_app("lol", APP) and not ui_v3.for_app("landing", APP)


def test_only_the_app_gets_the_copy_and_the_switch_takes_it_back(v3env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.delenv("SCOUT_APP_FEEL", raising=False)
    tab, app = ask(v3env.base, SAFARI)[1], ask(v3env.base, APP)[1]
    assert OPEN not in tab and app.count(OPEN) == 1
    # a browser tab's page is what the page builder sent before the copy existed
    assert tab == ask(v3env.base, "Mozilla/5.0 (Windows NT 10.0) Chrome/140")[1]
    # the place is in the address before anything asks for a board or a script
    assert app.index(OPEN) < app.index(b"<link") and app.index(OPEN) < app.index(b"/api/upgrade/")
    assert b"</script" not in ui_v3._script("app-open.js")[8:-9]
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")
    assert ask(v3env.base, APP)[1] == ask(v3env.base, SAFARI)[1] and OPEN not in ask(v3env.base, APP)[1]


def test_seven_hundred_at_once_share_two_copies(v3env, monkeypatch):
    """Both kinds of phone at the same moment on a cold page: each copy is built once, each has its own ETag, and neither is ever
    answered 'not changed' for the other's."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    built, real = [], ui_v3._build
    monkeypatch.setattr(ui_v3, "_build", lambda body, name: built.append(name) or real(body, name))
    ui_v3._PAGE.clear()
    out, gate = {APP: set(), SAFARI: set()}, threading.Barrier(40)

    def one(ua):
        gate.wait()
        for _ in range(3):
            code, body, hdrs = ask(v3env.base, ua)[:3]
            out[ua].add((code, hash(body), {k.lower(): v for k, v in dict(hdrs).items()}.get("etag")))
    crowd = [threading.Thread(target=one, args=(APP if i % 2 else SAFARI,)) for i in range(40)]
    [t.start() for t in crowd]
    [t.join() for t in crowd]
    assert len(out[APP]) == len(out[SAFARI]) == 1 and not out[APP] & out[SAFARI]
    assert built.count("cs2") == 2
    (_, _, app_tag), (_, _, tab_tag) = list(out[APP])[0], list(out[SAFARI])[0]
    assert app_tag and tab_tag and app_tag != tab_tag
    assert ask(v3env.base, APP, extra={"If-None-Match": app_tag})[0] == 304
    assert ask(v3env.base, APP, extra={"If-None-Match": tab_tag})[0] == 200 and ask(v3env.base, SAFARI, extra={"If-None-Match": app_tag})[0] == 200
