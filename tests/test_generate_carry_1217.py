"""Auto-build audit 2026-12-17 (items 1-3): web/upgrade.js generateBatch dropped slips that had already passed recheck when its second ask
was refused (429 / 503 / network), threw passed slips away between asks on batches over 8, and spent rechecks on props the member
already tracks. The real function runs in node against a stub server whose batches are fixed by its inputs."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")
SRC = (Path(__file__).resolve().parent.parent / "web" / "upgrade.js").read_text(encoding="utf-8")
SOURCE = SRC[SRC.index("  const GEN_ROUNDS"):SRC.index("  async function useGenerated")]

HARNESS = r"""
const S = %s;
const PLATFORMS = { prizepicks: { types: [["power", "Power"], ["flex", "Flex"]] } };
const offerKey = (b, r) => b + "|" + r, idem = () => "id" + Math.random(), isObj = (v) => !!v && typeof v === "object" && !Array.isArray(v);
const N = S.pool || 60, recs = new Map();
for (let i = 0; i < N; i++) recs.set("prizepicks|r" + i, { i, offer: { line: 20.5, revision: "v1", over: { offered: true } }, event: { id: "e" + i }, market: { stat: "kills", period: "m" }, player: { key: "p" + i } });
const R = { boards: { nba: { recs } } };
const makeLeg = (r, side) => ({ id: "r" + r.i + "|" + side, sport: "nba", book: "prizepicks", row_id: "r" + r.i, side, line: r.offer.line, rev: r.offer.revision, event_id: r.event.id, player_key: r.player.key, stat: "kills", period: "m" });
const wireLeg = (l) => l;
const asks = []; let checks = 0, gen = 0;
async function loadBoard() { if (S.moved) for (const i of S.moved) recs.get("prizepicks|r" + i).offer = { line: 21.5, revision: "v2", over: { offered: true } }; }
const fail = (status) => { const e = new Error("x"); if (status) e.status = status; e.doc = {}; return e; };
async function api(path, body) {
  if (path.startsWith("generate?")) {
    gen++;
    const q = Object.fromEntries(new URLSearchParams(path.slice(9)));
    asks.push(q);
    if (S.refuse_gen && gen >= S.refuse_gen) throw fail(S.status);
    const out = new Set((q.exclude || "").split(",")), free = [...recs.values()].filter((r) => !out.has("prizepicks|r" + r.i + "|over")), k = +q.picks, slips = [];
    /* batches shift when a leg is left out, as the real builder's do */
    for (let n = 0; n < +q.slips && (n + 1) * k <= free.length; n++) slips.push({ legs: free.slice(n * k, (n + 1) * k).map((r) => ({ sport: "nba", book: "prizepicks", row_id: "r" + r.i, side: "over", line: r.offer.line, rank: 1 })), why: "" });
    return { version: "sq-1", slips, shortage: slips.length < +q.slips ? "short" : null, pool: { legs: free.length, matches: 9, markets: [] } };
  }
  checks++;
  if (S.refuse_check && checks >= S.refuse_check) throw fail(429);
  const legs = {}; let ok = true;
  for (const l of body.legs) { const bad = (S.bad || []).includes(+l.row_id.slice(1)); legs[l.id] = bad ? { ok: false, problems: [{ code: "gone", text: "This line is no longer on the board." }] } : { ok: true }; if (bad) ok = false; }
  return { legs, entries: { prizepicks: { ok } } };
}
%s
const tracked = S.tracked ? (l) => S.tracked.includes(+l.row_id.slice(1)) : undefined;
generateBatch([], Object.assign({ platform: "prizepicks", count: 12, size: 3, entryType: "power", mix: "any", games: "spread", sports: ["nba"] }, S.opts), null, tracked)
  .then((b) => console.log(JSON.stringify({ slips: b.slips.map((s) => s.legs.map((l) => +l.row_id.slice(1))), note: b.note, gen, checks, asks })))
  .catch((e) => console.log(JSON.stringify({ error: String(e.message), gen, checks, asks })));
"""


def run(**scenario):
    out = subprocess.run([NODE, "-e", HARNESS % (json.dumps(scenario), SOURCE)], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("status,words", [(429, "limited number of batches a minute"), (503, "could not build the rest"), (0, "could not build the rest")])
def test_a_refused_second_ask_keeps_the_slips_that_passed(status, words):
    got = run(bad=[4], refuse_gen=2, status=status, opts={"count": 8})
    assert "error" not in got and len(got["slips"]) == 7 and got["gen"] == 2, got          # no retry loop
    assert got["note"].startswith("1 of 8 slips is missing. ") and words in got["note"]


def test_a_refused_first_ask_is_still_an_error():
    assert "error" in run(refuse_gen=1, status=429)


@pytest.mark.parametrize("opts", [{}, {"size": 4}, {"noRepeatProps": True}, {"noRepeatProps": True, "noRepeatPlayers": True}])
def test_twelve_slips_with_one_refused_leg_still_give_twelve(opts):
    got = run(bad=[1], opts=opts)
    assert len(got["slips"]) == 12 and got["checks"] <= 16 and got["note"] == "", got
    assert len({tuple(sorted(s)) for s in got["slips"]}) == 12 and all(1 not in s for s in got["slips"])
    if opts.get("noRepeatProps"):
        legs = [i for s in got["slips"] for i in s]
        assert len(legs) == len(set(legs)) and got["asks"][1]["slips"] == "1"              # only the missing one is asked for


def test_a_refused_recheck_keeps_what_passed_and_says_how_many_are_missing():
    got = run(refuse_check=6)
    assert len(got["slips"]) == 5 and got["note"] == "7 of 12 slips are missing. Grader checks a limited number of slips a minute. Generate again in a minute for the rest."


def test_a_kept_slip_whose_line_moved_before_the_second_ask_is_checked_again():
    got = run(bad=[4], moved=[0], opts={"count": 4})
    assert len(got["slips"]) == 4 and len({tuple(s) for s in got["slips"]}) == 4
    assert got["checks"] > 5                                                              # slip 0-1-2 was kept at 20.5, then rechecked at 21.5


def test_tracked_props_cost_no_recheck():
    got = run(tracked=[0, 5], opts={"count": 8})
    assert len(got["slips"]) == 8 and got["checks"] == 8 and all(not {0, 5} & set(s) for s in got["slips"]), got
    assert "prizepicks|r0|over" in got["asks"][1]["exclude"] and "exclude" not in got["asks"][0]      # the first ask stays the shared one


def test_a_tracked_pick_cannot_anchor_a_batch():
    got = run(tracked=[0], opts={"around": "nba|prizepicks|r0"})
    assert "already track that pick" in got["error"] and got["checks"] == 0
