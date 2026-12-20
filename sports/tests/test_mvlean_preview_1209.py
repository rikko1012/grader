"""mvlean-1 admin preview (owner 2026-12-09: board preview before turning on a board-wide grading change). The preview
answers what the rule WOULD do whatever NBA_MVLEAN1 is set to, from files the worker writes; it changes no quote, letter
or record. Every name, line and probability is a TEST FIXTURE."""
import json

import pytest

from sports import grade_rules, results_public, snapshots, web
from sports.tests.test_grade_rules_1121 import _build_world, _rec

FLAGS = ("NBA_MVLEAN1", "NBA_MVLEAN1_FROM", "NBA_BEST_PROP", "SPORTS_PP_ONESIDED", "SPORTS_LATEST_LINE")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NBA_MVLEAN1", "0")        # mvlean-1 is default ON since unpark-2: the preview is checked with it off


def _build(tmp_path, moved_line):
    from sports import store
    con = store.connect()
    r2, r3 = _build_world(con, moved_line)
    snapshots.build(con, "nba", now="2026-10-23T21:00:00Z", base=tmp_path, history=False, results=False)
    con.close()
    root = snapshots.snap_root(tmp_path) / "nba"
    prev = json.loads((root / snapshots.MVLEAN_PREVIEW_FILE).read_text(encoding="utf-8"))
    pf = json.loads((root / "players" / f"{snapshots.safe_name('nba:player:espn:3134907')}.json").read_text("utf-8"))
    qs = {q["record_id"]: q for r in pf["markets"] for q in r["quotes"]}
    return r2, prev, qs


_VOLATILE = ("built_at", "as_of", "flag_on", "from")


@pytest.mark.parametrize("moved_line, would", [(20.5, 1), (19.5, 0)])
def test_board_preview_counts_what_the_rule_would_demote_with_the_flag_off(tmp_path, moved_line, would):
    r2, prev, qs = _build(tmp_path, moved_line)
    assert prev["flag_on"] is False and prev["rule"] == "mvlean-1" and prev["threshold"] == 0.75
    assert prev["lettered"] >= 1 and prev["would_lean"] == would
    assert qs[r2]["x"]["gr"] == "A" and "mr" not in qs[r2]["x"]       # flag off: the board itself is unchanged
    if would:
        ex = prev["examples"][0]
        assert (ex["record_id"], ex["side"], ex["line"], ex["open_line"], ex["mv"], ex["letter"]) == \
            (r2, "over", 20.5, 19.5, 1.0, "A")
        assert ex["player"] == "Fixture Forward" and ex["platform"] == "prizepicks" and ex["stat"] == "points"
        assert prev["by"]["letter"]["A"]["would_lean"] == 1 and prev["by"]["side"]["over"]["would_lean"] == 1
        assert prev["by"]["platform"]["prizepicks"]["would_lean"] == 1 and prev["by"]["stat"]["points"]["would_lean"] == 1
    else:
        assert prev["examples"] == [] and prev["by"]["letter"]["A"]["kept"] >= 1


def test_board_preview_is_the_same_with_the_rule_on_and_matches_mark_quote(tmp_path, monkeypatch):
    """With the rule on (FROM before the forecasts), the board demotes exactly the quotes the preview named, and the
    preview itself is unchanged (it reads gr0 of an mvlean-1 Lean, the letter before the rule)."""
    r2, off, _ = _build(tmp_path / "off", 20.5)
    monkeypatch.setenv("NBA_MVLEAN1", "1")
    monkeypatch.setenv("NBA_MVLEAN1_FROM", "2026-10-01T00:00:00Z")
    r2b, on, qs = _build(tmp_path / "on", 20.5)
    assert r2b == r2 and on["flag_on"] is True
    assert {k: v for k, v in on.items() if k not in _VOLATILE} == {k: v for k, v in off.items() if k not in _VOLATILE}
    demoted = {rid for rid, q in qs.items() if (q.get("x") or {}).get("mr") == "mvlean-1"}
    assert demoted == {e["record_id"] for e in on["examples"]} == {r2}


def test_preview_quote_guards_follow_mark_quote():
    opens = grade_rules.OpenLines()
    row = {"event_id": "e", "player_id": "p", "stat": "points"}
    opens._first[("e", "p", "points", "prizepicks")] = (19.5, "t", "f")
    q = {"platform": "prizepicks", "line": 20.5, "x": {"ln": "over", "gr": "B"}}
    assert grade_rules.preview_quote("nba", row, q, opens)["demote"] is True
    assert grade_rules.preview_quote("nfl", row, q, opens) is None                         # NBA only
    assert grade_rules.preview_quote("nba", row, dict(q, platform="fanduel"), opens) is None   # pick'em only
    assert grade_rules.preview_quote("nba", row, dict(q, x={"b": "side"}), opens) is None    # held
    assert grade_rules.preview_quote("nba", row, dict(q, x={"ln": "over", "gr": "Lean", "gr0": "A", "mw": "pb"}),
                                     opens) is None                                        # pb-1 Lean stays out
    assert grade_rules.preview_quote("nba", row, dict(q, x={"ln": "under", "gr": "A"}), opens)["demote"] is False
    exact = grade_rules.preview_quote("nba", row, dict(q, line=20.25), opens)
    assert exact["mv"] == 0.75 and exact["demote"] is False                                # strictly above 0.75
    none = grade_rules.preview_quote("nba", dict(row, stat="assists"), q, opens)
    assert none["open"] is None and none["demote"] is False                                # no open line: left alone


