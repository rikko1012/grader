"""Audit 2026-11-28: web/upgrade.js generateBatch left a valid top leg out of the whole batch when the page's own board copy was older
than the server pool (a row the page had not loaded yet, or a stale rev / shown chance that recheck answers with moved /
display_mismatch). The real function runs in node with a stub API and board: such a leg is re-asked once after the board reloads.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")
SRC = (Path(__file__).resolve().parent.parent / "web" / "upgrade.js").read_text(encoding="utf-8")


def _generate_batch_source():
    # generateBatch also checks the service clock and event lock when a
    # board-priced stake has a deadline. Include the shipped checks in Node.
    return "\n".join(SRC[SRC.index(start):SRC.index(end)] for start, end in (
        ("  let SKEW = 0;", "  window.scoutNow = serverNow;"),
        ("  const locks = new WeakMap();", "  const startWord ="),
        ("  function stakeExpired(", "  const gaRow ="),
        ("  const GEN_ROUNDS", "  async function useGenerated"),
    ))


HARNESS = r"""
const SCENARIO = %(scenario)s;
const PLATFORMS = { prizepicks: { types: [["power", "Power"], ["flex", "Flex"]] } };
const offerKey = (b, r) => b + "|" + r;
const idem = () => "id" + Math.random();
const isObj = (v) => !!v && typeof v === "object" && !Array.isArray(v);   // web/upgrade.js file scope, outside the slice
// Carry the same line and offered-side fields as the real member board.
const row = (id, rev) => ({id, rev, offer: {line: 20.5, revision: rev, under: {offered: true}}});
const page = new Map(SCENARIO.page.map((r) => [offerKey("prizepicks", r), row(r, "old")]));
const R = { boards: { nba: { recs: page } } };
const makeLeg = (rec, side) => ({ id: rec.id + "|" + side, row_id: rec.id, rev: rec.rev, side });
const wireLeg = (l) => l;
const asked = [];
let reloads = 0;
async function loadBoard() { reloads++; for (const r of SCENARIO.later) page.set(offerKey("prizepicks", r), row(r, "new")); }
async function api(path, body) {
  if (path.startsWith("generate?")) {
    const q = new URLSearchParams(path.slice(9));
    const ex = new Set((q.get("exclude") || "").split(",").filter(Boolean));
    asked.push([...ex]);
    const legs = SCENARIO.slip.filter((r) => !ex.has("prizepicks|" + r + "|under"));
    const slips = legs.length === SCENARIO.slip.length ? [{ legs: legs.map((r) => ({ sport: "nba", book: "prizepicks", row_id: r, side: "under", line: SCENARIO.missing_line ? undefined : 20.5, rank: 1, record: "" })), why: "", expires_at: SCENARIO.expires_at }] : [];
    return { version: "sq-1", slips, shortage: slips.length ? null : "short", pool: { legs: 2, matches: 2, markets: [] } };
  }
  if (path === "recheck") {
    const legs = {};
    for (const l of body.legs) {
      const ok = !(SCENARIO.stale_rev && l.rev === "old");
      legs[l.id] = ok ? { ok: true } : { ok: false, problems: [{ code: "display_mismatch", swap: true, text: "changed" }] };
    }
    return { legs, entries: { prizepicks: { ok: true } } };
  }
  throw new Error("unexpected " + path);
}
%(source)s
generateBatch([], { platform: "prizepicks", count: 1, size: 2, entryType: "power", mix: "any", games: "spread", sports: ["nba"] })
  .then((b) => console.log(JSON.stringify({ picked: b.slips.length, asked, reloads, note: b.note, expires: b.slips.map((x) => x.expires_at) })))
  .catch((e) => console.log(JSON.stringify({ error: String(e) })));
"""


def run(scenario):
    js = HARNESS % {"scenario": json.dumps(scenario), "source": _generate_batch_source()}
    out = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_leg_the_page_has_not_loaded_yet_is_asked_again_after_the_reload():
    got = run({"page": ["a"], "later": ["b"], "slip": ["a", "b"], "stale_rev": False})
    assert got.get("picked") == 1, got
    assert got["asked"][1] == [], got                       # round 2 does not leave the unloaded leg out


def test_a_leg_whose_page_copy_was_out_of_date_is_rechecked_after_the_reload():
    got = run({"page": ["a", "b"], "later": ["a", "b"], "slip": ["a", "b"], "stale_rev": True})
    assert got.get("picked") == 1, got


def test_a_leg_that_fails_again_on_the_reloaded_board_is_left_out():
    got = run({"page": ["a"], "later": [], "slip": ["a", "b"], "stale_rev": False})
    assert got.get("picked") == 0 and "prizepicks|b|under" in got["asked"][-1], got


def test_a_generated_leg_without_an_exact_line_is_never_substituted():
    got = run({"page": ["a", "b"], "later": ["a", "b"], "slip": ["a", "b"], "missing_line": True})
    assert got.get("picked") == 0 and "prizepicks|a|under" in got["asked"][-1], got


def test_a_generated_slip_keeps_the_servers_price_expiry():
    """ar-r2 glue: the server's per-slip expires_at (ev-slips) reaches the saved batch, so upgrade-ev.js uses the server's expiry;
    a plain generate slip (no expires_at) carries null and upgrade-ev.js falls back to its own board rule."""
    at = "2026-11-30T12:05:00+00:00"
    got = run({"page": ["a", "b"], "later": [], "slip": ["a", "b"], "stale_rev": False, "expires_at": at})
    assert got.get("picked") == 1 and got["expires"] == [at], got
    got = run({"page": ["a", "b"], "later": [], "slip": ["a", "b"], "stale_rev": False})
    assert got.get("picked") == 1 and got["expires"] == [None], got
