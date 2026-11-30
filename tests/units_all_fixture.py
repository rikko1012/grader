"""ua-1 test fixture (2026-11-30): one CS2 board that holds every stake case, built the same way on any commit so the
SCOUT_UNITS_ALL=0 output can be compared with the base commit's own output (tests/fixtures/units_all_1130_flagoff.json was
written by running board_doc() on origin/main 0ea6178a; identical on c66ad86d; the model tag is stored as "MODEL"). Every player, team, line and number below is a LABELLED TEST FIXTURE.
This module never imports units_all (the base commit has none)."""
import time

import picklog
import server
import underdog
import prizepicks

START = "2099-01-02T18:00:00Z"
GRADED_AT = "2099-01-01T12:00:00+00:00"


def _feed_row(rid, nick, team, opp, line, prop="kills", under=True, over=True):
    return {"id": rid, "book": "underdog", "scope": "12", "player": nick, "team": team, "opponent": opp, "matchup": f"{team} vs {opp}",
            "start": START, "prop": prop, "line": line, "alt": False, "under_available": under, "over_available": over}


def _graded(nick, team, opp, line, side, p, units, model_grade, grade=None, reason="Projection 30.0 vs line 28.5 (+1.5 kills)",
            stake_reason=None, ua_cap=None, **kw):
    g = {"at": 1.0, "graded_at": GRADED_AT, "graded_line": line, "graded_model": picklog.MODEL_VERSION,
         "grade": grade or ("LEAN" if not units else model_grade), "side": side, "p": p, "units": units, "proj": 30.0, "state": "GRADE",
         "reason": reason, "nick": nick, "team_name": team, "opp_name": opp, "dstat": ["ok", ""], "line_type": "standard",
         "match_slug": "alpha-vs-bravo-02-01-2099", "book": "underdog", "model_grade": model_grade, "stake_reason": stake_reason,
         "available": True, "display_version": "gd-1", "graded_sides": {"under": True, "over": True}}
    g["ua_cap"] = ua_cap                        # what the board grading loop saves on a ua-1 commit, None = no cap (ignored before it)
    g.update(kw)
    return g


def board_case(set_attr):
    """Install the feed and BOARD; returns the feed rows. set_attr = monkeypatch.setattr."""
    feed, board = [], {}

    def add(rid, nick, team, opp, line, graded, **fk):
        feed.append(_feed_row(rid, nick, team, opp, line, **fk))
        board[rid] = graded
    # a model-staked B+ (1U), a Lean (0U), two gated letters (one with a flag cap), a side not offered, a SCOUT row
    add("ud:staked", "staker", "Alpha", "Bravo", 28.5, _graded("staker", "Alpha", "Bravo", 28.5, "More", 0.645, 1.0, "B+"))
    add("ud:lean", "leaner", "Bravo", "Alpha", 20.5, _graded("leaner", "Bravo", "Alpha", 20.5, "Less", 0.531, 0.0, "LEAN",
        reason="Projection 20.1 vs line 20.5 (-0.4 kills) is small next to how much his totals swing from match to match - leans Under 53.1%, 0 units"))
    add("ud:gatecap", "capped", "Bravo", "Alpha", 18.5, _graded("capped", "Bravo", "Alpha", 18.5, "More", 0.75, 0.0, "A",
        reason="Leans Over 75.0% (projection 21.0 vs line 18.5) - 0 units: only 3 recent Maps 1-2", stake_reason="only 3 recent Maps 1-2",
        ua_cap=1.5))
    add("ud:gate", "standin", "Bravo", "Alpha", 22.5, _graded("standin", "Bravo", "Alpha", 22.5, "More", 0.64, 0.0, "B+",
        reason="Leans Over 64.0% (projection 24.0 vs line 22.5) - 0 units: stand-in", stake_reason="stand-in"))
    add("ud:notoffered", "under1", "Bravo", "Alpha", 16.5, _graded("under1", "Bravo", "Alpha", 16.5, "Less", 0.62, 0.0, "B",
        graded_sides={"under": False, "over": True}), under=False)
    add("ud:scout", "scouty", "Charlie", "Delta", 25.5, _graded("scouty", "Charlie", "Delta", 25.5, "More", 0.60, 0.0, "SCOUT",
        grade="SCOUT", state="SCOUT", reason="No upcoming match found for his team - scouting view only. Leans Over (60.0%)"))
    # 8 staked Overs on one team, one match: the same-match cap keeps 6, pushes 2 to 0U
    for i in range(8):
        n = f"team{i}"
        add(f"ud:t{i}", n, "Echo", "Fox", 24.5, _graded(n, "Echo", "Fox", 24.5, "More", 0.66 - i / 200, 1.0, "B+"))
    set_attr(underdog, "board", lambda wait=False: {"at": 1000.0, "rows": [dict(r) for r in feed], "error": None})
    set_attr(prizepicks, "board", lambda now=None, wait=False: {"state": "ok", "at": 1000.0, "rows": [], "error": None})
    set_attr(underdog, "_BOARD", {"at": 1000.0, "tried": 1000.0, "rows": [dict(r) for r in feed], "error": None})
    set_attr(server, "_row_match_id", lambda row: None)
    set_attr(server, "BOARD", {k: dict(v) for k, v in board.items()})
    return feed


def board_doc():
    """board_payload rows + their dr-1 records, as plain JSON-able data."""
    import workspace_api
    rows = server.board_payload("underdog")["rows"]
    return {"rows": rows, "records": [workspace_api.record_of(dict(r)) for r in rows],
            "exposure": server.team_exposure([{"nick": r.get("nick"), "kills": r} for r in rows if r.get("team_name") == "Echo"])}