# --------------------------------------------------------------------------------------------- record half
def _rows():
    """Two props: one moved +1.0 toward Over since its open (A, win), one never moved (A, loss); one Under moved -1.0
    toward Under (B, loss); one outside the 14-day window."""
    out = []
    for i, (lines, lean, outcome, p, sa) in enumerate((
            ((20.5, 21.5), "over", "over", 0.70, "2026-11-20T05:00:00Z"),
            ((20.5, 20.5), "over", "under", 0.70, "2026-11-20T05:00:00Z"),
            ((20.5, 19.5), "under", "over", 0.57, "2026-11-19T05:00:00Z"),
            ((20.5, 21.5), "over", "over", 0.70, "2026-10-01T05:00:00Z"))):
        for j, ln in enumerate(lines):
            r = _rec(f"f{i}{j}", ln, f"2026-11-1{5 + j}T12:00:00Z", lean=lean, outcome=outcome, p=p, mean=24.0 if
                     lean == "over" else 17.0)
            r.update(player_id=f"p{i}", settled_at=sa, event_id=f"nba:espn:{i}")
            out.append(r)
    return out


def _block(acc=None):
    return results_public.league_block(None, "nba", "2026-11-21T00:00:00Z", iter(_rows()), mv_preview=acc)


def test_record_preview_counts_demoted_vs_kept_letters_in_the_window():
    acc = results_public._mv_record_preview("2026-11-21T00:00:00Z")
    assert acc.since == "2026-11-07T00:00:00Z"
    with_acc = _block(acc)
    res = acc.result()
    assert res["lettered"] == 3 and res["would_demote"] == 2                   # the October prop is outside the window
    assert res["demoted"]["all"] == {"n": 2, "wins": 1, "losses": 1, "pushes": 0, "hit_rate": 0.5}
    assert res["demoted"]["over"]["wins"] == 1 and res["demoted"]["under"]["losses"] == 1
    assert res["kept"]["all"]["losses"] == 1 and res["kept"]["over"]["n"] == 1
    assert res["by_letter"]["A"]["demoted"]["n"] == 1 and res["by_letter"]["B"]["demoted"]["n"] == 1
    assert with_acc == _block()                                                 # the public block is unchanged


def test_record_preview_baseline_is_the_first_shown_grade():
    r = _rec("x", 21.5, "2026-11-20T12:00:00Z", p=0.7)
    assert results_public.preview_letter("nba", r) == "A"
    assert results_public.preview_letter("nba", dict(r, calfb="cf")) == "Lean"           # cf-1 Lean stays Lean
    shown = {"grade": "B", "side": "over"}
    assert results_public.preview_letter("nba", dict(r, as_shown=shown)) == "B"          # sh-2: the letter shown
    lean = {"grade": "Lean", "side": "over", "mv_gr0": "A"}
    assert results_public.preview_letter("nba", dict(r, as_shown=lean)) == "A"          # mvlean-1 Lean: letter before
    assert results_public.preview_letter("nba", dict(r, status="void")) is None


def test_record_preview_file_is_written_beside_the_record(tmp_path):
    acc = results_public._mv_record_preview("2026-11-21T00:00:00Z")
    _block(acc)
    assert results_public.write_mv_record_preview(acc, "2026-11-21T00:00:00Z", tmp_path)
    d = json.loads(results_public.mv_preview_path(tmp_path).read_text(encoding="utf-8"))
    assert d["days"] == 14 and d["would_demote"] == 2 and d["flag_on"] is False
    assert results_public.write_mv_record_preview(None, "2026-11-21T00:00:00Z", tmp_path) is None


# --------------------------------------------------------------------------------------------- route
def test_route_is_admin_only_and_serves_both_files(tmp_path, monkeypatch):
    assert web.ROUTES["/api/sports/admin/mvlean_preview"] == ("sports.api_mvlean:admin", web.ADMIN, ("GET",))
    monkeypatch.setattr(snapshots, "snap_root", lambda base=None: tmp_path)
    code, body, _ = web.dispatch(web.Request(path="/api/sports/admin/mvlean_preview", role=web.MEMBER))
    assert code == 403
    code, body, _ = web.dispatch(web.Request(path="/api/sports/admin/mvlean_preview", role=web.ADMIN))
    d = json.loads(body)
    assert code == 200 and d["board"] == {"built": False} and d["record"] == {"built": False}
    assert d["rule"]["version"] == "mvlean-1" and d["rule"]["flag_on"] is False
    (tmp_path / "nba").mkdir()
    (tmp_path / "nba" / snapshots.MVLEAN_PREVIEW_FILE).write_text(json.dumps({"lettered": 7, "would_lean": 1}), "utf-8")
    acc = results_public._mv_record_preview("2026-11-21T00:00:00Z")
    _block(acc)
    results_public.write_mv_record_preview(acc, "2026-11-21T00:00:00Z")
    code, body, _ = web.dispatch(web.Request(path="/api/sports/admin/mvlean_preview", role=web.ADMIN))
    d = json.loads(body)
    assert d["board"]["would_lean"] == 1 and d["record"]["would_demote"] == 2
