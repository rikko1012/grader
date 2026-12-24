"""std-1 on the classic NBA / NFL pages: the quote says what the main board says, through the same functions, and q["x"] stays as it is."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import standard_line
import workspace_sports
from sports import snapshots, std_lines

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def live(monkeypatch):
    """As on the live services: the test suites start with these off."""
    for k in ("SCOUT_GRADE_EVERY", "SCOUT_STD_LINE", "SCOUT_LETTER_PAYS"):
        monkeypatch.setenv(k, "1")


def quote(app, line, gr="A", p=.63, v="standard", o=(1, 1), m=None, d=None, k=None, side="over", **x):
    q = {"r": f"offer:{app}:{line}", "p": app, "l": line, "v": v, "o": list(o),
         "x": {"v": "cf-2", "ln": side, "pl": p, "pd": p, **({"gr": gr} if gr else {}), **x}}
    for key, val in (("m", m), ("d", d), ("k", k)):
        if val:
            q[key] = list(val)
    return q


def test_only_the_standard_line_keeps_its_letter_and_a_low_payout_lowers_it():
    std, second, cheap = quote("prizepicks", 22.5), quote("underdog", 19.5, "A", .8, m=(.62, 1.4)), quote("underdog", 22.5, "A", .63, m=(.85, 1.1))
    before = json.dumps([std, second, cheap])
    assert std_lines.marks("nba", [std, second, cheap]) == [None, {"n": 22.5}, {"g": "C"}]
    assert json.dumps([std, second, cheap]) == before
    assert std_lines.marks("nba", [std]) == [None]
    held = quote("underdog", 19.5, None, b="cap", t="x")
    assert std_lines.marks("nba", [std, held]) == [None, None]


def test_the_switches(monkeypatch):
    qs = [quote("prizepicks", 22.5), quote("underdog", 19.5, m=(.62, 1.4)), quote("underdog", 22.5, m=(.85, 1.1))]
    monkeypatch.setenv("SCOUT_STD_LINE", "0")
    monkeypatch.setenv("SCOUT_LETTER_PAYS", "0")
    std_lines.stamp("nba", qs)
    assert not any("std" in q for q in qs)


def test_a_quote_reads_the_same_as_on_the_main_board():
    """The line's kind and each side's price: workspace_sports' own words for the same compact quote."""
    for q in (quote("prizepicks", 5.5), quote("prizepicks", 5.5, v="goblin", o=(1, 0)), quote("underdog", 5.5, m=(.8, 1.2)), quote("underdog", 5.5, v="one_sided", o=(1, 0)),
              quote("fanduel", 5.5, d=(1.9, 1.8)), quote("polymarket", 5.5, v="ladder_rung", k=(.4, .44)), quote("kalshi", 5.5, v="ladder_rung", k=(None, .44)),
              quote("bovada", 5.5, v="alternate", d=(1.4, 2.8))):
        rec = std_lines._rec("nba", q)
        got = rec["market"]["line_type"]
        assert got == workspace_sports.line_type_of(q), q
        for i, s in enumerate(("over", "under")):
            want = workspace_sports._side_prices(q, i)
            assert {k: pytest.approx(v) if isinstance(v, float) else v for k, v in want.items()} == rec["offer"][s], q
        assert standard_line.entry(rec)[0] == q["p"]


def test_the_mark_travels_with_the_compact_quote_and_an_error_changes_nothing(monkeypatch):
    raw = {"record_id": "r", "platform": "underdog", "line": 19.5, "variant": "standard", "sides": [], "last_seen_at": None, "source_updated_at": None, "gradable": True}
    assert snapshots.compact_quote(dict(raw, std={"n": 22.5}))["std"] == {"n": 22.5} and "std" not in snapshots.compact_quote(raw)
    monkeypatch.setattr(std_lines.grade_every, "for_slips", lambda *a: 1 / 0)
    qs = [quote("prizepicks", 22.5), quote("underdog", 19.5)]
    std_lines.stamp("nba", qs)
    assert not any("std" in q for q in qs)
    for name in ("snapshots.py", "sheets.py"):
        assert "std_lines.stamp(" in (ROOT / "sports" / name).read_text(encoding="utf-8")


def test_the_sports_service_starts_with_it_on():
    import scout_flags
    env = {}
    scout_flags.apply(scout_flags.SPORTS, env)
    assert env["SCOUT_GRADE_EVERY"] == "1"                             # without it grade_every.for_slips answers every row unchanged


def test_the_classic_slip_pool_reads_the_same_mark(monkeypatch):
    from sports import grade_rules
    from sports.slips import pool
    rows = [{"quotes": [{"record_id": "a", "x": {"gr": "A", "ln": "over"}, "std": {"n": 22.5}}, {"record_id": "b", "x": {"gr": "A", "ln": "over"}, "std": {"g": "C"}},
                        {"record_id": "c", "x": {"gr": "A", "ln": "over"}}, {"record_id": "d", "x": {"mr": 1, "gr": "Lean", "ln": "over"}, "std": {"n": 22.5}}]}]
    marks = grade_rules.marks_of(rows)
    assert marks == {"a": {"std": {"n": 22.5}}, "b": {"std": {"g": "C"}}, "d": {"gr": "Lean", "mr": 1, "ln": "over", "std": {"n": 22.5}}}
    monkeypatch.setattr(grade_rules, "marks", lambda lg: marks)
    assert [grade_rules.standard("nba", r) for r in ("a", "b", "c", None)] == [{"n": 22.5}, {"g": "C"}, {}, {}]
    assert [grade_rules.letter_for("nba", r, "over", "A") for r in "abc"] == ["A", "A", "A"]     # a tracked pick keeps the saved letter
    assert [pool._std_letter(grade_rules.standard("nba", r), "A") for r in "abc"] == [None, "C", "A"]
    assert pool._std_letter({"g": "C"}, "Lean") == "Lean" and pool._std_letter({"g": "C"}, None) is None
    assert "another line than the prop's standard one" in Path(pool.__file__).read_text(encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_classic_pages_read_it_once():
    src = (ROOT / "web/sports/app.js").read_text(encoding="utf-8")
    fn = src[src.index("  var STD_SKIP = "):src.index("  // rg-1 research grade of a quote: the server's letter")]
    doc = {"markets": [{"q": [quote("prizepicks", 22.5), dict(quote("underdog", 19.5, bp=1), std={"n": 22.5}), dict(quote("underdog", 22.5), std={"g": "Lean"})]}],
           "fc": {"a": {"std": 1, "x": 1}}}
    code = "var S={line:String};" + fn + "var d=" + json.dumps(doc) + ";stdLines(d);stdLines(null);console.log(JSON.stringify(d))"
    out = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    a, b, c = (q["x"] for q in out["markets"][0]["q"])
    assert a == doc["markets"][0]["q"][0]["x"] and c["gr"] == "Lean" and "b" not in c
    assert "gr" not in b and "bp" not in b and (b["b"], b["t"]) == ("std_line", "Standard line 22.5")
    assert src.count("stdLines(b);") == 1 and out["fc"] == doc["fc"]
