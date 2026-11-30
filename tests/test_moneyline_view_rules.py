"""The Moneylines pages' freshness limits are the server's (2026-11-30): the v3 view (web/v3/views.js) and the classic tab
(web/index.html ML_RENDER) stop showing an exchange price once its source passes moneyline.STALE_AFTER, and a soccer / tennis
quote once it passes the 5 min the server's own eligibility uses (workspace_expansion._eligible). Pinned so the pages and the
server never drift apart."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import moneyline
import workspace_expansion

WEB = Path(__file__).resolve().parent.parent / "web"
VIEWS = (WEB / "v3" / "views.js").read_text(encoding="utf-8")
CLASSIC = (WEB / "index.html").read_text(encoding="utf-8")


def _limits(src, name):
    m = re.search(name + r"\s*=\s*\{([^}]*)\}", src)
    assert m, name
    return {k: int(v) for k, v in re.findall(r"(\w+)\s*:\s*(\d+)", m.group(1))}


def test_exchange_limit_is_the_servers():
    assert int(re.search(r"EX_MAX_AGE_S\s*=\s*(\d+)", VIEWS).group(1)) == moneyline.STALE_AFTER
    assert int(re.search(r"const ML_EX_MAX_AGE_S\s*=\s*(\d+)", CLASSIC).group(1)) == moneyline.STALE_AFTER


def test_league_limits_match_and_follow_the_server_eligibility():
    v3, classic = _limits(VIEWS, r"var LIMIT_S"), _limits(CLASSIC, r"const WINNER_LIMIT_S")
    assert v3 == classic and set(v3) == {"soccer", "tennis", "lol", "nba", "nfl"}
    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=2)).isoformat()
    for sport in ("soccer", "tennis"):
        ok = {"sport": sport, "start": start, "observed_at": (now - timedelta(seconds=v3[sport] - 2)).isoformat()}
        old = dict(ok, observed_at=(now - timedelta(seconds=v3[sport] + 2)).isoformat())
        assert workspace_expansion._eligible(ok, sport, now.timestamp()) and not workspace_expansion._eligible(old, sport, now.timestamp())
