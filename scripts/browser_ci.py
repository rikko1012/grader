"""Browser-test coverage accounting for CI (.github/workflows/lol-full-history.yml).

Playwright is not installed in the offline test jobs, so every test that needs it is skipped there. Such a test runs only if a
job that installs Chromium names its file. Until 2026-12-09 those jobs ran hand-kept file lists, and about 90 browser files
were in none of them, so their regressions went unseen.

A test file needs a browser job when any of these holds (found statically, no imports run):
  * it imports playwright, or calls pytest.importorskip("playwright...") (module level or inside a test / fixture);
  * it imports, at any level, a module whose import already needs playwright (tests/test_upgrade_browser.py skips at import,
    so every file that takes its `browser` / `env` fixtures is skipped offline too, even one that only borrows a helper);
  * it imports anything from a module that uses playwright inside a function (a shared fixture or helper);
  * its name ends in _browser.py.
Each such file must be in exactly one place: an existing browser job's file list, a shard in tests/browser_ci_manifest.json
(run by the member-browser-tests-shards matrix job), or the manifest's "excluded" map with a reason. A single test that fails
on main and cannot be fixed test-only goes in "known_failing" (test id -> what fails, where seen, log): its shard deselects
just that test, so the rest of the file keeps running. Nothing is xfailed or loosened.

usage:
  python scripts/browser_ci.py check            exit 1 when a browser file is in no job, twice, stale, or the matrix drifts
  python scripts/browser_ci.py list [--json]    every browser file, why it is one, and where it runs
  python scripts/browser_ci.py files --shard N  the shard's files, space separated (the matrix job's pytest arguments)
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DIRS = ("tests", "sports/tests", "lol/tests", "gradecore/tests")
WORKFLOW = ".github/workflows/lol-full-history.yml"
MANIFEST = "tests/browser_ci_manifest.json"
SHARD_JOB = "member-browser-tests-shards"


# ---------------------------------------------------------------- discovery

def _is_pw(node: ast.AST) -> bool:
    if isinstance(node, ast.Import):
        return any(a.name.split(".")[0] == "playwright" for a in node.names)
    if isinstance(node, ast.ImportFrom):
        return node.level == 0 and (node.module or "").split(".")[0] == "playwright"
    if isinstance(node, ast.Call):
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
        if name == "importorskip" and node.args and isinstance(node.args[0], ast.Constant):
            return str(node.args[0].value).split(".")[0] == "playwright"
    return False


def _import_time_nodes(body):
    """Nodes that run when the module is imported: everything except function bodies (decorators and class bodies run)."""
    for n in body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in n.decorator_list:
                yield from ast.walk(d)
            for d in n.args.defaults + n.args.kw_defaults:
                if d is not None:
                    yield from ast.walk(d)
            continue
        if isinstance(n, ast.ClassDef):
            for d in n.decorator_list + n.bases:
                yield from ast.walk(d)
            yield from _import_time_nodes(n.body)
            continue
        stack = [n]
        while stack:
            x = stack.pop()
            yield x
            stack.extend(c for c in ast.iter_child_nodes(x) if not isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)))


def _modules_of(node: ast.AST, package: str) -> set[str]:
    """Dotted module names an import statement may load (for `from a import b`, both a and a.b)."""
    if isinstance(node, ast.Import):
        return {a.name for a in node.names}
    if isinstance(node, ast.ImportFrom):
        base = node.module or ""
        if node.level:
            parts = package.split(".")
            parts = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
            base = ".".join(p for p in parts + ([node.module] if node.module else []) if p)
        return {base} | {f"{base}.{a.name}" for a in node.names if a.name != "*"}
    return set()


class Module:
    def __init__(self, path: str, tree: ast.Module):
        self.path = path
        package = path.rsplit("/", 1)[0].replace("/", ".")
        self.top_pw = self.any_pw = False
        self.top_imports: set[str] = set()
        self.all_imports: set[str] = set()
        for n in _import_time_nodes(tree.body):
            self.top_pw |= _is_pw(n)
            self.top_imports |= _modules_of(n, package)
        for n in ast.walk(tree):
            self.any_pw |= _is_pw(n)
            self.all_imports |= _modules_of(n, package)


def _py_files(root: Path):
    for d in TEST_DIRS:
        base = root / d
        if base.is_dir():
            for p in sorted(base.rglob("*.py")):
                if "__pycache__" not in p.parts:
                    yield p.relative_to(root).as_posix()


def discover(root: Path = ROOT) -> dict[str, str]:
    """{test file: why it needs a browser job} for every collected test file (test_*.py) that does."""
    mods: dict[str, Module] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        for rel in _py_files(root):
            mods[rel[:-3].replace("/", ".")] = Module(rel, ast.parse((root / rel).read_text(encoding="utf-8"), rel))

    # conftest.py loads playwright only behind V3_FONTS=1 (a screenshot switch); it is not a source for its importers.
    def source(name):
        return not name.endswith(".conftest")

    # 1. skipped at import: playwright at module level, or a module-level import of a module that is skipped at import
    at_import = {name: "imports playwright at module level" for name, m in mods.items() if m.top_pw and source(name)}
    changed = True
    while changed:
        changed = False
        for name, m in mods.items():
            hit = sorted(i for i in m.top_imports if i in at_import and i != name)
            if name not in at_import and hit:
                at_import[name] = f"skipped offline at import: imports {mods[hit[0]].path}"
                changed = True
    # 2. playwright inside a function: its own tests/fixtures, or an import (any level) of a module skipped at import or of a
    #    module that defines playwright fixtures / helpers. It spreads further only through shared non-test helper modules
    #    (tests/held_load_fixture.py), not through test modules that merely share an offline helper.
    direct = {name for name, m in mods.items() if m.any_pw and source(name)}
    anywhere: dict[str, str] = {}
    changed = True
    while changed:
        changed = False
        helpers = {n for n in anywhere if not n.rsplit(".", 1)[-1].startswith("test_")}
        for name, m in mods.items():
            if name in at_import or name in anywhere or not source(name):
                continue
            if name in direct:
                anywhere[name] = "uses playwright inside a test or fixture"
            else:
                hit = sorted(i for i in m.all_imports if i != name and (i in at_import or i in direct or i in helpers))
                if not hit:
                    continue
                why = "skips offline when it runs" if hit[0] in at_import else "needs playwright"
                anywhere[name] = f"imports from {mods[hit[0]].path} inside a test ({why})" if hit[0] not in m.top_imports \
                    else f"imports from {mods[hit[0]].path}, which {why}"
            changed = True
    found = {mods[n].path: why for n, why in {**anywhere, **at_import}.items()}
    for name, m in mods.items():
        if m.path.endswith("_browser.py"):
            found.setdefault(m.path, "named *_browser.py")
    return {p: why for p, why in sorted(found.items()) if p.rsplit("/", 1)[-1].startswith("test_")}


# ---------------------------------------------------------------- where each file runs

_PATH = re.compile(r"(?<![\w/.])((?:%s)/[\w/.-]+?\.py)\b" % "|".join(re.escape(d) for d in TEST_DIRS))


def workflow_jobs(text: str) -> dict[str, dict]:
    """{job id: {"browser": installs chromium, "files": test files its pytest lines name, "text": job block}}"""
    jobs: dict[str, dict] = {}
    in_jobs, cur = False, None
    for line in text.splitlines():
        if re.match(r"^jobs:\s*$", line):
            in_jobs = True
            continue
        if in_jobs and re.match(r"^\S", line):
            in_jobs = False
        if not in_jobs:
            continue
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*(#.*)?$", line)
        if m:
            cur = jobs.setdefault(m.group(1), {"browser": False, "files": [], "text": ""})
            continue
        if cur is not None:
            cur["text"] += line + "\n"
    for j in jobs.values():
        j["browser"] = "playwright install" in j["text"]
        for line in j["text"].splitlines():
            if "pytest" in line and not line.lstrip().startswith("#"):
                j["files"] += _PATH.findall(line)
    return jobs


def matrix_shards(job_text: str) -> list[str]:
    m = re.search(r"^\s+shard:\s*\[([^\]]*)\]", job_text, re.M)
    return [s.strip().strip("'\"") for s in m.group(1).split(",") if s.strip()] if m else []


def load_manifest(root: Path = ROOT) -> dict:
    return json.loads((root / MANIFEST).read_text(encoding="utf-8"))


def placements(root: Path = ROOT) -> tuple[dict[str, list[str]], dict, dict]:
    """({file: [places it runs or is excluded]}, workflow jobs, manifest)."""
    jobs = workflow_jobs((root / WORKFLOW).read_text(encoding="utf-8"))
    man = load_manifest(root)
    where: dict[str, list[str]] = {}
    for jid, j in jobs.items():
        if j["browser"]:
            for f in j["files"]:
                where.setdefault(f, []).append(jid)
    for sid, files in man.get("shards", {}).items():
        for f in files:
            where.setdefault(f, []).append(f"{SHARD_JOB} shard {sid}")
    for f in man.get("excluded", {}):
        where.setdefault(f, []).append("excluded")
    return where, jobs, man


def check(root: Path = ROOT) -> list[str]:
    """Every problem found; empty when each browser file runs (or is excluded with a reason) exactly once."""
    problems: list[str] = []
    found = discover(root)
    where, jobs, man = placements(root)
    for f, why in found.items():
        places = where.get(f, [])
        if not places:
            problems.append(f"{f}: in no browser job ({why}). Add it to a shard in {MANIFEST} "
                            f"(or to 'excluded' with the reason it cannot run in CI).")
        elif len(places) > 1:
            problems.append(f"{f}: listed {len(places)} times ({', '.join(places)}); keep exactly one.")
    for f, places in sorted(where.items()):
        if not (root / f).is_file():
            problems.append(f"{f}: listed in {', '.join(places)} but the file does not exist.")
        elif f not in found and "excluded" in places:
            problems.append(f"{f}: excluded in {MANIFEST} but not a browser test file; drop the entry.")
    for f, reason in man.get("excluded", {}).items():
        if not isinstance(reason, str) or len(reason.strip()) < 15:
            problems.append(f"{f}: excluded without a reason (say why it cannot run in CI and what would let it).")
    shard_job = jobs.get(SHARD_JOB)
    want = sorted(man.get("shards", {}), key=str)
    if want and shard_job is None:
        problems.append(f"{MANIFEST} has shards but {WORKFLOW} has no {SHARD_JOB} job.")
    elif shard_job is not None:
        got = matrix_shards(shard_job["text"])
        if sorted(got, key=str) != want:
            problems.append(f"{SHARD_JOB} matrix shards {got} != manifest shards {want}.")
        if not shard_job["browser"]:
            problems.append(f"{SHARD_JOB} does not install chromium (playwright install).")
        if "browser_ci.py files --shard" not in shard_job["text"]:
            problems.append(f"{SHARD_JOB} does not take its files from scripts/browser_ci.py files --shard.")
    for sid, files in man.get("shards", {}).items():
        if not files:
            problems.append(f"shard {sid} is empty.")
    sharded = {f for files in man.get("shards", {}).values() for f in files}
    for nodeid, reason in man.get("known_failing", {}).items():
        f = nodeid.split("::", 1)[0]
        if "::" not in nodeid or f not in sharded:
            problems.append(f"known_failing {nodeid}: not a test id in a shard file (only shard jobs deselect).")
        if not isinstance(reason, str) or len(reason.strip()) < 15:
            problems.append(f"known_failing {nodeid}: no reason (say what fails, where it was seen, and the log).")
    return problems


def shard_args(shard: str, root: Path = ROOT) -> list[str] | None:
    """pytest arguments for one shard: its files, then --deselect for each known-failing test in them (reason in the manifest)."""
    man = load_manifest(root)
    files = man.get("shards", {}).get(shard)
    if not files:
        return None
    args = list(files)
    for nodeid in sorted(man.get("known_failing", {})):
        if nodeid.split("::", 1)[0] in files:
            args += ["--deselect", nodeid]
    return args


# ---------------------------------------------------------------- cli

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    lp = sub.add_parser("list")
    lp.add_argument("--json", action="store_true")
    fp = sub.add_parser("files")
    fp.add_argument("--shard", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "files":
        args = shard_args(a.shard)
        if not args:
            print(f"no shard {a.shard!r} in {MANIFEST}", file=sys.stderr)
            return 2
        bad = [x for x in args if any(c.isspace() or c in "'\"$`" for c in x)]
        if bad:
            print(f"unsafe test id for the shell: {bad[0]!r}", file=sys.stderr)
            return 2
        print(" ".join(args))
        return 0
    if a.cmd == "list":
        found = discover()
        where, _, _ = placements()
        rows = [{"file": f, "why": why, "runs_in": where.get(f, [])} for f, why in found.items()]
        if a.json:
            print(json.dumps(rows, indent=1))
        else:
            for r in rows:
                print(f"{', '.join(r['runs_in']) or 'NO JOB':<40} {r['file']:<62} {r['why']}")
            print(f"{len(rows)} browser test files, {sum(1 for r in rows if not r['runs_in'])} in no job")
        return 0
    problems = check()
    for p in problems:
        print("browser CI coverage:", p)
    if not problems:
        found = discover()
        print(f"browser CI coverage: ok, {len(found)} browser test files, each in exactly one job or excluded with a reason")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
