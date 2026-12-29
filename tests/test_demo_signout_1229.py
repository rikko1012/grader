"""The Android host owns the demo confirmation. Other plans still ask on the page."""
from pathlib import Path
import pytest
from tests.test_upgrade_browser import browser  # noqa: F401


@pytest.mark.parametrize("host,provider,web_asks", [
    ("PropGraderAndroid/1.1", "demo", False),
    ("PropGraderAndroid/1.1", "whop", True),
    ("", "demo", True),
    ("", "apple", True),
])
def test_single_signout_confirmation(browser, host, provider, web_asks):
    p = browser.new_page(user_agent=("Mozilla/5.0 PropGraderApp/1.0 "+host).strip(),
                         has_touch=True, viewport={"width":320, "height":640})
    try:
        p.set_content(f"""<html data-app-feel><body>
          <div id="u-hub" data-billing="{provider}"><a href="/auth/logout">Sign out</a></div>
          <script>window.ScoutV3={{onHub: function(){{}}}};
          window.dialogs=[]; window.forwarded=0;
          window.confirm=function(message){{dialogs.push(message);return false;}};
          document.addEventListener('click',function(e){{if(!e.defaultPrevented)forwarded++;e.preventDefault();}});
          </script></body></html>""")
        p.add_script_tag(path=str(Path(__file__).resolve().parents[1]/"web/v3/account.js"))
        p.locator("a").tap()
        dialogs, forwarded = p.evaluate("[dialogs,forwarded]")
        assert len(dialogs)==int(web_asks) and forwarded==int(not web_asks)
        if dialogs:
            assert {"whop":"Whop", "apple":"Apple", "demo":"Demo"}[provider] in dialogs[0]
    finally:
        p.close()
