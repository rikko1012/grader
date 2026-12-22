"""repair-1222: guards for the reviewed behaviour that the unreviewed 5ee1e7210 push dropped and this repair put back.
(The CS2 model tag itself is pinned by tests/test_map_weighted.py and tests/test_role_display.py.)"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _text(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_novig_poller_arms_only_with_the_market_column_and_the_v3_default():
    """6ba70a917: SCOUT_MARKET_COLUMN=0 also stops the Novig price polling (server.py is the only caller of arm())."""
    src = _text("server.py")
    assert src.count("novig_quotes.arm()") == 1
    at = src.index("novig_quotes.arm()")
    block = src[src.rfind("try:", 0, at):at]
    assert "import book_providers, workspace_api, novig_quotes, market_column" in block
    assert "if market_column.enabled() and ui_v3.ui_v3_default():" in block

