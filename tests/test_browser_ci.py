"""scripts/browser_ci.py: which test files need a browser job, and the CI gate that each one runs in exactly one.

Offline (no playwright): discovery reads source with ast, never imports it. The synthetic trees below pin each rule; the last
test runs the real gate on this checkout, so a browser file added to no job fails the offline suite too (the browser-ci-coverage
job runs the same check in seconds)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import browser_ci as bc  # noqa: E402

PW_TOP = 'import pytest\nsync_api = pytest.importorskip("playwright.sync_api")\n\n@pytest.fixture\ndef browser():\n    yield 1\n'
WORKFLOW = """name: x
jobs:
  offline-tests:
    runs-on: ubuntu-latest
    steps:
      - run: python -m pytest tests -q
  member-browser-tests:
    steps:
      - run: python -m playwright install --with-deps chromium
      - name: listed
        run: python -m pytest tests/test_listed_browser.py -q
  member-browser-tests-shards:
    name: shard-${{ matrix.shard }}
    strategy:
      matrix:
        shard: [1, 2]
    steps:
      - run: python -m playwright install --with-deps chromium
      - run: |
          files=$(python scripts/browser_ci.py files --shard ${{ matrix.shard }})
          python -m pytest $files -q
"""


def tree(tmp_path, files, manifest=None, workflow=WORKFLOW):
    for rel, src in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src, encoding="utf-8")
    for d in ("tests", "sports/tests"):
        (tmp_path / d / "__init__.py").parent.mkdir(parents=True, exist_ok=True)
    wf = tmp_path / bc.WORKFLOW
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.write_text(workflow, encoding="utf-8")
    (tmp_path / bc.MANIFEST).write_text(json.dumps(manifest or {"shards": {}, "excluded": {}}), encoding="utf-8")
    return tmp_path


def test_module_level_playwright_and_everything_that_imports_it(tmp_path):
    root = tree(tmp_path, {
        "tests/test_base_browser.py": PW_TOP,
        "tests/test_uses_fixture.py": "from tests.test_base_browser import browser  # noqa\n\ndef test_a(browser):\n    pass\n",
        "tests/test_second_hop.py": "from tests.test_uses_fixture import browser  # noqa\n",
        "tests/test_offline.py": "import json\n\ndef test_b():\n    assert json\n",
    })
    found = bc.discover(root)
    assert found["tests/test_base_browser.py"] == "imports playwright at module level"
    assert "tests/test_base_browser.py" in found["tests/test_uses_fixture.py"]
    assert "skipped offline at import" in found["tests/test_second_hop.py"]
    assert "tests/test_offline.py" not in found


def test_helper_borrowed_inside_a_test_counts(tmp_path):
    """A test that imports a helper from a browser module inside its body is skipped offline when it runs (the import runs the
    module's importorskip): it ran nowhere before, so it needs a browser job."""
    root = tree(tmp_path, {
        "tests/test_base_browser.py": PW_TOP + "\ndef source():\n    return 1\n",
        "tests/test_borrows.py": "def test_c():\n    from tests.test_base_browser import source\n    assert source() == 1\n",
    })
    assert "inside a test" in bc.discover(root)["tests/test_borrows.py"]


def test_function_level_playwright_fixtures_and_shared_helpers(tmp_path):
    root = tree(tmp_path, {
        "sports/tests/test_ui_flows.py": 'import pytest\n\n@pytest.fixture\ndef pw():\n    sync = pytest.importorskip("playwright.sync_api")\n    yield sync\n',
        "sports/tests/test_ui_table.py": "from sports.tests.test_ui_flows import pw  # noqa\n",
        "tests/load_fixture.py": "def page():\n    from playwright.sync_api import sync_playwright\n    return sync_playwright\n",
        "tests/test_load700.py": "from tests import load_fixture as lf\n\ndef test_d():\n    assert lf\n",
        "tests/test_mixed.py": "from tests.test_load700 import test_d  # noqa\n",
    })
    found = bc.discover(root)
    assert found["sports/tests/test_ui_flows.py"] == "uses playwright inside a test or fixture"
    assert "sports/tests/test_ui_flows.py" in found["sports/tests/test_ui_table.py"]
    assert "tests/load_fixture.py" in found["tests/test_load700.py"]      # through a shared helper module
    assert "tests/test_mixed.py" not in found                             # not through a test module's offline helper
    assert "tests/load_fixture.py" not in found                           # helpers are not collected test files


def test_conftest_screenshot_switch_is_not_a_source(tmp_path):
    root = tree(tmp_path, {
        "tests/conftest.py": "def fonts():\n    from playwright.sync_api import Page\n    return Page\n",
        "tests/test_reads_conftest.py": "from tests.conftest import fonts  # noqa\n",
        "tests/test_named_browser.py": "def test_e():\n    pass\n",
    })
    found = bc.discover(root)
    assert "tests/test_reads_conftest.py" not in found
    assert found["tests/test_named_browser.py"] == "named *_browser.py"


def test_workflow_parse_reads_only_browser_jobs_and_the_matrix():
    jobs = bc.workflow_jobs(WORKFLOW)
    assert not jobs["offline-tests"]["browser"]
    assert jobs["member-browser-tests"]["browser"] and jobs["member-browser-tests"]["files"] == ["tests/test_listed_browser.py"]
    assert bc.matrix_shards(jobs[bc.SHARD_JOB]["text"]) == ["1", "2"]


BASE = {"tests/test_base_browser.py": PW_TOP, "tests/test_listed_browser.py": "from tests.test_base_browser import browser  # noqa\n"}


def test_check_passes_when_every_file_has_one_place(tmp_path):
    root = tree(tmp_path, dict(BASE, **{"tests/test_skips_browser.py": "def test_f():\n    pass\n"}),
                {"shards": {"1": ["tests/test_base_browser.py"], "2": ["tests/test_skips_browser.py"]}, "excluded": {}})
    assert bc.check(root) == []


@pytest.mark.parametrize("manifest, needle", [
    ({"shards": {"1": [], "2": ["tests/test_listed_browser.py"]}, "excluded": {}}, "in no browser job"),
    ({"shards": {"1": ["tests/test_base_browser.py"], "2": ["tests/test_listed_browser.py"]}, "excluded": {}}, "listed 2 times"),
    ({"shards": {"1": ["tests/test_base_browser.py"], "2": ["tests/test_gone_browser.py"]}, "excluded": {}}, "does not exist"),
    ({"shards": {"1": ["tests/test_base_browser.py"]}, "excluded": {}}, "matrix shards"),
    ({"shards": {"1": ["tests/test_base_browser.py"], "2": ["x"]}, "excluded": {}}, "does not exist"),
    ({"shards": {"1": ["tests/test_base_browser.py"], "2": []}, "excluded": {"tests/test_base_browser.py": "needs X"}},
     "without a reason"),
])
def test_check_names_each_problem(tmp_path, manifest, needle):
    root = tree(tmp_path, BASE, manifest)
    assert any(needle in p for p in bc.check(root)), bc.check(root)


def test_excluding_an_offline_file_is_refused(tmp_path):
    root = tree(tmp_path, dict(BASE, **{"tests/test_offline.py": "def test_g():\n    pass\n"}),
                {"shards": {"1": ["tests/test_base_browser.py"], "2": []},
                 "excluded": {"tests/test_offline.py": "not a browser file at all, should not be here"}})
    assert any("not a browser test file" in p for p in bc.check(root))


def test_known_failing_tests_are_deselected_in_their_shard_only(tmp_path):
    root = tree(tmp_path, dict(BASE, **{"tests/test_skips_browser.py": "def test_f():\n    pass\n"}),
                {"shards": {"1": ["tests/test_base_browser.py"], "2": ["tests/test_skips_browser.py"]}, "excluded": {},
                 "known_failing": {"tests/test_skips_browser.py::test_f[360-/?view=classic#board]":
                                   "fails on ubuntu CI run 1 on main abc123: 5 px overflow; log ci_r1/x.xml"}})
    assert bc.check(root) == []
    assert bc.shard_args("1", root) == ["tests/test_base_browser.py"]
    assert bc.shard_args("2", root) == ["tests/test_skips_browser.py", "--deselect",
                                        "tests/test_skips_browser.py::test_f[360-/?view=classic#board]"]
    assert bc.shard_args("3", root) is None


@pytest.mark.parametrize("nodeid, reason, needle", [
    ("tests/test_listed_browser.py::test_a", "fails on ubuntu CI run 1, see log", "not a test id in a shard file"),
    ("tests/test_base_browser.py", "fails on ubuntu CI run 1, see log", "not a test id in a shard file"),
    ("tests/test_base_browser.py::test_a", "flaky", "no reason"),
])
def test_known_failing_needs_a_shard_test_id_and_a_reason(tmp_path, nodeid, reason, needle):
    """test_listed_browser.py runs in member-browser-tests (a fixed list): a shard cannot deselect there."""
    root = tree(tmp_path, dict(BASE, **{"tests/test_skips_browser.py": "def test_f():\n    pass\n"}),
                {"shards": {"1": ["tests/test_base_browser.py"], "2": ["tests/test_skips_browser.py"]},
                 "excluded": {}, "known_failing": {nodeid: reason}})
    assert any(needle in p for p in bc.check(root)), bc.check(root)


def test_this_checkout_every_browser_file_runs_in_exactly_one_job():
    assert bc.check() == []
