"""po-1204 (repair R3): a sportsbook quote Sports held for a too-old price (q.x b "price_old") reaches the hub record as a
plain fact - no side, letter, stake or p_side, short "Price too old" - exactly like the other held rows."""
import workspace_sports as ws

TEXT = "Held: this price was last checked more than 30 minutes ago"


def _rec(x, p="fanduel", lg="nfl"):
    q = {"p": p, "r": "offer:fd1", "l": 7.5, "o": [1, 1], "d": [2.10, 1.684932], "f": "f1", "t": "2026-12-04T01:27:34Z", "x": x}
    m = {"k": "nfl:e1|p1|rec|full_game", "e": "nfl:e1", "pid": "p1", "n": "CeeDee Lamb", "st": "rec", "mk": None}
    doc = {"fc": {"f1": {"m": "sm-1", "po": 0.3367, "pu": 0.6633, "pp": 0, "mu": 6.92}}}
    return ws.record_of(lg, doc, m, q, {})


def test_price_age_hold_reaches_the_hub_with_no_letter_or_stake(monkeypatch):
    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)
    rec, x = _rec({"b": "price_old", "t": TEXT, "v": "po-1204"})
    s = rec["scout"]
    assert s["side"] is None and s["grade"] is None and s["p_side"] is None and s["units"] is None and x["lean"] is None
    assert s["hold"] == {"label": ws.HOLD_LABEL, "reason": TEXT, "short": "Price too old"}
    assert x["hv"] == "po-1204"
    for bad in ("may ", "might", "unsure", "unconfirmed", "updating", "doubtful", "no bet"):
        assert bad not in (s["hold"]["reason"] + s["hold"]["short"]).lower(), bad


def test_same_quote_unheld_keeps_its_letter_and_stake(monkeypatch):
    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)
    rec, x = _rec({"v": "cf-2", "ln": "under", "gr": "A", "gp": "sports-gp-1"})
    assert rec["scout"]["grade"] == "A" and rec["scout"]["units"] == 1.0 and x["lean"] == "under"
