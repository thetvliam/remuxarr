"""
Every process a test run starts gets a run directory of its own.

tests/conftest.py makes a directory for the database and TEMP_DIR and
writes both paths into the environment with setdefault, so that a path
configured in the environment wins. A process started from a test run
inherits what the parent's conftest wrote, and setdefault took those
inherited paths for configured ones. Every pytest-xdist worker then shared
the controller's database, deleting it as each one started, and staged its
first revert as the same revert_1.remuxarr_tmp as the others: run with -n,
revert and job tests failed on missing staging files, on mkvpropedit
refusing a staging file, and on jobs left pending. The collect-only run in
test_deployment_config deleted the parent run's database the same way.

These tests start real child interpreters and import tests.conftest in
them, as an xdist worker or a child pytest does, because the defect only
exists across a process boundary: inside one process every path is the one
this run's own conftest wrote, whatever the code does.

Each child starts from an environment without the run paths or the owner
record, as a top-level pytest command does, so the result does not depend
on how this run itself was started.

Verified by mutation, 4 applied, 4 killed, each first run against the whole
suite without this module and surviving it:
- an inherited path never dropped, so a child keeps the parent's directory
  (killed by the first test);
- the owner never recorded, so the next process has nothing to compare
  with (first test);
- configured paths dropped as well as inherited ones (second test);
- the drop applied within one process too, so the second import moves the
  paths to its own directory (third test).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_PATHS = ("REMUXARR_DATABASE_PATH", "REMUXARR_TEMP_DIR")
_OWNER = "PYTEST_REMUXARR_RUN_DIR"

# Imports conftest, records the paths it leaves in the environment, then
# starts a second interpreter with that environment and runs REPORT in it.
# -c rather than a script file, so that the working directory (the
# repository) is on sys.path and `import tests.conftest` resolves.
_REPORT = (
    "import json, os, tests.conftest\n"
    f"print(json.dumps({{k: os.environ.get(k) for k in {_PATHS!r}}}))\n"
)
_PARENT = (
    "import json, os, subprocess, sys\n"
    "import tests.conftest\n"
    f"mine = {{k: os.environ.get(k) for k in {_PATHS!r}}}\n"
    "child = subprocess.run([sys.executable, '-c', sys.argv[1]],\n"
    "                       capture_output=True, text=True, check=True)\n"
    "print(json.dumps({'parent': mine,\n"
    "                  'child': json.loads(child.stdout.splitlines()[-1])}))\n"
)


def _top_level_env(**configured):
    env = {k: v for k, v in os.environ.items() if k not in (*_PATHS, _OWNER)}
    env.update(configured)
    return env


def _run(code, env, *args):
    result = subprocess.run(
        [sys.executable, "-c", code, *args],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    return json.loads(result.stdout.splitlines()[-1])


def test_a_process_started_from_a_run_gets_a_directory_of_its_own():
    seen = _run(_PARENT, _top_level_env(), _REPORT)
    parent, child = seen["parent"], seen["child"]

    parent_dirs = {str(Path(parent[k]).parent) for k in _PATHS}
    child_dirs = {str(Path(child[k]).parent) for k in _PATHS}
    # Each process keeps its database and TEMP_DIR in one directory...
    assert len(parent_dirs) == 1 and len(child_dirs) == 1
    # ...and the child's is not the parent's.
    assert parent_dirs != child_dirs, (
        f"the child process inherited the parent's run directory {parent_dirs}"
    )


def test_a_path_configured_in_the_environment_reaches_the_child_unchanged(tmp_path):
    configured = {
        "REMUXARR_DATABASE_PATH": str(tmp_path / "configured.db"),
        "REMUXARR_TEMP_DIR": str(tmp_path / "configured-tmp"),
    }
    seen = _run(_PARENT, _top_level_env(**configured), _REPORT)

    assert seen["parent"] == configured
    assert seen["child"] == configured


def test_importing_conftest_again_in_the_same_process_moves_nothing():
    # pytest imports tests/conftest.py as `conftest`, and every test module
    # that takes a helper from it imports it again as `tests.conftest`.
    # The second import makes a directory of its own, but the paths must
    # stay the first import's, or whatever read them before it and
    # whatever reads them after would disagree.
    code = (
        "import json, os, sys\n"
        "sys.path.insert(0, 'tests')\n"
        "import conftest\n"
        f"first = {{k: os.environ.get(k) for k in {_PATHS!r}}}\n"
        "import tests.conftest\n"
        "assert sys.modules['conftest'] is not sys.modules['tests.conftest']\n"
        f"second = {{k: os.environ.get(k) for k in {_PATHS!r}}}\n"
        "print(json.dumps({'first': first, 'second': second}))\n"
    )
    seen = _run(code, _top_level_env())

    assert seen["second"] == seen["first"]
